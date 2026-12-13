"""FastAPI application server for LegacyLens AI.

Serves the frontend workbench, parses COBOL programs, orchestrates Gemini or
offline translation proposals, runs automated differential verification against
GnuCOBOL (or the labelled Simulated COBOL Baseline when cobc is absent locally),
persists JSON audit trails in `data/runs/`, and exports modernization reports.
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.cobol_parser import parse_cobol_source
from backend.gemini_client import (
    AITelemetry,
    BusinessRuleSpec,
    ExplanationResponse,
    LegacyGeminiClient,
    ProposalResponse,
    resolve_model_name,
)
from backend.sandbox import (
    VerificationReport,
    find_cobc,
    get_cobc_version,
    load_test_inputs,
    verify_equivalence,
)


BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
SAMPLE_DIR = BASE_DIR / "cobol" / "sample"
DATA_RUNS_DIR = BASE_DIR / "data" / "runs"
REPORTS_DIR = BASE_DIR / "reports"

load_dotenv(BASE_DIR / ".env")

DATA_RUNS_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="LegacyLens AI",
    description="Gemini-powered legacy COBOL-to-Python modernization & execution-verification platform.",
    version="1.0.0",
)


SAMPLE_CATALOG: dict[str, dict[str, str]] = {
    "intcalc": {
        "id": "intcalc",
        "title": "Banking Interest & Fees",
        "program_name": "INTCALC.cbl",
        "inputs_file": "test_inputs.txt",
        "summary": "8 banking rules: Savings ROUNDED (34.43 vs 34.42) & Checking truncation (10.14 vs 10.15).",
    },
    "payroll": {
        "id": "payroll",
        "title": "Payroll Batch Processing",
        "program_name": "PAYROLL.cbl",
        "inputs_file": "payroll_inputs.txt",
        "summary": "1.5x overtime, tiered federal tax truncation (334.68 vs 334.69), & FICA 7.65% ROUNDED.",
    },
    "invledger": {
        "id": "invledger",
        "title": "Inventory Ledger Updates",
        "program_name": "INVLEDGER.cbl",
        "inputs_file": "inventory_inputs.txt",
        "summary": "Stock receipts, backorders, reorder alerts, carrying valuation ROUNDED (507.53 vs 507.52), & truncated restock fee (8.43 vs 8.44).",
    },
}


class ParseRequest(BaseModel):
    cobol_source: str = Field(min_length=1)


class GeminiConfigRequest(BaseModel):
    api_key: str = ""
    model: Optional[str] = None


class ProposeRequest(BaseModel):
    cobol_source: str = Field(min_length=1)
    mode: Literal["auto", "live", "offline"] = "auto"
    model: Optional[str] = None
    simulate_drift: bool = False
    repair_feedback: Optional[str] = None


class VerifyRequest(BaseModel):
    program_name: str = "INTCALC.cbl"
    cobol_source: str = Field(min_length=1)
    python_code: str = Field(min_length=1)
    test_inputs: str = Field(min_length=1)
    proposal_summary: str = ""
    extracted_rules: list[BusinessRuleSpec] = Field(default_factory=list)
    arithmetic_risks: list[str] = Field(default_factory=list)
    ai_telemetry: Optional[AITelemetry] = None
    explain_failures: bool = True
    mode: Literal["auto", "live", "offline"] = "auto"
    model: Optional[str] = None
    run_id: Optional[str] = None


class RepairRequest(BaseModel):
    run_id: Optional[str] = None
    program_name: str = "INTCALC.cbl"
    cobol_source: str = Field(min_length=1)
    python_code: str = Field(min_length=1)
    test_inputs: str = Field(min_length=1)
    verification_summary: str = ""
    discrepancies: list[dict[str, Any]] = Field(default_factory=list)
    mode: Literal["auto", "live", "offline"] = "auto"
    model: Optional[str] = None


class DecisionRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    reviewer: str = Field(min_length=1, max_length=120)
    rationale: str = Field(default="", max_length=2000)
    override_unverified: bool = False


class HumanDecision(BaseModel):
    status: Literal["PENDING_REVIEW", "APPROVED", "REJECTED"] = "PENDING_REVIEW"
    reviewer: Optional[str] = None
    rationale: Optional[str] = None
    override_unverified: bool = False
    decided_at: Optional[str] = None


class AuditEvent(BaseModel):
    timestamp: str
    event_type: str
    actor: str
    details: str


class RunRecord(BaseModel):
    run_id: str
    created_at: str
    updated_at: str
    program_name: str
    cobol_source: str
    python_code: str
    test_inputs: str
    proposal_summary: str = ""
    extracted_rules: list[BusinessRuleSpec] = Field(default_factory=list)
    arithmetic_risks: list[str] = Field(default_factory=list)
    ai_telemetry: Optional[AITelemetry] = None
    verification: VerificationReport
    explanation: Optional[ExplanationResponse] = None
    human_decision: HumanDecision = Field(default_factory=HumanDecision)
    audit_trail: list[AuditEvent] = Field(default_factory=list)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_run_path(run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", run_id):
        raise HTTPException(status_code=400, detail="Invalid run_id format.")
    return DATA_RUNS_DIR / f"{run_id}.json"


def _save_run(record: RunRecord) -> Path:
    path = _safe_run_path(record.run_id)
    path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return path


def _load_run(run_id: str) -> RunRecord:
    path = _safe_run_path(run_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return RunRecord.model_validate_json(path.read_text(encoding="utf-8"))


def _format_discrepancies_for_repair(report: VerificationReport) -> str:
    lines: list[str] = [report.summary]
    if report.python_result.stderr:
        lines.append(f"Python stderr: {report.python_result.stderr.strip()}")
    for case in report.cases:
        if not case.matched:
            diff_parts = [
                f"{d.field}: COBOL={d.cobol_value!r} vs Python={d.python_value!r}"
                + (f" (delta={d.numeric_delta})" if d.numeric_delta else "")
                for d in case.differences
            ]
            lines.append(f"Case #{case.index} ({case.input_line}): " + "; ".join(diff_parts))
    return "\n".join(lines[:25])


def _render_markdown_report(record: RunRecord) -> str:
    v = record.verification
    t = record.ai_telemetry
    hd = record.human_decision
    lines = [
        "# LegacyLens AI — Modernization & Verification Report",
        "",
        f"- **Run ID:** `{record.run_id}`",
        f"- **Program:** `{record.program_name}`",
        f"- **Created:** `{record.created_at}`",
        f"- **Verification Verdict:** `{v.verdict_badge}` ({v.passed_cases}/{v.total_cases} cases passed)",
        f"- **Verification Engine:** `{v.verification_engine}`",
        f"- **Human Approval Status:** `{hd.status}`"
        + (f" by `{hd.reviewer}` at `{hd.decided_at}`" if hd.reviewer else ""),
        "",
        "## AI Proposal Telemetry",
        f"- **Provider:** `{t.provider_label if t else 'Manual / Editor'}`",
        f"- **Tokens (in/out/total):** `{t.input_tokens if t else 0}` / `{t.output_tokens if t else 0}` / `{t.total_tokens if t else 0}`",
        f"- **Latency / Retries:** `{t.latency_ms if t else 0} ms` / `{t.retries if t else 0}`",
        "",
        "## Execution Metrics",
        f"- **COBOL Baseline:** `{'PASS' if v.cobol_result.success else 'FAIL'}` ({v.cobol_result.duration_ms} ms · {v.cobol_result.compiler_version or 'N/A'})",
        f"- **Python Execution:** `{'PASS' if v.python_result.success else 'FAIL'}` ({v.python_result.duration_ms} ms)",
        f"- **Summary:** {v.summary}",
        "",
        "## Case-by-Case Comparison",
        "| # | Input | Result | Discrepancies |",
        "|---|---|---|---|",
    ]
    for c in v.cases:
        diff_str = (
            "None"
            if c.matched
            else "; ".join(
                f"{d.field}: COBOL={d.cobol_value} vs Python={d.python_value}"
                + (f" ({d.numeric_delta})" if d.numeric_delta else "")
                for d in c.differences
            )
        )
        lines.append(f"| {c.index} | `{c.input_line}` | {'PASS' if c.matched else 'DIFF'} | {diff_str} |")

    if hd.rationale:
        lines.extend(["", "## Reviewer Notes", hd.rationale])

    lines.extend(["", "## Audit Trail"])
    for ev in record.audit_trail:
        lines.append(f"- `{ev.timestamp}` **[{ev.event_type}]** ({ev.actor}): {ev.details}")

    return "\n".join(lines) + "\n"


@app.get("/api/health")
def health() -> dict[str, Any]:
    cobc = find_cobc()
    cobc_ver = get_cobc_version(cobc) if cobc else None
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    run_files = list(DATA_RUNS_DIR.glob("*.json"))
    return {
        "status": "ok",
        "product": "LegacyLens AI",
        "tagline": "Gemini proposes. Code proves. Humans decide.",
        "python_version": sys.version.split()[0],
        "cobc_available": cobc is not None,
        "cobc_path": str(cobc) if cobc else None,
        "cobc_version": cobc_ver,
        "gemini_configured": bool(api_key),
        "default_model": resolve_model_name(),
        "saved_runs_count": len(run_files),
    }


@app.post("/api/config/gemini")
def configure_gemini(req: GeminiConfigRequest) -> dict[str, Any]:
    cleaned_key = req.api_key.strip()
    if cleaned_key:
        os.environ["GEMINI_API_KEY"] = cleaned_key
    else:
        os.environ.pop("GEMINI_API_KEY", None)

    resolved_model = resolve_model_name(req.model)
    os.environ["GEMINI_MODEL"] = resolved_model

    return {
        "gemini_configured": bool(cleaned_key),
        "default_model": resolved_model,
        "message": (
            f"Google AI Studio key connected in server memory (model: {resolved_model})."
            if cleaned_key
            else "Google AI Studio key cleared; Offline Fallback Mode active."
        ),
    }


@app.post("/api/parse")
def parse_cobol_endpoint(req: ParseRequest) -> dict[str, Any]:
    return parse_cobol_source(req.cobol_source).model_dump()


@app.get("/api/samples")
def get_samples(sample: str = "intcalc") -> dict[str, Any]:
    meta = SAMPLE_CATALOG.get(sample.lower())
    if meta is None:
        raise HTTPException(status_code=404, detail=f"Unknown sample '{sample}'.")
    cbl_path = SAMPLE_DIR / meta["program_name"]
    inputs_path = SAMPLE_DIR / meta["inputs_file"]
    prov_path = SAMPLE_DIR / "PROVENANCE.md"
    if not cbl_path.is_file() or not inputs_path.is_file():
        raise HTTPException(status_code=404, detail="Sample COBOL files not found.")

    cobol_source = cbl_path.read_text(encoding="utf-8")
    parsed_cobol = parse_cobol_source(cobol_source).model_dump()
    return {
        "sample_id": meta["id"],
        "title": meta["title"],
        "summary": meta["summary"],
        "program_name": meta["program_name"],
        "cobol_source": cobol_source,
        "parsed_cobol": parsed_cobol,
        "test_inputs_raw": inputs_path.read_text(encoding="utf-8"),
        "test_inputs_parsed": load_test_inputs(inputs_path),
        "provenance": prov_path.read_text(encoding="utf-8") if prov_path.is_file() else "",
        "catalog": list(SAMPLE_CATALOG.values()),
    }


@app.post("/api/propose")
def propose_translation(req: ProposeRequest) -> dict[str, Any]:
    parsed = parse_cobol_source(req.cobol_source)
    parsed_context = json.dumps(
        {
            "program_id": parsed.program_id,
            "rounded_ops": parsed.rounded_count,
            "truncated_ops": parsed.truncated_count,
            "decimal_pic_fields": [f.model_dump() for f in parsed.pic_fields if f.decimal_places > 0][:20],
            "risk_notes": parsed.risk_notes,
        },
        indent=2,
    )
    client = LegacyGeminiClient(model=req.model)
    result: ProposalResponse = client.propose_translation(
        req.cobol_source,
        mode=req.mode,
        simulate_drift=req.simulate_drift,
        repair_feedback=req.repair_feedback,
        parsed_context=parsed_context,
    )
    payload = result.model_dump()
    payload["verification_status"] = "UNVERIFIED_PROPOSAL"
    payload["parsed_cobol"] = parsed.model_dump()
    return payload


@app.post("/api/verify")
def verify_translation(req: VerifyRequest) -> dict[str, Any]:
    report = verify_equivalence(
        req.cobol_source,
        req.python_code,
        req.test_inputs,
        program_name=req.program_name,
    )

    explanation: Optional[ExplanationResponse] = None
    if req.explain_failures and not report.equivalent:
        client = LegacyGeminiClient(model=req.model)
        summary = _format_discrepancies_for_repair(report)
        explanation = client.explain_discrepancies(
            req.cobol_source,
            req.python_code,
            summary,
            mode=req.mode,
        )

    now = _utc_now()
    run_id = req.run_id or f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    audit_trail = [
        AuditEvent(
            timestamp=now,
            event_type="PROPOSAL_SUBMITTED",
            actor=req.ai_telemetry.provider_label if req.ai_telemetry else "Manual / Editor",
            details=req.proposal_summary or "Submitted Python candidate for verification.",
        ),
        AuditEvent(
            timestamp=now,
            event_type="SANDBOX_VERIFIED",
            actor=f"LegacyLens Sandbox ({report.verification_engine})",
            details=report.summary,
        ),
    ]

    record = RunRecord(
        run_id=run_id,
        created_at=now,
        updated_at=now,
        program_name=req.program_name,
        cobol_source=req.cobol_source,
        python_code=req.python_code,
        test_inputs=req.test_inputs,
        proposal_summary=req.proposal_summary,
        extracted_rules=req.extracted_rules,
        arithmetic_risks=req.arithmetic_risks,
        ai_telemetry=req.ai_telemetry,
        verification=report,
        explanation=explanation,
        human_decision=HumanDecision(status="PENDING_REVIEW"),
        audit_trail=audit_trail,
    )
    _save_run(record)
    return record.model_dump()


@app.post("/api/repair")
def repair_translation(req: RepairRequest) -> dict[str, Any]:
    feedback_lines = [req.verification_summary]
    for item in req.discrepancies[:15]:
        feedback_lines.append(json.dumps(item))
    feedback = "\n".join(feedback_lines)

    parsed = parse_cobol_source(req.cobol_source)
    client = LegacyGeminiClient(model=req.model)
    proposal_res = client.propose_translation(
        req.cobol_source,
        mode=req.mode,
        simulate_drift=False,
        repair_feedback=feedback,
        parsed_context=json.dumps(
            {
                "program_id": parsed.program_id,
                "rounded_ops": parsed.rounded_count,
                "truncated_ops": parsed.truncated_count,
            }
        ),
    )

    report = verify_equivalence(
        req.cobol_source,
        proposal_res.proposal.python_code,
        req.test_inputs,
        program_name=req.program_name,
    )

    explanation: Optional[ExplanationResponse] = None
    if not report.equivalent:
        explanation = client.explain_discrepancies(
            req.cobol_source,
            proposal_res.proposal.python_code,
            _format_discrepancies_for_repair(report),
            mode=req.mode,
        )

    now = _utc_now()
    run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    audit_trail = [
        AuditEvent(
            timestamp=now,
            event_type="REPAIR_PROPOSED",
            actor=proposal_res.telemetry.provider_label,
            details=f"Repaired proposal generated from verification feedback ({req.run_id or 'ad-hoc'}).",
        ),
        AuditEvent(
            timestamp=now,
            event_type="SANDBOX_VERIFIED",
            actor=f"LegacyLens Sandbox ({report.verification_engine})",
            details=report.summary,
        ),
    ]

    record = RunRecord(
        run_id=run_id,
        created_at=now,
        updated_at=now,
        program_name=req.program_name,
        cobol_source=req.cobol_source,
        python_code=proposal_res.proposal.python_code,
        test_inputs=req.test_inputs,
        proposal_summary=proposal_res.proposal.summary,
        extracted_rules=proposal_res.proposal.extracted_rules,
        arithmetic_risks=proposal_res.proposal.arithmetic_risks,
        ai_telemetry=proposal_res.telemetry,
        verification=report,
        explanation=explanation,
        human_decision=HumanDecision(status="PENDING_REVIEW"),
        audit_trail=audit_trail,
    )
    _save_run(record)
    return record.model_dump()


@app.get("/api/runs")
def list_runs() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for path in sorted(DATA_RUNS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            rec = RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        items.append(
            {
                "run_id": rec.run_id,
                "created_at": rec.created_at,
                "program_name": rec.program_name,
                "equivalent": rec.verification.equivalent,
                "verdict_badge": rec.verification.verdict_badge,
                "passed_cases": rec.verification.passed_cases,
                "total_cases": rec.verification.total_cases,
                "human_status": rec.human_decision.status,
                "reviewer": rec.human_decision.reviewer,
                "provider": rec.ai_telemetry.provider_label if rec.ai_telemetry else "Manual",
                "total_tokens": rec.ai_telemetry.total_tokens if rec.ai_telemetry else 0,
            }
        )
    return {"runs": items}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    return _load_run(run_id).model_dump()


@app.post("/api/runs/{run_id}/decision")
def decide_run(run_id: str, req: DecisionRequest) -> dict[str, Any]:
    record = _load_run(run_id)
    if req.decision == "APPROVED" and not record.verification.equivalent:
        if not req.override_unverified or not req.rationale.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "Cannot approve a divergent/unverified translation without "
                    "override_unverified=true and a written rationale."
                ),
            )

    now = _utc_now()
    record.updated_at = now
    record.human_decision = HumanDecision(
        status=req.decision,
        reviewer=req.reviewer.strip(),
        rationale=req.rationale.strip(),
        override_unverified=req.override_unverified,
        decided_at=now,
    )
    record.audit_trail.append(
        AuditEvent(
            timestamp=now,
            event_type=f"HUMAN_{req.decision}",
            actor=req.reviewer.strip(),
            details=req.rationale.strip() or f"Reviewer marked run {req.decision}.",
        )
    )
    _save_run(record)
    return record.model_dump()


@app.post("/api/runs/{run_id}/export")
def export_run_report(run_id: str) -> dict[str, Any]:
    record = _load_run(run_id)
    md_content = _render_markdown_report(record)
    md_path = REPORTS_DIR / f"{record.run_id}_audit.md"
    json_path = REPORTS_DIR / f"{record.run_id}_audit.json"
    md_path.write_text(md_content, encoding="utf-8")
    json_path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return {
        "run_id": record.run_id,
        "markdown_path": str(md_path.relative_to(BASE_DIR)),
        "json_path": str(json_path.relative_to(BASE_DIR)),
        "markdown": md_content,
    }


if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.is_file():
        return JSONResponse({"message": "Frontend not built yet."})  # type: ignore[return-value]
    return FileResponse(index_path)
