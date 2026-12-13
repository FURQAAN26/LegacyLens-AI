"""Deterministic static parser for COBOL source code.

Extracts structural metadata (PROGRAM-ID, COPY copybooks, DATA DIVISION PIC
fixed-point declarations, PROCEDURE DIVISION paragraphs, and ROUNDED vs.
unrounded arithmetic operations) before Gemini proposes a Python translation.
"""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, Field


class PicField(BaseModel):
    """Parsed COBOL DATA DIVISION picture declaration."""

    level: str
    name: str
    pic: str
    usage: str = "DISPLAY"
    signed: bool = False
    decimal_places: int = 0


class ArithmeticOp(BaseModel):
    """Parsed COBOL arithmetic statement indicating ROUNDED vs. truncated semantics."""

    line_no: int
    verb: str
    target: str
    rounded: bool
    snippet: str


class ParsedCobolSummary(BaseModel):
    """Structured static analysis summary of a COBOL program."""

    program_id: str = "UNKNOWN"
    divisions: list[str] = Field(default_factory=list)
    copybooks: list[str] = Field(default_factory=list)
    paragraphs: list[str] = Field(default_factory=list)
    pic_fields: list[PicField] = Field(default_factory=list)
    arithmetic_ops: list[ArithmeticOp] = Field(default_factory=list)
    rounded_count: int = 0
    truncated_count: int = 0
    branch_count: int = 0
    risk_notes: list[str] = Field(default_factory=list)


_DIV_RE = re.compile(r"^\s*(IDENTIFICATION|ENVIRONMENT|DATA|PROCEDURE)\s+DIVISION\b", re.IGNORECASE)
_PROG_ID_RE = re.compile(r"PROGRAM-ID\.\s*([A-Z0-9_-]+)", re.IGNORECASE)
_COPY_RE = re.compile(r"^\s*COPY\s+([A-Z0-9_.-]+)", re.IGNORECASE)
_PIC_RE = re.compile(
    r"^\s*(\d{2})\s+([A-Z0-9_-]+)\s+(?:PIC|PICTURE)(?:\s+IS)?\s+([^\s.]+)(.*)$",
    re.IGNORECASE,
)
_PARA_RE = re.compile(r"^\s{0,7}([0-9A-Z][A-Z0-9_-]*)\.\s*$", re.IGNORECASE)
_ARITH_RE = re.compile(
    r"\b(COMPUTE|ADD|SUBTRACT|MULTIPLY|DIVIDE)\s+([A-Z0-9_-]+)(.*)$",
    re.IGNORECASE,
)
_BRANCH_RE = re.compile(r"\b(IF|EVALUATE|WHEN)\b", re.IGNORECASE)


def _count_decimal_places(pic: str) -> int:
    upper = pic.upper()
    if "V" in upper:
        after_v = upper.split("V", 1)[1]
    elif "." in upper:
        after_v = upper.split(".", 1)[1]
    else:
        return 0
    repeat_match = re.search(r"9\((\d+)\)", after_v)
    if repeat_match:
        return int(repeat_match.group(1))
    return after_v.count("9")


def _strip_cobol_comment(raw_line: str) -> Optional[str]:
    if not raw_line.strip():
        return None
    if len(raw_line) >= 7 and raw_line[6] in ("*", "/"):
        return None
    stripped = raw_line.strip()
    if stripped.startswith("*>") or stripped.startswith("*"):
        return None
    if len(raw_line) > 7 and raw_line[:6].isdigit():
        return raw_line[6:72]
    return raw_line[:72] if len(raw_line) > 72 and raw_line.startswith("      ") else raw_line


def parse_cobol_source(source_code: str) -> ParsedCobolSummary:
    """Parse COBOL source into structured metadata for verification and AI grounding."""
    program_id = "UNKNOWN"
    divisions: list[str] = []
    copybooks: list[str] = []
    paragraphs: list[str] = []
    pic_fields: list[PicField] = []
    arithmetic_ops: list[ArithmeticOp] = []
    branch_count = 0
    in_procedure = False

    lines = source_code.splitlines()
    for idx, raw_line in enumerate(lines, start=1):
        code_line = _strip_cobol_comment(raw_line)
        if code_line is None:
            continue

        prog_match = _PROG_ID_RE.search(code_line)
        if prog_match:
            program_id = prog_match.group(1).upper()

        div_match = _DIV_RE.match(code_line)
        if div_match:
            div_name = div_match.group(1).upper()
            if div_name not in divisions:
                divisions.append(div_name)
            in_procedure = div_name == "PROCEDURE"
            continue

        copy_match = _COPY_RE.match(code_line)
        if copy_match:
            cpy = copy_match.group(1).rstrip(".").upper()
            if cpy not in copybooks:
                copybooks.append(cpy)

        pic_match = _PIC_RE.match(code_line)
        if pic_match and not in_procedure:
            level, name, pic_clause, tail = pic_match.groups()
            usage = "DISPLAY"
            upper_tail = tail.upper()
            for u in ("COMP-3", "COMP-5", "COMP", "BINARY", "PACKED-DECIMAL"):
                if u in upper_tail:
                    usage = u
                    break
            pic_fields.append(
                PicField(
                    level=level,
                    name=name.upper(),
                    pic=pic_clause.upper(),
                    usage=usage,
                    signed="S" in pic_clause.upper() or "-" in pic_clause,
                    decimal_places=_count_decimal_places(pic_clause),
                )
            )
            continue

        if in_procedure:
            para_match = _PARA_RE.match(code_line.rstrip())
            if para_match:
                p_name = para_match.group(1).upper()
                if p_name not in ("EXIT", "END-IF", "END-PERFORM") and p_name not in paragraphs:
                    paragraphs.append(p_name)

            branch_count += len(_BRANCH_RE.findall(code_line))

            arith_match = _ARITH_RE.search(code_line)
            if arith_match:
                verb, target, _ = arith_match.groups()
                window = code_line
                if idx < len(lines):
                    next_code = _strip_cobol_comment(lines[idx]) or ""
                    window = f"{code_line} {next_code}"
                is_rounded = bool(re.search(r"\bROUNDED\b", window, re.IGNORECASE))
                arithmetic_ops.append(
                    ArithmeticOp(
                        line_no=idx,
                        verb=verb.upper(),
                        target=target.upper(),
                        rounded=is_rounded,
                        snippet=code_line.strip(),
                    )
                )

    rounded_count = sum(1 for op in arithmetic_ops if op.rounded)
    truncated_count = sum(1 for op in arithmetic_ops if not op.rounded)

    risk_notes: list[str] = []
    decimal_pics = [f for f in pic_fields if f.decimal_places > 0]
    if decimal_pics:
        risk_notes.append(
            f"{len(decimal_pics)} fixed-point decimal PIC field(s) detected; binary float risks penny drift."
        )
    if rounded_count > 0 and truncated_count > 0:
        risk_notes.append(
            f"Mixed semantics: {rounded_count} ROUNDED (half-away-from-zero) and "
            f"{truncated_count} unrounded (truncated) operations."
        )
    elif truncated_count > 0:
        risk_notes.append(
            f"{truncated_count} unrounded arithmetic statement(s) truncate toward zero by COBOL semantics."
        )
    if copybooks:
        risk_notes.append(f"External COPYBOOK dependencies detected: {', '.join(copybooks)}.")

    return ParsedCobolSummary(
        program_id=program_id,
        divisions=divisions,
        copybooks=copybooks,
        paragraphs=paragraphs,
        pic_fields=pic_fields,
        arithmetic_ops=arithmetic_ops,
        rounded_count=rounded_count,
        truncated_count=truncated_count,
        branch_count=branch_count,
        risk_notes=risk_notes,
    )
