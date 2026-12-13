"""End-to-end automated test suite for LegacyLens AI."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import DATA_RUNS_DIR, REPORTS_DIR, app
from backend.gemini_client import LegacyGeminiClient, resolve_model_name
from backend.sandbox import parse_kv_line, run_python


client = TestClient(app)


def test_health_and_frontend_serve() -> None:
    home = client.get("/")
    assert home.status_code == 200
    assert "LegacyLens AI" in home.text

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["default_model"] == "gemini-4-hydrogen"


def test_deprecated_model_substitution() -> None:
    assert resolve_model_name("gemini-2.5-flash") == "gemini-4-hydrogen"
    assert resolve_model_name("gemini-2.0-flash") == "gemini-4-hydrogen"
    assert resolve_model_name("gemini-4-argon") == "gemini-4-argon"


def test_cobol_static_parser_and_samples() -> None:
    for sid, expected_prog in (("intcalc", "INTCALC"), ("payroll", "PAYROLL"), ("invledger", "INVLEDGER")):
        res = client.get(f"/api/samples?sample={sid}")
        assert res.status_code == 200
        data = res.json()
        assert data["parsed_cobol"]["program_id"] == expected_prog
        assert len(data["test_inputs_parsed"]) >= 5

    parse_res = client.post("/api/parse", json={"cobol_source": client.get("/api/samples?sample=intcalc").json()["cobol_source"]})
    assert parse_res.status_code == 200
    assert parse_res.json()["rounded_count"] >= 3


def test_all_three_samples_diff_then_repair_pass() -> None:
    cases = [
        ("intcalc", 0, "INT", "34.42", "34.43"),
        ("intcalc", 1, "INT", "10.15", "10.14"),
        ("payroll", 0, "TAX", "334.69", "334.68"),
        ("invledger", 0, "VAL", "507.52", "507.53"),
        ("invledger", 1, "FEE", "8.44", "8.43"),
    ]
    gem = LegacyGeminiClient(api_key="")
    for sid, row_idx, field, exp_naive, exp_fixed in cases:
        sample = client.get(f"/api/samples?sample={sid}").json()
        naive = gem.propose_translation(sample["cobol_source"], mode="offline", simulate_drift=True)
        fixed = gem.propose_translation(sample["cobol_source"], mode="offline", simulate_drift=False)

        py_n = run_python(naive.proposal.python_code, sample["test_inputs_parsed"])
        py_f = run_python(fixed.proposal.python_code, sample["test_inputs_parsed"])
        assert py_n.success and py_f.success
        assert parse_kv_line(py_n.lines[row_idx])[field] == exp_naive
        assert parse_kv_line(py_f.lines[row_idx])[field] == exp_fixed


def test_end_to_end_verify_repair_approve_and_export() -> None:
    sample = client.get("/api/samples?sample=invledger").json()
    run_id_fail = "test_e2e_diff_01"
    run_id_pass = None
    cleanup_paths = [
        DATA_RUNS_DIR / f"{run_id_fail}.json",
        REPORTS_DIR / f"{run_id_fail}_audit.md",
        REPORTS_DIR / f"{run_id_fail}_audit.json",
    ]
    try:
        prop = client.post(
            "/api/propose",
            json={"cobol_source": sample["cobol_source"], "mode": "offline", "simulate_drift": True},
        ).json()
        assert prop["verification_status"] == "UNVERIFIED_PROPOSAL"

        verify_fail = client.post(
            "/api/verify",
            json={
                "run_id": run_id_fail,
                "program_name": sample["program_name"],
                "cobol_source": sample["cobol_source"],
                "python_code": prop["proposal"]["python_code"],
                "test_inputs": sample["test_inputs_raw"],
                "proposal_summary": prop["proposal"]["summary"],
                "ai_telemetry": prop["telemetry"],
                "mode": "offline",
            },
        ).json()
        assert verify_fail["verification"]["verdict_badge"] == "DIFF", verify_fail["verification"]
        assert verify_fail["verification"]["equivalent"] is False

        # Guardrail: approving a DIFF run without override_unverified must fail 400
        blocked = client.post(
            f"/api/runs/{run_id_fail}/decision",
            json={"decision": "APPROVED", "reviewer": "Lead", "rationale": "trying"},
        )
        assert blocked.status_code == 400

        # Auto-repair should fix drift and achieve PASS
        repaired = client.post(
            "/api/repair",
            json={
                "run_id": run_id_fail,
                "program_name": sample["program_name"],
                "cobol_source": sample["cobol_source"],
                "python_code": prop["proposal"]["python_code"],
                "test_inputs": sample["test_inputs_raw"],
                "verification_summary": verify_fail["verification"]["summary"],
                "discrepancies": [],
                "mode": "offline",
            },
        ).json()
        run_id_pass = repaired["run_id"]
        cleanup_paths.extend([
            DATA_RUNS_DIR / f"{run_id_pass}.json",
            REPORTS_DIR / f"{run_id_pass}_audit.md",
            REPORTS_DIR / f"{run_id_pass}_audit.json",
        ])
        assert repaired["verification"]["verdict_badge"] == "PASS"
        assert repaired["verification"]["equivalent"] is True

        approved = client.post(
            f"/api/runs/{run_id_pass}/decision",
            json={"decision": "APPROVED", "reviewer": "Tech Lead", "rationale": "All 6 cases PASS."},
        )
        assert approved.status_code == 200
        assert approved.json()["human_decision"]["status"] == "APPROVED"

        exported = client.post(f"/api/runs/{run_id_pass}/export")
        assert exported.status_code == 200
        assert (REPORTS_DIR / f"{run_id_pass}_audit.md").is_file()
    finally:
        for p in cleanup_paths:
            if p.exists():
                p.unlink()


def test_gemini_config_endpoint_does_not_leak_key() -> None:
    try:
        res = client.post("/api/config/gemini", json={"api_key": "fake-test-secret", "model": "gemini-4-argon"})
        assert res.status_code == 200
        body = res.json()
        assert body["gemini_configured"] is True
        assert body["default_model"] == "gemini-4-argon"
        assert "fake-test-secret" not in str(body)
        assert client.get("/api/health").json()["gemini_configured"] is True
    finally:
        cleared = client.post("/api/config/gemini", json={"api_key": "", "model": "gemini-4-hydrogen"})
        assert cleared.status_code == 200
        assert cleared.json()["gemini_configured"] is False


def test_gemini_429_retry_and_fallback_telemetry() -> None:
    gem = LegacyGeminiClient(api_key="fake-key", max_retries=1)
    with patch("backend.gemini_client.genai.Client") as mock_client_cls, patch("backend.gemini_client.time.sleep"):
        mock_client_cls.return_value.models.generate_content.side_effect = RuntimeError("429 Too Many Requests")
        res = gem.propose_translation("       PROGRAM-ID. INTCALC.", mode="live", simulate_drift=False)
        assert res.telemetry.is_fallback is True
        assert res.telemetry.http_status == 429
        assert res.telemetry.retries == 1
        assert res.telemetry.attempts == 2
        assert res.telemetry.error_type == "RateLimit429"
