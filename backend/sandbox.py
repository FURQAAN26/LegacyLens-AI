"""Sandboxed execution and differential verification engine for LegacyLens AI.

Compiles and executes COBOL source via GnuCOBOL (`cobc -x`) when available,
or uses an explicitly labelled Simulated COBOL Reference Baseline for built-in
modules when `cobc` is not installed locally. Executes candidate Python in an
isolated `python -I` subprocess and compares outputs field-by-field.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field


DEFAULT_COMPILE_TIMEOUT_SEC = 20.0
DEFAULT_RUN_TIMEOUT_SEC = 10.0


class ExecutionResult(BaseModel):
    """Outcome of compiling (if applicable) and running a COBOL or Python program."""

    language: Literal["cobol", "python"]
    success: bool
    compiled: bool = True
    compile_stdout: str = ""
    compile_stderr: str = ""
    returncode: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    lines: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0
    timed_out: bool = False
    error: Optional[str] = None
    compiler_version: Optional[str] = None
    simulated_baseline: bool = False


class FieldDiff(BaseModel):
    """A single field-level discrepancy between COBOL and Python outputs."""

    field: str
    cobol_value: Optional[str] = None
    python_value: Optional[str] = None
    numeric_delta: Optional[str] = None


class CaseComparison(BaseModel):
    """Differential comparison for a single test input record."""

    index: int
    input_line: str
    cobol_line: Optional[str] = None
    python_line: Optional[str] = None
    cobol_fields: dict[str, str] = Field(default_factory=dict)
    python_fields: dict[str, str] = Field(default_factory=dict)
    matched: bool = False
    differences: list[FieldDiff] = Field(default_factory=list)


class VerificationReport(BaseModel):
    """Aggregated differential verification report produced by the execution engine."""

    equivalent: bool
    verdict_badge: Literal["PASS", "DIFF", "ERROR"] = "DIFF"
    verification_engine: Literal["GNUCOBOL_LIVE", "SIMULATED_COBOL_BASELINE", "UNAVAILABLE"] = "UNAVAILABLE"
    total_cases: int
    passed_cases: int
    failed_cases: int
    cobol_result: ExecutionResult
    python_result: ExecutionResult
    cases: list[CaseComparison] = Field(default_factory=list)
    summary: str = ""


def find_cobc() -> Optional[Path]:
    """Locate the GnuCOBOL compiler binary (`cobc`) on PATH or common install paths."""
    env_path = os.environ.get("COBC_PATH")
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return candidate

    which_path = shutil.which("cobc")
    if which_path:
        return Path(which_path)

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path("D:/cygwin64/bin/cobc.exe"),
        Path("C:/cygwin64/bin/cobc.exe"),
        Path(local_app) / "msys64" / "ucrt64" / "bin" / "cobc.exe",
        Path(local_app) / "msys64" / "mingw64" / "bin" / "cobc.exe",
        Path("C:/msys64/ucrt64/bin/cobc.exe"),
        Path("C:/msys64/mingw64/bin/cobc.exe"),
        Path("C:/GnuCOBOL/bin/cobc.exe"),
        Path("/usr/bin/cobc"),
        Path("/usr/local/bin/cobc"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _build_cobol_env(cobc_path: Path, work_dir: Path) -> dict[str, str]:
    bin_dir = str(cobc_path.parent)
    existing_path = os.environ.get("PATH", "")
    path_parts = [bin_dir] + ([existing_path] if existing_path else [])
    env: dict[str, str] = {
        "PATH": os.pathsep.join(path_parts),
        "TEMP": str(work_dir),
        "TMP": str(work_dir),
        "TMPDIR": str(work_dir),
    }
    for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "COB_CONFIG_DIR", "COB_COPY_DIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    prefix_dir = cobc_path.parent.parent
    share_cfg = prefix_dir / "share" / "gnucobol" / "config"
    share_copy = prefix_dir / "share" / "gnucobol" / "copy"
    if share_cfg.is_dir() and "COB_CONFIG_DIR" not in env:
        env["COB_CONFIG_DIR"] = str(share_cfg)
    if share_copy.is_dir() and "COB_COPY_DIR" not in env:
        env["COB_COPY_DIR"] = str(share_copy)
    return env


def _build_python_env(work_dir: Path) -> dict[str, str]:
    env: dict[str, str] = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TEMP": str(work_dir),
        "TMP": str(work_dir),
        "TMPDIR": str(work_dir),
    }
    for key in ("PATH", "SYSTEMROOT", "WINDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def get_cobc_version(cobc_path: Optional[Path] = None) -> Optional[str]:
    """Return the first line of `cobc --version`, or None if unavailable."""
    resolved = cobc_path or find_cobc()
    if resolved is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="legacylens_ver_") as tmp:
            proc = subprocess.run(
                [str(resolved), "--version"],
                capture_output=True,
                text=True,
                timeout=5.0,
                env=_build_cobol_env(resolved, Path(tmp)),
            )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def load_test_inputs(path: str | Path) -> list[str]:
    """Load non-empty, non-comment test input lines from a test file."""
    content = Path(path).read_text(encoding="utf-8")
    return [
        line.strip()
        for line in content.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _normalize_stdin(test_inputs: list[str] | str) -> str:
    if isinstance(test_inputs, str):
        lines = [
            ln.strip()
            for ln in test_inputs.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
    else:
        lines = [ln.strip() for ln in test_inputs if ln.strip() and not ln.lstrip().startswith("#")]
    return ("\n".join(lines) + "\n") if lines else ""


def _split_output_lines(stdout: str) -> list[str]:
    return [ln.rstrip("\r") for ln in stdout.splitlines() if ln.strip()]


# --- Deterministic COBOL Fixed-Point Baseline Reference (fallback when cobc is missing) ---

_CENT = Decimal("0.01")


def _r_half_up(v: Decimal) -> Decimal:
    return v.quantize(_CENT, rounding=ROUND_HALF_UP)


def _r_trunc(v: Decimal) -> Decimal:
    return v.quantize(_CENT, rounding=ROUND_DOWN)


def _baseline_intcalc(input_lines: list[str]) -> list[str]:
    out: list[str] = []
    year_days = Decimal("365")
    zero = Decimal("0.00")
    for idx, raw in enumerate(input_lines, start=1):
        parts = raw.split()
        acct = (parts[0][:1].upper() if len(parts) > 0 else " ")
        raw_prin = parts[1] if len(parts) > 1 else ""
        raw_days = parts[2] if len(parts) > 2 else ""
        tier = (parts[3][:1].upper() if len(parts) > 3 else "S")
        if tier != "P":
            tier = "S"
        raw_tx = parts[4] if len(parts) > 4 else "0"
        if acct not in ("S", "C"):
            out.append(f"REC={idx:03d}|TYPE={acct}|TIER={tier}|STATUS=ERR-ACCT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01")
            continue
        try:
            prin = _r_trunc(Decimal(raw_prin))
            days_d = Decimal(raw_days)
            tx_d = Decimal(raw_tx)
            if days_d != int(days_d) or tx_d != int(tx_d):
                raise InvalidOperation
            days, tx = int(days_d), int(tx_d)
        except (InvalidOperation, ValueError):
            out.append(f"REC={idx:03d}|TYPE={acct}|TIER={tier}|STATUS=ERR-INPUT|PRIN=0.00|DAYS=0|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01")
            continue
        if days < 1 or days > 366:
            out.append(f"REC={idx:03d}|TYPE={acct}|TIER={tier}|STATUS=ERR-DAYS|PRIN={prin:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01")
            continue
        if tx < 0:
            out.append(f"REC={idx:03d}|TYPE={acct}|TIER={tier}|STATUS=ERR-TX|PRIN={prin:.2f}|DAYS={days}|RATE=0.0000|DAILY=0.00|INT=0.00|FEE=0.00|BONUS=0.00|NET=0.00|CLOSE=0.00|RULES=BR-01")
            continue
        elig = False
        if prin < zero:
            status, rules = "OVERDRAWN", "BR-01"
        elif prin == zero:
            status, rules = "ZERO-BAL", "BR-01"
        elif acct == "S" and prin < Decimal("100.00"):
            status, rules = "BELOW-MIN", "BR-01,BR-02"
        elif acct == "C" and prin < Decimal("500.00"):
            status, rules = "BELOW-MIN", "BR-01,BR-02"
        else:
            status, rules, elig = "ELIGIBLE", "BR-01,BR-02", True
        rate, daily, interest = Decimal("0.0000"), zero, zero
        if elig:
            daily = _r_half_up((prin * days_d) / year_days)
            if acct == "S":
                rate = Decimal("0.0475") if (prin >= Decimal("5000.00") or tier == "P") else Decimal("0.0425")
                interest = _r_half_up((prin * rate * days_d) / year_days)
                rules += ",BR-03,BR-05(ROUNDED)"
            else:
                rate = Decimal("0.0175") if (prin >= Decimal("25000.00") or tier == "P") else Decimal("0.0100")
                interest = _r_trunc((prin * rate * days_d) / year_days)
                rules += ",BR-04,BR-05(TRUNC)"
        elif prin > zero:
            daily = _r_half_up((prin * days_d) / year_days)
        maint = zero
        if acct == "S":
            if prin < zero:
                maint = Decimal("25.00")
            elif prin < Decimal("500.00") and tier != "P":
                maint = Decimal("5.00")
        else:
            if prin < zero:
                maint = Decimal("35.00")
            elif prin < Decimal("1500.00") and tier != "P":
                maint = Decimal("12.00")
        if maint > zero:
            rules += ",BR-06"
        limit = 12 if tier == "P" else 6
        act = zero
        if tx > limit:
            act = _r_trunc(Decimal(tx - limit) * (Decimal("3.00") if acct == "S" else Decimal("1.50")))
            rules += ",BR-07"
        fee = maint + act
        bonus = zero
        if elig and tier == "P" and prin >= Decimal("10000.00") and days >= 90:
            raw_b = (prin * Decimal("0.0025") * days_d) / year_days
            bonus = _r_half_up(raw_b) if acct == "S" else _r_trunc(raw_b)
            rules += ",BR-08"
        net = interest + bonus - fee
        close = prin + net
        out.append(f"REC={idx:03d}|TYPE={acct}|TIER={tier}|STATUS={status}|PRIN={prin:.2f}|DAYS={days}|RATE={rate:.4f}|DAILY={daily:.2f}|INT={interest:.2f}|FEE={fee:.2f}|BONUS={bonus:.2f}|NET={net:.2f}|CLOSE={close:.2f}|RULES={rules}")
    return out


def _baseline_payroll(input_lines: list[str]) -> list[str]:
    out: list[str] = []
    for idx, raw in enumerate(input_lines, start=1):
        parts = raw.split()
        emp = (parts[0] if len(parts) > 0 else "")[:10]
        raw_h = parts[1] if len(parts) > 1 else ""
        raw_r = parts[2] if len(parts) > 2 else ""
        ex = (parts[3][:1].upper() if len(parts) > 3 else "N")
        if ex != "Y":
            ex = "N"
        try:
            hrs = _r_trunc(Decimal(raw_h))
            rate = _r_trunc(Decimal(raw_r))
        except (InvalidOperation, ValueError):
            out.append(f"REC={idx:03d}|EMP={emp}|STATUS=ERR-INPUT|HRS=0.00|RATE=0.00|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00")
            continue
        if hrs < Decimal("0") or rate <= Decimal("0"):
            out.append(f"REC={idx:03d}|EMP={emp}|STATUS=ERR-RANGE|HRS={hrs:.2f}|RATE={rate:.2f}|GROSS=0.00|TAX=0.00|FICA=0.00|NET=0.00")
            continue
        if hrs > Decimal("80.00") and ex == "N":
            gross = _r_half_up((Decimal("80.00") * rate) + ((hrs - Decimal("80.00")) * rate * Decimal("1.5")))
        else:
            gross = _r_half_up(hrs * rate)
        t_rate = Decimal("0.2200") if gross >= Decimal("4000.00") else (Decimal("0.1500") if gross >= Decimal("1500.00") else Decimal("0.1000"))
        tax = _r_trunc(gross * t_rate)
        fica = _r_half_up(gross * Decimal("0.0765"))
        net = gross - tax - fica
        out.append(f"REC={idx:03d}|EMP={emp}|STATUS=PAID|HRS={hrs:.2f}|RATE={rate:.2f}|GROSS={gross:.2f}|TAX={tax:.2f}|FICA={fica:.2f}|NET={net:.2f}")
    return out


def _baseline_invledger(input_lines: list[str]) -> list[str]:
    out: list[str] = []
    for idx, raw in enumerate(input_lines, start=1):
        parts = raw.split()
        sku = (parts[0] if len(parts) > 0 else "")[:10]
        raw_on = parts[1] if len(parts) > 1 else ""
        raw_cost = parts[2] if len(parts) > 2 else ""
        tx_type = (parts[3][:1].upper() if len(parts) > 3 else " ")
        raw_tx = parts[4] if len(parts) > 4 else ""
        if tx_type not in ("R", "I", "A"):
            out.append(f"REC={idx:03d}|SKU={sku}|STATUS=ERR-TYPE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00")
            continue
        try:
            onhand = int(Decimal(raw_on))
            cost = _r_trunc(Decimal(raw_cost))
            tx_qty = int(Decimal(raw_tx))
        except (InvalidOperation, ValueError):
            out.append(f"REC={idx:03d}|SKU={sku}|STATUS=ERR-INPUT|QTY=0|REORDER=N|VAL=0.00|FEE=0.00")
            continue
        if onhand < 0 or cost <= Decimal("0") or tx_qty < 0:
            out.append(f"REC={idx:03d}|SKU={sku}|STATUS=ERR-RANGE|QTY=0|REORDER=N|VAL=0.00|FEE=0.00")
            continue
        new_qty = onhand
        fee = Decimal("0.00")
        if tx_type == "R":
            new_qty = onhand + tx_qty
            status = "RECEIPT"
            fee = _r_trunc((Decimal(tx_qty) * cost) * Decimal("0.025"))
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
        val = _r_half_up((Decimal(new_qty) * cost) * Decimal("1.005"))
        out.append(f"REC={idx:03d}|SKU={sku}|STATUS={status}|QTY={new_qty}|REORDER={reorder}|VAL={val:.2f}|FEE={fee:.2f}")
    return out


def run_simulated_cobol_baseline(source_code: str, test_inputs: list[str] | str) -> Optional[ExecutionResult]:
    """Run deterministic COBOL fixed-point reference for built-in sample modules when cobc is absent."""
    upper = source_code.upper()
    lines_in = [
        ln.strip()
        for ln in (test_inputs.splitlines() if isinstance(test_inputs, str) else test_inputs)
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    start = time.perf_counter()
    if "PROGRAM-ID. INTCALC" in upper or "WS-DAILY-BAL" in upper:
        out_lines = _baseline_intcalc(lines_in)
    elif "PROGRAM-ID. PAYROLL" in upper or "WS-FED-TAX" in upper:
        out_lines = _baseline_payroll(lines_in)
    elif "PROGRAM-ID. INVLEDGER" in upper or "WS-RESTOCK-FEE" in upper:
        out_lines = _baseline_invledger(lines_in)
    else:
        return None
    elapsed = (time.perf_counter() - start) * 1000.0
    stdout = "\n".join(out_lines) + ("\n" if out_lines else "")
    return ExecutionResult(
        language="cobol",
        success=True,
        compiled=True,
        returncode=0,
        stdout=stdout,
        lines=out_lines,
        duration_ms=round(elapsed, 2),
        compiler_version="Simulated COBOL Fixed-Point Baseline (cobc not installed locally)",
        simulated_baseline=True,
    )


def run_cobol(
    source_code: str,
    test_inputs: list[str] | str,
    *,
    program_name: str = "PROGRAM.cbl",
    compile_timeout: float = DEFAULT_COMPILE_TIMEOUT_SEC,
    run_timeout: float = DEFAULT_RUN_TIMEOUT_SEC,
) -> ExecutionResult:
    """Compile COBOL source with `cobc -x` and execute it in a temporary sandbox."""
    cobc_path = find_cobc()
    if cobc_path is None:
        return ExecutionResult(
            language="cobol",
            success=False,
            compiled=False,
            error="GnuCOBOL compiler (cobc) was not found on PATH or standard locations.",
        )

    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(program_name).name) or "PROGRAM.cbl"
    if not safe_name.lower().endswith((".cbl", ".cob")):
        safe_name = f"{safe_name}.cbl"

    stdin_payload = _normalize_stdin(test_inputs)
    start_time = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="legacylens_cobol_") as tmp_dir:
        work_dir = Path(tmp_dir)
        src_path = work_dir / safe_name
        exe_name = "program.exe" if os.name == "nt" else "program"
        exe_path = work_dir / exe_name
        src_path.write_text(source_code, encoding="utf-8")

        env = _build_cobol_env(cobc_path, work_dir)
        compiler_ver = get_cobc_version(cobc_path)

        try:
            compile_proc = subprocess.run(
                [str(cobc_path), "-x", "-o", str(exe_path), str(src_path)],
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=compile_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="cobol",
                success=False,
                compiled=False,
                compile_stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                compile_stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
                duration_ms=round(elapsed, 2),
                timed_out=True,
                error=f"COBOL compilation timed out after {compile_timeout:.1f}s.",
                compiler_version=compiler_ver,
            )
        except OSError as exc:
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="cobol",
                success=False,
                compiled=False,
                duration_ms=round(elapsed, 2),
                error=f"Failed to invoke cobc: {exc}",
                compiler_version=compiler_ver,
            )

        if compile_proc.returncode != 0 or not exe_path.is_file():
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="cobol",
                success=False,
                compiled=False,
                compile_stdout=compile_proc.stdout,
                compile_stderr=compile_proc.stderr,
                returncode=compile_proc.returncode,
                duration_ms=round(elapsed, 2),
                error="COBOL compilation failed.",
                compiler_version=compiler_ver,
            )

        try:
            run_proc = subprocess.run(
                [str(exe_path)],
                input=stdin_payload,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=run_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="cobol",
                success=False,
                compiled=True,
                compile_stdout=compile_proc.stdout,
                compile_stderr=compile_proc.stderr,
                stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
                duration_ms=round(elapsed, 2),
                timed_out=True,
                error=f"COBOL execution timed out after {run_timeout:.1f}s.",
                compiler_version=compiler_ver,
            )

        elapsed = (time.perf_counter() - start_time) * 1000.0
        lines = _split_output_lines(run_proc.stdout)
        return ExecutionResult(
            language="cobol",
            success=run_proc.returncode == 0,
            compiled=True,
            compile_stdout=compile_proc.stdout,
            compile_stderr=compile_proc.stderr,
            returncode=run_proc.returncode,
            stdout=run_proc.stdout,
            stderr=run_proc.stderr,
            lines=lines,
            duration_ms=round(elapsed, 2),
            error=None if run_proc.returncode == 0 else f"COBOL exited with code {run_proc.returncode}.",
            compiler_version=compiler_ver,
        )


def run_python(
    python_code: str,
    test_inputs: list[str] | str,
    *,
    run_timeout: float = DEFAULT_RUN_TIMEOUT_SEC,
) -> ExecutionResult:
    """Execute candidate Python code in an isolated temporary subprocess (`python -I`)."""
    stdin_payload = _normalize_stdin(test_inputs)
    start_time = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="legacylens_py_") as tmp_dir:
        work_dir = Path(tmp_dir)
        script_path = work_dir / "candidate.py"
        script_path.write_text(python_code, encoding="utf-8")
        env = _build_python_env(work_dir)

        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script_path)],
                input=stdin_payload,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=run_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="python",
                success=False,
                compiled=True,
                stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
                stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
                duration_ms=round(elapsed, 2),
                timed_out=True,
                error=f"Python execution timed out after {run_timeout:.1f}s.",
            )
        except OSError as exc:
            elapsed = (time.perf_counter() - start_time) * 1000.0
            return ExecutionResult(
                language="python",
                success=False,
                compiled=False,
                duration_ms=round(elapsed, 2),
                error=f"Failed to invoke Python: {exc}",
            )

        elapsed = (time.perf_counter() - start_time) * 1000.0
        lines = _split_output_lines(proc.stdout)
        return ExecutionResult(
            language="python",
            success=proc.returncode == 0,
            compiled=True,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            lines=lines,
            duration_ms=round(elapsed, 2),
            error=None if proc.returncode == 0 else f"Python exited with code {proc.returncode}.",
        )


def parse_kv_line(line: str) -> dict[str, str]:
    """Parse pipe-delimited `KEY=VALUE` output lines into a dictionary."""
    fields: dict[str, str] = {}
    if "=" not in line:
        return fields
    for part in line.split("|"):
        if "=" in part:
            key, value = part.split("=", 1)
            fields[key.strip()] = value.strip()
    return fields


def _numeric_delta(cobol_val: Optional[str], python_val: Optional[str]) -> Optional[str]:
    if cobol_val is None or python_val is None:
        return None
    try:
        c_dec = Decimal(cobol_val)
        p_dec = Decimal(python_val)
    except InvalidOperation:
        return None
    diff = p_dec - c_dec
    return f"{diff:+f}".rstrip("0").rstrip(".") if "." in f"{diff:+f}" else f"{diff:+d}"


def verify_equivalence(
    cobol_source: str,
    python_source: str,
    test_inputs: list[str] | str,
    *,
    program_name: str = "PROGRAM.cbl",
    ignored_fields: Optional[set[str]] = None,
    allow_simulated_baseline: bool = True,
) -> VerificationReport:
    """Execute COBOL (or labelled baseline when cobc absent) and Python, then diff outputs."""
    input_lines = [
        ln.strip()
        for ln in (test_inputs.splitlines() if isinstance(test_inputs, str) else test_inputs)
        if ln.strip() and not ln.lstrip().startswith("#")
    ]

    cobol_res = run_cobol(cobol_source, input_lines, program_name=program_name)
    engine: Literal["GNUCOBOL_LIVE", "SIMULATED_COBOL_BASELINE", "UNAVAILABLE"] = (
        "GNUCOBOL_LIVE" if cobol_res.success else "UNAVAILABLE"
    )
    if not cobol_res.success and allow_simulated_baseline and find_cobc() is None:
        sim_res = run_simulated_cobol_baseline(cobol_source, input_lines)
        if sim_res is not None:
            cobol_res = sim_res
            engine = "SIMULATED_COBOL_BASELINE"

    python_res = run_python(python_source, input_lines)

    ignored = ignored_fields or set()
    total_cases = max(len(input_lines), len(cobol_res.lines), len(python_res.lines))
    comparisons: list[CaseComparison] = []
    passed = 0

    for idx in range(total_cases):
        in_line = input_lines[idx] if idx < len(input_lines) else ""
        c_line = cobol_res.lines[idx] if idx < len(cobol_res.lines) else None
        p_line = python_res.lines[idx] if idx < len(python_res.lines) else None

        c_fields = parse_kv_line(c_line) if c_line is not None else {}
        p_fields = parse_kv_line(p_line) if p_line is not None else {}
        diffs: list[FieldDiff] = []

        if c_line is None or p_line is None:
            diffs.append(
                FieldDiff(
                    field="OUTPUT_LINE",
                    cobol_value=c_line,
                    python_value=p_line,
                )
            )
        elif c_fields and p_fields:
            all_keys = list(dict.fromkeys([*c_fields.keys(), *p_fields.keys()]))
            for key in all_keys:
                if key in ignored:
                    continue
                c_val = c_fields.get(key)
                p_val = p_fields.get(key)
                if c_val != p_val:
                    diffs.append(
                        FieldDiff(
                            field=key,
                            cobol_value=c_val,
                            python_value=p_val,
                            numeric_delta=_numeric_delta(c_val, p_val),
                        )
                    )
        elif c_line != p_line:
            diffs.append(
                FieldDiff(
                    field="RAW_OUTPUT",
                    cobol_value=c_line,
                    python_value=p_line,
                    numeric_delta=_numeric_delta(c_line, p_line),
                )
            )

        is_match = cobol_res.success and python_res.success and len(diffs) == 0
        if is_match:
            passed += 1

        comparisons.append(
            CaseComparison(
                index=idx + 1,
                input_line=in_line,
                cobol_line=c_line,
                python_line=p_line,
                cobol_fields=c_fields,
                python_fields=p_fields,
                matched=is_match,
                differences=diffs,
            )
        )

    failed = total_cases - passed
    equivalent = cobol_res.success and python_res.success and total_cases > 0 and failed == 0

    if not cobol_res.success:
        badge: Literal["PASS", "DIFF", "ERROR"] = "ERROR"
        err_detail = cobol_res.compile_stderr.strip() or cobol_res.stderr.strip() or cobol_res.error
        summary = f"COBOL baseline unavailable: {err_detail}"
    elif not python_res.success:
        badge = "ERROR"
        summary = f"Python execution failed: {python_res.error or python_res.stderr}"
    elif equivalent:
        badge = "PASS"
        engine_note = "GnuCOBOL" if engine == "GNUCOBOL_LIVE" else "Simulated COBOL Baseline"
        summary = f"PASS: Behavioral equivalence verified across all {total_cases}/{total_cases} cases ({engine_note})."
    else:
        badge = "DIFF"
        summary = f"DIFF: {failed}/{total_cases} test case(s) diverged from COBOL fixed-point semantics."

    return VerificationReport(
        equivalent=equivalent,
        verdict_badge=badge,
        verification_engine=engine,
        total_cases=total_cases,
        passed_cases=passed,
        failed_cases=failed,
        cobol_result=cobol_res,
        python_result=python_res,
        cases=comparisons,
        summary=summary,
    )
