"""Google Gemini API client with structured JSON output, retry telemetry, and offline fallback.

Uses `google-genai` Interactions API (`client.interactions.create`) with Pydantic
JSON schemas. Translates COBOL into idiomatic, modular Python with inline
documentation mapping COBOL WORKING-STORAGE fields and PROCEDURE DIVISION paragraphs.
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Literal, Optional

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import BaseModel, Field


DEFAULT_MODEL = "gemini-4-hydrogen"
DEPRECATED_MODEL_PREFIXES = ("gemini-2.5", "gemini-2.0", "gemini-1.5", "gemini-1.0")
DEFAULT_TIMEOUT_SEC = 90.0
DEFAULT_MAX_RETRIES = 2


class BusinessRuleSpec(BaseModel):
    """Structured business rule extracted from legacy COBOL source."""

    rule_id: str = Field(description="Rule identifier, e.g., BR-01.")
    title: str = Field(description="Short rule title.")
    cobol_mechanism: str = Field(description="How COBOL implements this rule (PIC, ROUNDED, etc.).")
    python_strategy: str = Field(description="How the proposed Python code implements this rule.")
    drift_risk: Literal["low", "medium", "high"] = Field(
        description="Financial or behavioral drift risk if translated naively."
    )


class TranslationProposal(BaseModel):
    """Structured JSON schema returned for COBOL-to-Python modernization."""

    python_code: str = Field(
        description=(
            "Complete standalone, modular Python 3 script with docstrings and inline comments "
            "mapping COBOL paragraphs and WORKING-STORAGE variables. Must read test lines from "
            "sys.stdin (skipping blank and '#' comment lines) and print formatted lines to stdout."
        )
    )
    summary: str = Field(description="Concise engineering summary of the proposed translation.")
    extracted_rules: list[BusinessRuleSpec] = Field(
        default_factory=list,
        description="Business-rule branches identified in the COBOL source.",
    )
    arithmetic_risks: list[str] = Field(
        default_factory=list,
        description="Specific fixed-point, rounding, truncation, or overflow risks detected.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit assumptions made during translation.",
    )


class DiscrepancyExplanation(BaseModel):
    """Structured JSON schema for root-cause analysis of verification failures."""

    root_cause: str = Field(description="Primary technical cause of output divergence.")
    financial_impact: str = Field(description="Why this divergence matters in production batch runs.")
    recommended_fix: str = Field(description="Specific change required in Python to match COBOL.")
    affected_rules: list[str] = Field(default_factory=list)


class AITelemetry(BaseModel):
    """Operational telemetry tracked for every AI proposal or fallback invocation."""

    provider: Literal["google-gemini", "offline-fallback"]
    provider_label: str
    is_fallback: bool
    fallback_reason: Optional[str] = None
    model: str
    latency_ms: float = 0.0
    attempts: int = 0
    retries: int = 0
    http_status: Optional[int] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    total_tokens: int = 0


class ProposalResponse(BaseModel):
    """Combined proposal payload and telemetry returned by the Gemini client."""

    proposal: TranslationProposal
    telemetry: AITelemetry


class ExplanationResponse(BaseModel):
    """Combined discrepancy explanation and telemetry."""

    explanation: DiscrepancyExplanation
    telemetry: AITelemetry


def resolve_model_name(requested: Optional[str] = None) -> str:
    """Resolve model name, substituting deprecated legacy Gemini IDs with `gemini-4-hydrogen`."""
    raw = (requested or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    if not raw or raw.lower().startswith(DEPRECATED_MODEL_PREFIXES):
        return DEFAULT_MODEL
    return raw


def _extract_http_status(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    match = re.search(r"\b(429|500|502|503|504|400|401|403|404)\b", str(exc))
    if match:
        return int(match.group(1))
    return None


def _is_retryable_error(exc: Exception, http_status: Optional[int]) -> bool:
    if http_status in (429, 500, 502, 503, 504):
        return True
    if isinstance(exc, (TimeoutError, FuturesTimeoutError, genai_errors.ServerError)):
        return True
    msg = str(exc).lower()
    return any(token in msg for token in ("429", "rate limit", "resource exhausted", "timeout", "temporarily"))


def _classify_error(exc: Exception, http_status: Optional[int]) -> str:
    if isinstance(exc, (TimeoutError, FuturesTimeoutError)):
        return "Timeout"
    if http_status == 429:
        return "RateLimit429"
    if isinstance(exc, genai_errors.ClientError):
        return "ClientError"
    if isinstance(exc, genai_errors.ServerError):
        return "ServerError"
    if isinstance(exc, genai_errors.APIError):
        return "APIError"
    return type(exc).__name__


def _extract_usage_tokens(response: Any) -> tuple[int, int, int, int]:
    usage = getattr(response, "usage_metadata", None) or getattr(response, "usage", None)
    if usage is None:
        return 0, 0, 0, 0
    in_tok = int(getattr(usage, "prompt_token_count", None) or getattr(usage, "total_input_tokens", 0) or 0)
    out_tok = int(getattr(usage, "candidates_token_count", None) or getattr(usage, "total_output_tokens", 0) or 0)
    thought_tok = int(getattr(usage, "thoughts_token_count", None) or getattr(usage, "total_thought_tokens", 0) or 0)
    total_tok = int(getattr(usage, "total_token_count", None) or getattr(usage, "total_tokens", 0) or (in_tok + out_tok + thought_tok))
    return in_tok, out_tok, thought_tok, total_tok


# --- Offline Fallback Generators (with COBOL paragraph & WORKING-STORAGE mappings) ---

_NAIVE_INTCALC_PYTHON = '''"""Modernized Python translation of INTCALC.cbl (Naive Float Baseline).

COBOL Mapping:
    - 0000-MAIN -> main()
    - 1000-PROCESS-RECORD -> process_record()
    - 2000-CALC-INTEREST-BRANCHES -> calc_interest()
    - WORKING-STORAGE (WS-PRINCIPAL, WS-INTEREST, WS-CLOSING-BAL) -> float locals

Warning: Uses IEEE-754 float + round() to illustrate unverified AI drift.
"""

import sys


def calc_interest(acct_type: str, principal: float, days: int, tier_code: str) -> tuple[float, float, float, str]:
    """Maps 2000-CALC-INTEREST-BRANCHES (WS-RATE, WS-DAILY-BAL, WS-INTEREST)."""
    daily_bal = round((principal * days) / 365.0, 2)
    if acct_type == "S":
        rate = 0.0475 if (principal >= 5000.0 or tier_code == "P") else 0.0425
        # Naive drift: IEEE-754 float + Python round() (half-to-even) != COBOL ROUNDED
        interest = round((principal * rate * days) / 365.0, 2)
        tag = ",BR-03,BR-05(ROUNDED)"
    else:
        rate = 0.0175 if (principal >= 25000.0 or tier_code == "P") else 0.0100
        # Naive drift: round() instead of COBOL unrounded truncation
        interest = round((principal * rate * days) / 365.0, 2)
        tag = ",BR-04,BR-05(TRUNC)"
    return rate, daily_bal, interest, tag


def process_record(idx: int, raw_line: str) -> str:
    """Maps 1000-PROCESS-RECORD through 9000-EMIT-RECORD."""
    parts = raw_line.strip().split()
    acct_type = (parts[0][:1].upper() if len(parts) > 0 else " ")
    raw_prin = parts[1] if len(parts) > 1 else ""
    raw_days = parts[2] if len(parts) > 2 else ""
    tier_code = (parts[3][:1].upper() if len(parts) > 3 else "S")
    if tier_code != "P":
        tier_code = "S"
    raw_tx = parts[4] if len(parts) > 4 else "0"

    if acct_type not in ("S", "C"):
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-ACCT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    try:
        principal = float(raw_prin)
        days = int(float(raw_days))
        tx_count = int(float(raw_tx))
    except ValueError:
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-INPUT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    if days < 1 or days > 366:
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-DAYS|PRIN={principal:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"
    if tx_count < 0:
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-TX|PRIN={principal:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    eligible_int = False
    if principal < 0:
        status, branches = "OVERDRAWN", "BR-01"
    elif principal == 0:
        status, branches = "ZERO-BAL", "BR-01"
    elif acct_type == "S" and principal < 100.0:
        status, branches = "BELOW-MIN", "BR-01,BR-02"
    elif acct_type == "C" and principal < 500.0:
        status, branches = "BELOW-MIN", "BR-01,BR-02"
    else:
        status, branches, eligible_int = "ELIGIBLE", "BR-01,BR-02", True

    rate, daily_bal, interest = 0.0, 0.0, 0.0
    if eligible_int:
        rate, daily_bal, interest, tag = calc_interest(acct_type, principal, days, tier_code)
        branches += tag
    elif principal > 0:
        daily_bal = round((principal * days) / 365.0, 2)

    maint_fee = 0.0
    if acct_type == "S":
        maint_fee = 25.0 if principal < 0 else (5.0 if principal < 500.0 and tier_code != "P" else 0.0)
    else:
        maint_fee = 35.0 if principal < 0 else (12.0 if principal < 1500.0 and tier_code != "P" else 0.0)
    if maint_fee > 0:
        branches += ",BR-06"

    free_limit = 12 if tier_code == "P" else 6
    act_fee = 0.0
    if tx_count > free_limit:
        act_fee = (tx_count - free_limit) * (3.0 if acct_type == "S" else 1.5)
        branches += ",BR-07"
    total_fee = maint_fee + act_fee

    bonus = 0.0
    if eligible_int and tier_code == "P" and principal >= 10000.0 and days >= 90:
        bonus = round((principal * 0.0025 * days) / 365.0, 2)
        branches += ",BR-08"

    net_adj = round(interest + bonus - total_fee, 2)
    closing_bal = round(principal + net_adj, 2)
    return (
        f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS={status}"
        f"|PRIN={principal:.2f}|DAYS={days}|RATE={rate:.4f}|DAILY={daily_bal:.2f}"
        f"|INT={interest:.2f}|FEE={total_fee:.2f}|BONUS={bonus:.2f}"
        f"|NET={net_adj:.2f}|CLOSE={closing_bal:.2f}|RULES={branches}"
    )


def main() -> None:
    """Maps 0000-MAIN SYSIN loop."""
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_record(idx, stripped))


if __name__ == "__main__":
    main()
'''


_VERIFIED_INTCALC_PYTHON = '''"""Modernized Python translation of INTCALC.cbl (Fixed-Point Decimal Equivalent).

COBOL Mapping:
    - 0000-MAIN                    -> main()
    - 1200-PARSE-AND-VALIDATE      -> parse_and_validate()
    - 2000-CALC-INTEREST-BRANCHES  -> calc_interest_branches()
    - 3000-CALC-FEE-BRANCHES       -> calc_fee_branches()
    - 4000-CALC-BONUS-AND-NET      -> calc_bonus_and_net()
    - WORKING-STORAGE PIC S9(9)V99 -> Decimal quantized to 0.01 via ROUND_HALF_UP / ROUND_DOWN
"""

from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
import sys


CENT = Decimal("0.01")
RATE_PREC = Decimal("0.0001")
YEAR_DAYS = Decimal("365")


def cobol_round(val: Decimal) -> Decimal:
    """Emulates COBOL COMPUTE ... ROUNDED (half-away-from-zero)."""
    return val.quantize(CENT, rounding=ROUND_HALF_UP)


def cobol_trunc(val: Decimal) -> Decimal:
    """Emulates unrounded COBOL fixed-point truncation toward zero."""
    return val.quantize(CENT, rounding=ROUND_DOWN)


def calc_interest_branches(
    acct_type: str, principal: Decimal, days: Decimal, tier_code: str
) -> tuple[Decimal, Decimal, Decimal, str]:
    """Maps 2000-CALC-INTEREST-BRANCHES (WS-RATE, WS-DAILY-BAL, WS-INTEREST)."""
    daily_bal = cobol_round((principal * days) / YEAR_DAYS)
    if acct_type == "S":
        rate = Decimal("0.0475") if (principal >= Decimal("5000.00") or tier_code == "P") else Decimal("0.0425")
        interest = cobol_round((principal * rate * days) / YEAR_DAYS)
        return rate, daily_bal, interest, ",BR-03,BR-05(ROUNDED)"
    rate = Decimal("0.0175") if (principal >= Decimal("25000.00") or tier_code == "P") else Decimal("0.0100")
    interest = cobol_trunc((principal * rate * days) / YEAR_DAYS)
    return rate, daily_bal, interest, ",BR-04,BR-05(TRUNC)"


def process_record(idx: int, raw_line: str) -> str:
    """Maps 1000-PROCESS-RECORD through 9000-EMIT-RECORD."""
    parts = raw_line.strip().split()
    acct_type = (parts[0][:1].upper() if len(parts) > 0 else " ")
    raw_prin = parts[1] if len(parts) > 1 else ""
    raw_days = parts[2] if len(parts) > 2 else ""
    tier_code = (parts[3][:1].upper() if len(parts) > 3 else "S")
    if tier_code != "P":
        tier_code = "S"
    raw_tx = parts[4] if len(parts) > 4 else "0"

    zero = Decimal("0.00")
    if acct_type not in ("S", "C"):
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-ACCT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    try:
        principal = cobol_trunc(Decimal(raw_prin))
        days_dec = Decimal(raw_days)
        tx_dec = Decimal(raw_tx)
        if days_dec != int(days_dec) or tx_dec != int(tx_dec):
            raise InvalidOperation
        days, tx_count = int(days_dec), int(tx_dec)
    except (InvalidOperation, ValueError):
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-INPUT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    if days < 1 or days > 366:
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-DAYS|PRIN={principal:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"
    if tx_count < 0:
        return f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS=ERR-TX|PRIN={principal:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01"

    eligible_int = False
    if principal < zero:
        status, branches = "OVERDRAWN", "BR-01"
    elif principal == zero:
        status, branches = "ZERO-BAL", "BR-01"
    elif acct_type == "S" and principal < Decimal("100.00"):
        status, branches = "BELOW-MIN", "BR-01,BR-02"
    elif acct_type == "C" and principal < Decimal("500.00"):
        status, branches = "BELOW-MIN", "BR-01,BR-02"
    else:
        status, branches, eligible_int = "ELIGIBLE", "BR-01,BR-02", True

    days_d = Decimal(days)
    rate, daily_bal, interest = Decimal("0.0000"), zero, zero
    if eligible_int:
        rate, daily_bal, interest, tag = calc_interest_branches(acct_type, principal, days_d, tier_code)
        branches += tag
    elif principal > zero:
        daily_bal = cobol_round((principal * days_d) / YEAR_DAYS)

    maint_fee = zero
    if acct_type == "S":
        if principal < zero:
            maint_fee = Decimal("25.00")
        elif principal < Decimal("500.00") and tier_code != "P":
            maint_fee = Decimal("5.00")
    else:
        if principal < zero:
            maint_fee = Decimal("35.00")
        elif principal < Decimal("1500.00") and tier_code != "P":
            maint_fee = Decimal("12.00")
    if maint_fee > zero:
        branches += ",BR-06"

    free_limit = 12 if tier_code == "P" else 6
    act_fee = zero
    if tx_count > free_limit:
        excess = Decimal(tx_count - free_limit)
        per_tx = Decimal("3.00") if acct_type == "S" else Decimal("1.50")
        act_fee = cobol_trunc(excess * per_tx)
        branches += ",BR-07"
    total_fee = maint_fee + act_fee

    bonus = zero
    if eligible_int and tier_code == "P" and principal >= Decimal("10000.00") and days >= 90:
        raw_bonus = (principal * Decimal("0.0025") * days_d) / YEAR_DAYS
        bonus = cobol_round(raw_bonus) if acct_type == "S" else cobol_trunc(raw_bonus)
        branches += ",BR-08"

    net_adj = interest + bonus - total_fee
    closing_bal = principal + net_adj
    return (
        f"REC={idx:03d}|TYPE={acct_type}|TIER={tier_code}|STATUS={status}"
        f"|PRIN={principal:.2f}|DAYS={days}|RATE={rate.quantize(RATE_PREC):.4f}"
        f"|DAILY={daily_bal:.2f}|INT={interest:.2f}|FEE={total_fee:.2f}"
        f"|BONUS={bonus:.2f}|NET={net_adj:.2f}|CLOSE={closing_bal:.2f}|RULES={branches}"
    )


def main() -> None:
    """Maps 0000-MAIN SYSIN loop."""
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_record(idx, stripped))


if __name__ == "__main__":
    main()
'''


_NAIVE_PAYROLL_PYTHON = '''"""Modernized Python translation of PAYROLL.cbl (Naive Float Baseline).

COBOL Mapping: 1000-PROCESS-EMP -> process_employee(); WS-GROSS-PAY, WS-FED-TAX, WS-FICA.
"""

import sys


def process_employee(idx: int, raw_line: str) -> str:
    parts = raw_line.strip().split()
    emp_id = (parts[0] if len(parts) > 0 else "")[:10]
    raw_hrs = parts[1] if len(parts) > 1 else ""
    raw_rate = parts[2] if len(parts) > 2 else ""
    exempt = (parts[3][:1].upper() if len(parts) > 3 else "N")
    if exempt != "Y":
        exempt = "N"

    try:
        hours = float(raw_hrs)
        hourly_rate = float(raw_rate)
    except ValueError:
        return f"REC={idx:03d}|EMP={emp_id}|STATUS=ERR-INPUT|HRS=0.00|RATE=0.00|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00"

    if hours < 0 or hourly_rate <= 0:
        return f"REC={idx:03d}|EMP={emp_id}|STATUS=ERR-RANGE|HRS={hours:.2f}|RATE={hourly_rate:.2f}|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00"

    if hours > 80.0 and exempt == "N":
        gross = round((80.0 * hourly_rate) + ((hours - 80.0) * hourly_rate * 1.5), 2)
    else:
        gross = round(hours * hourly_rate, 2)

    tax_rate = 0.22 if gross >= 4000.0 else (0.15 if gross >= 1500.0 else 0.10)
    # Naive drift: rounds fed tax instead of COBOL unrounded truncation
    fed_tax = round(gross * tax_rate, 2)
    fica = round(gross * 0.0765, 2)
    net = round(gross - fed_tax - fica, 2)
    return f"REC={idx:03d}|EMP={emp_id}|STATUS=PAID|HRS={hours:.2f}|RATE={hourly_rate:.2f}|GROSS={gross:.2f}|TAX={fed_tax:.2f}|FICA={fica:.2f}|NET={net:.2f}"


def main() -> None:
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_employee(idx, stripped))


if __name__ == "__main__":
    main()
'''


_VERIFIED_PAYROLL_PYTHON = '''"""Modernized Python translation of PAYROLL.cbl (Fixed-Point Decimal Equivalent).

COBOL Mapping:
    - 0000-MAIN        -> main()
    - 1000-PROCESS-EMP -> process_employee()
    - WS-FED-TAX       -> Decimal quantized with ROUND_DOWN (COBOL unrounded truncation)
    - WS-FICA          -> Decimal quantized with ROUND_HALF_UP (COBOL ROUNDED)
"""

from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
import sys


CENT = Decimal("0.01")


def cobol_round(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_HALF_UP)


def cobol_trunc(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)


def process_employee(idx: int, raw_line: str) -> str:
    """Maps 1000-PROCESS-EMP and 9000-EMIT-PAY."""
    parts = raw_line.strip().split()
    emp_id = (parts[0] if len(parts) > 0 else "")[:10]
    raw_hrs = parts[1] if len(parts) > 1 else ""
    raw_rate = parts[2] if len(parts) > 2 else ""
    exempt = (parts[3][:1].upper() if len(parts) > 3 else "N")
    if exempt != "Y":
        exempt = "N"

    try:
        hours = cobol_trunc(Decimal(raw_hrs))
        hourly_rate = cobol_trunc(Decimal(raw_rate))
    except (InvalidOperation, ValueError):
        return f"REC={idx:03d}|EMP={emp_id}|STATUS=ERR-INPUT|HRS=0.00|RATE=0.00|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00"

    if hours < Decimal("0.00") or hourly_rate <= Decimal("0.00"):
        return f"REC={idx:03d}|EMP={emp_id}|STATUS=ERR-RANGE|HRS={hours:.2f}|RATE={hourly_rate:.2f}|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00"

    if hours > Decimal("80.00") and exempt == "N":
        reg = Decimal("80.00")
        ot = hours - reg
        gross = cobol_round((reg * hourly_rate) + (ot * hourly_rate * Decimal("1.5")))
    else:
        gross = cobol_round(hours * hourly_rate)

    if gross >= Decimal("4000.00"):
        tax_rate = Decimal("0.2200")
    elif gross >= Decimal("1500.00"):
        tax_rate = Decimal("0.1500")
    else:
        tax_rate = Decimal("0.1000")

    fed_tax = cobol_trunc(gross * tax_rate)
    fica = cobol_round(gross * Decimal("0.0765"))
    net = gross - fed_tax - fica
    return f"REC={idx:03d}|EMP={emp_id}|STATUS=PAID|HRS={hours:.2f}|RATE={hourly_rate:.2f}|GROSS={gross:.2f}|TAX={fed_tax:.2f}|FICA={fica:.2f}|NET={net:.2f}"


def main() -> None:
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_employee(idx, stripped))


if __name__ == "__main__":
    main()
'''


_NAIVE_INVLEDGER_PYTHON = '''"""Modernized Python translation of INVLEDGER.cbl (Naive Float Baseline).

COBOL Mapping: 1000-PROCESS-LEDGER -> process_ledger(); WS-VALUATION, WS-RESTOCK-FEE.
"""

import sys


def process_ledger(idx: int, raw_line: str) -> str:
    parts = raw_line.strip().split()
    sku = (parts[0] if len(parts) > 0 else "")[:10]
    raw_on = parts[1] if len(parts) > 1 else ""
    raw_cost = parts[2] if len(parts) > 2 else ""
    tx_type = (parts[3][:1].upper() if len(parts) > 3 else " ")
    raw_tx = parts[4] if len(parts) > 4 else ""

    if tx_type not in ("R", "I", "A"):
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-TYPE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    try:
        onhand = int(float(raw_on))
        cost = float(raw_cost)
        tx_qty = int(float(raw_tx))
    except ValueError:
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-INPUT|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    if onhand < 0 or cost <= 0 or tx_qty < 0:
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-RANGE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    new_qty = onhand
    fee = 0.0
    if tx_type == "R":
        new_qty = onhand + tx_qty
        status = "RECEIPT"
        # Naive drift: rounds restock fee instead of COBOL truncation
        fee = round((tx_qty * cost) * 0.025, 2)
    elif tx_type == "I":
        if tx_qty > onhand:
            status = "BACKORDER"
        else:
            new_qty = onhand - tx_qty
            status = "ISSUED"
    else:
        new_qty = tx_qty
        status = "ADJUSTED"

    reorder = "Y" if new_qty < 25 else "N"
    # Naive drift: round() uses half-to-even instead of COBOL ROUNDED half-up
    valuation = round((new_qty * cost) * 1.005, 2)
    return f"REC={idx:03d}|SKU={sku}|STATUS={status}|QTY={new_qty}|REORDER={reorder}|VAL={valuation:.2f}|FEE={fee:.2f}"


def main() -> None:
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_ledger(idx, stripped))


if __name__ == "__main__":
    main()
'''


_VERIFIED_INVLEDGER_PYTHON = '''"""Modernized Python translation of INVLEDGER.cbl (Fixed-Point Decimal Equivalent).

COBOL Mapping:
    - 0000-MAIN           -> main()
    - 1000-PROCESS-LEDGER -> process_ledger()
    - WS-RESTOCK-FEE      -> Decimal quantized with ROUND_DOWN (unrounded truncation)
    - WS-VALUATION        -> Decimal quantized with ROUND_HALF_UP (COBOL ROUNDED)
"""

from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
import sys


CENT = Decimal("0.01")


def cobol_round(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_HALF_UP)


def cobol_trunc(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)


def process_ledger(idx: int, raw_line: str) -> str:
    """Maps 1000-PROCESS-LEDGER and 9000-EMIT-LEDGER."""
    parts = raw_line.strip().split()
    sku = (parts[0] if len(parts) > 0 else "")[:10]
    raw_on = parts[1] if len(parts) > 1 else ""
    raw_cost = parts[2] if len(parts) > 2 else ""
    tx_type = (parts[3][:1].upper() if len(parts) > 3 else " ")
    raw_tx = parts[4] if len(parts) > 4 else ""

    if tx_type not in ("R", "I", "A"):
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-TYPE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    try:
        onhand = int(Decimal(raw_on))
        cost = cobol_trunc(Decimal(raw_cost))
        tx_qty = int(Decimal(raw_tx))
    except (InvalidOperation, ValueError):
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-INPUT|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    if onhand < 0 or cost <= Decimal("0") or tx_qty < 0:
        return f"REC={idx:03d}|SKU={sku}|STATUS=ERR-RANGE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00"

    new_qty = onhand
    fee = Decimal("0.00")
    if tx_type == "R":
        new_qty = onhand + tx_qty
        status = "RECEIPT"
        fee = cobol_trunc((Decimal(tx_qty) * cost) * Decimal("0.025"))
    elif tx_type == "I":
        if tx_qty > onhand:
            status = "BACKORDER"
        else:
            new_qty = onhand - tx_qty
            status = "ISSUED"
    else:
        new_qty = tx_qty
        status = "ADJUSTED"

    reorder = "Y" if new_qty < 25 else "N"
    valuation = cobol_round((Decimal(new_qty) * cost) * Decimal("1.005"))
    return f"REC={idx:03d}|SKU={sku}|STATUS={status}|QTY={new_qty}|REORDER={reorder}|VAL={valuation:.2f}|FEE={fee:.2f}"


def main() -> None:
    idx = 0
    for raw in sys.stdin:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        idx += 1
        print(process_ledger(idx, stripped))


if __name__ == "__main__":
    main()
'''


_GENERIC_FALLBACK_PYTHON = '''"""OFFLINE FALLBACK PROPOSAL (Generic COBOL DISPLAY stub).

No live GEMINI_API_KEY was configured and source does not match a built-in sample.
Configure GEMINI_API_KEY in .env to translate arbitrary COBOL modules via Gemini.
"""

import sys


def main() -> None:
    lines = [ln.strip() for ln in sys.stdin if ln.strip() and not ln.lstrip().startswith("#")]
    for idx, line in enumerate(lines, start=1):
        print(f"REC={idx:03d}|UNTRANSLATED_INPUT={line}")


if __name__ == "__main__":
    main()
'''


_INTCALC_RULES = [
    BusinessRuleSpec(rule_id="BR-01", title="Input & Balance Validation Guard", cobol_mechanism="TEST-NUMVAL, day range 1..366, negative/zero guards.", python_strategy="Decimal parsing & boundary checks.", drift_risk="medium"),
    BusinessRuleSpec(rule_id="BR-02", title="Minimum Balance Eligibility", cobol_mechanism="Savings >= $100.00; Checking >= $500.00.", python_strategy="Exact Decimal threshold checks.", drift_risk="low"),
    BusinessRuleSpec(rule_id="BR-03", title="Savings Tiered Rate Selection", cobol_mechanism="4.75% when >= $5,000 or Premier 'P', else 4.25%.", python_strategy="Exact Decimal('0.0475') / Decimal('0.0425').", drift_risk="low"),
    BusinessRuleSpec(rule_id="BR-04", title="Checking Tiered Rate Selection", cobol_mechanism="1.75% when >= $25,000 or Premier 'P', else 1.00%.", python_strategy="Exact Decimal('0.0175') / Decimal('0.0100').", drift_risk="low"),
    BusinessRuleSpec(rule_id="BR-05", title="Daily Balance & Rounding vs Truncation", cobol_mechanism="Savings COMPUTE ... ROUNDED; Checking omits ROUNDED (truncates).", python_strategy="ROUND_HALF_UP for Savings; ROUND_DOWN for Checking.", drift_risk="high"),
    BusinessRuleSpec(rule_id="BR-06", title="Monthly Maintenance & Overdraft Fees", cobol_mechanism="Overdraft $25/$35; low-balance $5 / $12 with Premier waiver.", python_strategy="Exact Decimal fee assignment.", drift_risk="low"),
    BusinessRuleSpec(rule_id="BR-07", title="Excess Activity Fee & Waiver", cobol_mechanism="6 free txns (12 Premier); $3.00/tx Savings, $1.50/tx Checking.", python_strategy="Exact Decimal excess multiplier.", drift_risk="low"),
    BusinessRuleSpec(rule_id="BR-08", title="Premier Retention Bonus & Closing Balance", cobol_mechanism="0.25% bonus for eligible Premier >= $10k and >= 90 days.", python_strategy="Match ROUND_HALF_UP vs ROUND_DOWN before closing balance.", drift_risk="high"),
]

_PAYROLL_RULES = [
    BusinessRuleSpec(rule_id="PR-01", title="1.5x Overtime Multiplier", cobol_mechanism="Non-exempt > 80.00 hrs earns 1.5x, COMPUTE ROUNDED.", python_strategy="Decimal ROUND_HALF_UP for gross pay.", drift_risk="medium"),
    BusinessRuleSpec(rule_id="PR-02", title="Federal Tax Withholding (Truncated)", cobol_mechanism="10%/15%/22% brackets; unrounded COMPUTE truncates.", python_strategy="Decimal ROUND_DOWN instead of round().", drift_risk="high"),
    BusinessRuleSpec(rule_id="PR-03", title="FICA 7.65% (ROUNDED)", cobol_mechanism="COMPUTE WS-FICA ROUNDED = WS-GROSS-PAY * 0.0765.", python_strategy="Decimal ROUND_HALF_UP.", drift_risk="high"),
]

_INVLEDGER_RULES = [
    BusinessRuleSpec(rule_id="IV-01", title="Backorder Stock Guard", cobol_mechanism="Issue > On-Hand preserves stock and flags BACKORDER.", python_strategy="Explicit pre-issue quantity comparison.", drift_risk="low"),
    BusinessRuleSpec(rule_id="IV-02", title="Restock Fee 2.5% (Truncated)", cobol_mechanism="Receipt COMPUTE WS-RESTOCK-FEE omits ROUNDED (truncates).", python_strategy="Decimal ROUND_DOWN on receipt fee.", drift_risk="high"),
    BusinessRuleSpec(rule_id="IV-03", title="Carrying Valuation +0.5% (ROUNDED)", cobol_mechanism="COMPUTE WS-VALUATION ROUNDED = NEW_QTY * COST * 1.005.", python_strategy="Decimal ROUND_HALF_UP for valuation.", drift_risk="high"),
]


def _build_offline_proposal(
    cobol_source: str,
    *,
    simulate_drift: bool,
    repair_feedback: Optional[str],
    fallback_reason: str,
    attempts: int = 0,
    retries: int = 0,
    http_status: Optional[int] = None,
    error_type: Optional[str] = None,
    error_message: Optional[str] = None,
    latency_ms: float = 0.0,
) -> ProposalResponse:
    upper_src = cobol_source.upper()
    is_intcalc = "PROGRAM-ID. INTCALC" in upper_src or "WS-DAILY-BAL" in upper_src
    is_payroll = "PROGRAM-ID. PAYROLL" in upper_src or "WS-FED-TAX" in upper_src
    is_invledger = "PROGRAM-ID. INVLEDGER" in upper_src or "WS-RESTOCK-FEE" in upper_src

    naive_mode = simulate_drift and not repair_feedback
    if is_intcalc:
        code = _NAIVE_INTCALC_PYTHON if naive_mode else _VERIFIED_INTCALC_PYTHON
        summary = (
            "[OFFLINE FALLBACK - NAIVE FLOAT] Uses float + round() (triggers 34.42 vs 34.43 and 10.15 vs 10.14 drift)."
            if naive_mode
            else "[OFFLINE FALLBACK - DECIMAL VERIFIED] Uses Decimal ROUND_HALF_UP and ROUND_DOWN matching INTCALC.cbl."
        )
        rules = _INTCALC_RULES
        risks = [
            "34.425 drifts to 34.42 under IEEE-754 float/round() vs 34.43 under COBOL ROUNDED.",
            "10.1471... drifts to 10.15 under round() vs 10.14 under COBOL unrounded truncation.",
        ]
    elif is_payroll:
        code = _NAIVE_PAYROLL_PYTHON if naive_mode else _VERIFIED_PAYROLL_PYTHON
        summary = (
            "[OFFLINE FALLBACK - NAIVE FLOAT] Uses float + round() on federal tax (triggers 334.69 vs 334.68 drift)."
            if naive_mode
            else "[OFFLINE FALLBACK - DECIMAL VERIFIED] Uses Decimal ROUND_DOWN for tax and ROUND_HALF_UP for FICA."
        )
        rules = _PAYROLL_RULES
        risks = ["2231.25 * 0.15 = 334.6875 truncates to 334.68 in COBOL vs 334.69 under Python round()."]
    elif is_invledger:
        code = _NAIVE_INVLEDGER_PYTHON if naive_mode else _VERIFIED_INVLEDGER_PYTHON
        summary = (
            "[OFFLINE FALLBACK - NAIVE FLOAT] Uses float + round() on inventory valuation & restock fee."
            if naive_mode
            else "[OFFLINE FALLBACK - DECIMAL VERIFIED] Uses Decimal ROUND_HALF_UP for valuation and ROUND_DOWN for restock fee."
        )
        rules = _INVLEDGER_RULES
        risks = [
            "50 * 10.10 * 1.005 = 507.525 rounds to 507.53 in COBOL ROUNDED vs 507.52 under Python round().",
            "25 * 13.50 * 0.025 = 8.4375 truncates to 8.43 in COBOL vs 8.44 under Python round().",
        ]
    else:
        code = _GENERIC_FALLBACK_PYTHON
        summary = "[OFFLINE FALLBACK] Generic stub generated because GEMINI_API_KEY is unset and source is custom."
        rules = []
        risks = ["Configure GEMINI_API_KEY in .env to translate custom uploaded COBOL via live Gemini."]

    telemetry = AITelemetry(
        provider="offline-fallback",
        provider_label="OFFLINE FALLBACK (Deterministic Simulator — Not Live Gemini)",
        is_fallback=True,
        fallback_reason=fallback_reason,
        model="offline-fallback-simulator",
        latency_ms=round(latency_ms, 2),
        attempts=attempts,
        retries=retries,
        http_status=http_status,
        error_type=error_type,
        error_message=error_message,
    )
    return ProposalResponse(
        proposal=TranslationProposal(
            python_code=code,
            summary=summary,
            extracted_rules=rules,
            arithmetic_risks=risks,
            assumptions=["Offline deterministic fallback used; configure GEMINI_API_KEY for live Gemini translation."],
        ),
        telemetry=telemetry,
    )


class LegacyGeminiClient:
    """Wrapper over Google Gemini Interactions API with retries and offline fallback."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        self.model = resolve_model_name(model)
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    def _call_structured_interaction(
        self,
        *,
        prompt: str,
        system_instruction: str,
        schema_cls: type[BaseModel],
    ) -> tuple[BaseModel, AITelemetry]:
        client = genai.Client(api_key=self.api_key)
        attempts = 0
        retries = 0
        last_exc: Optional[Exception] = None
        last_status: Optional[int] = None
        start = time.perf_counter()

        for attempt in range(self.max_retries + 1):
            attempts = attempt + 1
            try:
                config = genai_types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.1,
                    thinking_config=genai_types.ThinkingConfig(thinking_level="low"),
                    response_mime_type="application/json",
                    response_schema=schema_cls,
                )
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        client.models.generate_content,
                        model=self.model,
                        contents=prompt,
                        config=config,
                    )
                    response = future.result(timeout=self.timeout_sec)

                raw_text = getattr(response, "text", None)
                if not raw_text:
                    raise ValueError("Gemini returned empty text for structured JSON response.")

                parsed = schema_cls.model_validate_json(raw_text)
                in_tok, out_tok, thought_tok, total_tok = _extract_usage_tokens(response)
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                telemetry = AITelemetry(
                    provider="google-gemini",
                    provider_label=f"Google Gemini ({self.model})",
                    is_fallback=False,
                    model=self.model,
                    latency_ms=round(elapsed_ms, 2),
                    attempts=attempts,
                    retries=retries,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    thought_tokens=thought_tok,
                    total_tokens=total_tok,
                )
                return parsed, telemetry
            except Exception as exc:
                last_exc = exc
                last_status = _extract_http_status(exc)
                if attempt < self.max_retries and _is_retryable_error(exc, last_status):
                    retries += 1
                    time.sleep(min(4.0, 0.75 * (2**attempt)))
                    continue
                break

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert last_exc is not None
        raise _GeminiCallFailure(
            message=str(last_exc),
            error_type=_classify_error(last_exc, last_status),
            http_status=last_status,
            attempts=attempts,
            retries=retries,
            latency_ms=elapsed_ms,
        ) from last_exc

    def propose_translation(
        self,
        cobol_source: str,
        *,
        mode: Literal["auto", "live", "offline"] = "auto",
        simulate_drift: bool = False,
        repair_feedback: Optional[str] = None,
        parsed_context: Optional[str] = None,
    ) -> ProposalResponse:
        """Propose a Python translation for COBOL source using Gemini or offline fallback."""
        if mode == "offline" or not self.api_key:
            reason = (
                "Offline fallback explicitly requested."
                if mode == "offline"
                else "GEMINI_API_KEY is not configured; using clearly labelled offline fallback."
            )
            return _build_offline_proposal(
                cobol_source,
                simulate_drift=simulate_drift,
                repair_feedback=repair_feedback,
                fallback_reason=reason,
            )

        system_instruction = (
            "You are a senior mainframe-to-Python modernization architect. "
            "Translate the provided COBOL program into an idiomatic, modular Python 3 script "
            "with docstrings and inline comments mapping COBOL WORKING-STORAGE fields and "
            "PROCEDURE DIVISION paragraphs. Read lines from sys.stdin (skipping blank and '#' "
            "comment lines) and print character-for-character identical stdout lines. Use "
            "decimal.Decimal with ROUND_HALF_UP for COBOL ROUNDED and ROUND_DOWN when omitted."
        )
        prompt_parts = [
            "Translate this COBOL program into modular Python 3 and extract its business rules:\n",
            f"```cobol\n{cobol_source}\n```",
        ]
        if parsed_context:
            prompt_parts.append(f"\nDeterministic COBOL Parser Metadata:\n{parsed_context}")
        if simulate_drift and not repair_feedback:
            prompt_parts.append(
                "\nNOTE: For baseline drift comparison, produce a typical naive translation "
                "using standard Python float and built-in round()."
            )
        if repair_feedback:
            prompt_parts.append(
                "\nPREVIOUS PROPOSAL FAILED DIFFERENTIAL VERIFICATION. Fix the Python code:\n"
                f"{repair_feedback}"
            )

        try:
            parsed, telemetry = self._call_structured_interaction(
                prompt="\n".join(prompt_parts),
                system_instruction=system_instruction,
                schema_cls=TranslationProposal,
            )
            return ProposalResponse(proposal=parsed, telemetry=telemetry)  # type: ignore[arg-type]
        except _GeminiCallFailure as fail:
            return _build_offline_proposal(
                cobol_source,
                simulate_drift=simulate_drift,
                repair_feedback=repair_feedback,
                fallback_reason=f"Gemini API error ({fail.error_type}): {fail.message}",
                attempts=fail.attempts,
                retries=fail.retries,
                http_status=fail.http_status,
                error_type=fail.error_type,
                error_message=fail.message,
                latency_ms=fail.latency_ms,
            )

    def explain_discrepancies(
        self,
        cobol_source: str,
        python_code: str,
        discrepancy_summary: str,
        *,
        mode: Literal["auto", "live", "offline"] = "auto",
    ) -> ExplanationResponse:
        """Analyze why a candidate Python program diverged from COBOL ground truth."""
        if mode == "offline" or not self.api_key:
            reason = (
                "Offline fallback explicitly requested."
                if mode == "offline"
                else "GEMINI_API_KEY is not configured; using clearly labelled offline analyzer."
            )
            return ExplanationResponse(
                explanation=DiscrepancyExplanation(
                    root_cause=(
                        "IEEE-754 floating-point math and Python round() (round-half-to-even) "
                        "diverge from COBOL fixed-point ROUNDED (half-away-from-zero) and "
                        "unrounded COBOL decimal truncation (toward zero)."
                    ),
                    financial_impact=(
                        "A 1-cent per-record drift across batch runs silently breaks ledger "
                        "reconciliation and regulatory audit compliance."
                    ),
                    recommended_fix=(
                        "Use decimal.Decimal with ROUND_HALF_UP for COBOL ROUNDED clauses and "
                        "ROUND_DOWN where COBOL omits ROUNDED."
                    ),
                    affected_rules=["ROUNDED", "TRUNCATED"],
                ),
                telemetry=AITelemetry(
                    provider="offline-fallback",
                    provider_label="OFFLINE FALLBACK (Deterministic Local Analyzer — Not Live Gemini)",
                    is_fallback=True,
                    fallback_reason=reason,
                    model="offline-fallback-simulator",
                ),
            )

        system_instruction = (
            "You are a financial systems verification engineer explaining exact root causes "
            "of behavioral drift between COBOL ground truth and a proposed Python translation."
        )
        prompt = (
            f"COBOL source:\n```cobol\n{cobol_source}\n```\n\n"
            f"Proposed Python:\n```python\n{python_code}\n```\n\n"
            f"Observed execution discrepancies:\n{discrepancy_summary}"
        )
        try:
            parsed, telemetry = self._call_structured_interaction(
                prompt=prompt,
                system_instruction=system_instruction,
                schema_cls=DiscrepancyExplanation,
            )
            return ExplanationResponse(explanation=parsed, telemetry=telemetry)  # type: ignore[arg-type]
        except _GeminiCallFailure as fail:
            return ExplanationResponse(
                explanation=DiscrepancyExplanation(
                    root_cause="COBOL fixed-point arithmetic diverged from Python float/round semantics.",
                    financial_impact="Penny-level drift invalidates batch reconciliation.",
                    recommended_fix="Use decimal.Decimal with ROUND_HALF_UP / ROUND_DOWN explicitly.",
                    affected_rules=["ROUNDED", "TRUNCATED"],
                ),
                telemetry=AITelemetry(
                    provider="offline-fallback",
                    provider_label="OFFLINE FALLBACK (Deterministic Local Analyzer — Not Live Gemini)",
                    is_fallback=True,
                    fallback_reason=f"Gemini API error ({fail.error_type}): {fail.message}",
                    model="offline-fallback-simulator",
                    latency_ms=fail.latency_ms,
                    attempts=fail.attempts,
                    retries=fail.retries,
                    http_status=fail.http_status,
                    error_type=fail.error_type,
                    error_message=fail.message,
                ),
            )


class _GeminiCallFailure(Exception):
    def __init__(
        self,
        *,
        message: str,
        error_type: str,
        http_status: Optional[int],
        attempts: int,
        retries: int,
        latency_ms: float,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.http_status = http_status
        self.attempts = attempts
        self.retries = retries
        self.latency_ms = latency_ms
