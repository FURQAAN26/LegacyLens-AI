"""Reproducible evaluation harness for LegacyLens AI.

Validates:
1. COBOL execution (live GnuCOBOL `cobc` when installed, or Simulated Baseline if `--allow-simulated`).
2. Naive float/round() proposal triggers DIFF on all 3 COBOL domains (`INTCALC`, `PAYROLL`, `INVLEDGER`).
3. Feedback-driven repair fixes drift and achieves PASS (100% behavioral equivalence).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from backend.gemini_client import LegacyGeminiClient
from backend.sandbox import find_cobc, load_test_inputs, parse_kv_line, verify_equivalence


SAMPLES = [
    ("INTCALC.cbl", "test_inputs.txt", 0, "INT", "34.43"),
    ("PAYROLL.cbl", "payroll_inputs.txt", 0, "TAX", "334.68"),
    ("INVLEDGER.cbl", "inventory_inputs.txt", 0, "VAL", "507.53"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LegacyLens AI differential verification eval.")
    parser.add_argument("--mode", choices=("auto", "live", "offline"), default="offline")
    parser.add_argument(
        "--require-cobc",
        action="store_true",
        help="Fail if GnuCOBOL (cobc) is not installed locally.",
    )
    args = parser.parse_args()

    cobc_path = find_cobc()
    if args.require_cobc and cobc_path is None:
        print("ERROR: --require-cobc specified but cobc was not found.", file=sys.stderr)
        return 2

    client = LegacyGeminiClient()
    results = []

    for cbl_name, inp_name, check_idx, check_field, expected_val in SAMPLES:
        cbl_source = (BASE_DIR / "cobol" / "sample" / cbl_name).read_text(encoding="utf-8")
        inputs = load_test_inputs(BASE_DIR / "cobol" / "sample" / inp_name)

        naive = client.propose_translation(cbl_source, mode=args.mode, simulate_drift=True)
        naive_rep = verify_equivalence(
            cbl_source,
            naive.proposal.python_code,
            inputs,
            program_name=cbl_name,
            allow_simulated_baseline=not args.require_cobc,
        )
        assert naive_rep.verdict_badge == "DIFF", f"Expected DIFF on naive {cbl_name}, got {naive_rep.verdict_badge}"

        repaired = client.propose_translation(
            cbl_source,
            mode=args.mode,
            simulate_drift=False,
            repair_feedback=naive_rep.summary,
        )
        rep_report = verify_equivalence(
            cbl_source,
            repaired.proposal.python_code,
            inputs,
            program_name=cbl_name,
            allow_simulated_baseline=not args.require_cobc,
        )
        assert rep_report.verdict_badge == "PASS", f"Expected PASS on repaired {cbl_name}, got {rep_report.summary}"
        fields = parse_kv_line(rep_report.cobol_result.lines[check_idx])
        assert fields[check_field] == expected_val, f"{cbl_name}: expected {check_field}={expected_val}, got {fields}"

        print(
            f"[{cbl_name}] engine={rep_report.verification_engine} | "
            f"naive={naive_rep.verdict_badge} ({naive_rep.passed_cases}/{naive_rep.total_cases}) -> "
            f"repaired={rep_report.verdict_badge} ({rep_report.passed_cases}/{rep_report.total_cases})"
        )
        results.append(
            {
                "program": cbl_name,
                "engine": rep_report.verification_engine,
                "naive_verdict": naive_rep.verdict_badge,
                "naive_passed": naive_rep.passed_cases,
                "repaired_verdict": rep_report.verdict_badge,
                "repaired_passed": rep_report.passed_cases,
                "total_cases": rep_report.total_cases,
            }
        )

    out_path = BASE_DIR / "reports" / "eval_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "evaluated_at": datetime.now(timezone.utc).isoformat(),
                "cobc_available": cobc_path is not None,
                "results": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Evaluation complete. Summary written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
