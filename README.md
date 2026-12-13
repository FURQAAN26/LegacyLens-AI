# LegacyLens AI

**Tagline:** *Gemini proposes. Code proves. Humans decide.*

**CODERED '26 (Round 2) · Track 01 (PS 01 — Verified AI Modernization of Legacy Code) · Niveus Solutions Track**

---

## Overview

Legacy banking, payroll, and inventory systems depend on decades-old **COBOL** modules governed by strict fixed-point decimal semantics (`PIC S9(9)V99`, `ROUNDED` half-away-from-zero vs. unrounded decimal truncation). Naive LLM translations frequently emit Python `float` and `round()` (IEEE-754 binary floating-point + banker's rounding), silently introducing penny-level financial drift.

**LegacyLens AI** treats every AI-generated translation as an **unverified proposal**:
1. **Parse & Analyze (`backend/cobol_parser.py`):** Extracts `PROGRAM-ID`, `DATA DIVISION` `PIC` fixed-point fields, `COPY` copybooks, paragraphs, and `ROUNDED` vs. truncated arithmetic statements.
2. **Gemini-Powered Translation (`backend/gemini_client.py`):** Calls Google Gemini (`gemini-4-hydrogen` via `google-genai` Interactions API) with structured JSON schemas, mapping COBOL `WORKING-STORAGE` variables and paragraphs into modular Python, with HTTP `429`/timeout retries and an explicit Offline Fallback Simulator.
3. **Automated Execution & Diff Verification (`backend/sandbox.py`):** Independently executes GnuCOBOL (`cobc -x` when installed, or a clearly labelled Simulated COBOL Fixed-Point Baseline) alongside isolated Python (`python -I`), comparing every output field-by-field and issuing a **PASS / DIFF** badge with execution metrics.
4. **Governance & Audit Export (`backend/app.py`):** Enforces a human approval gate, logs immutable audit trails to `data/runs/*.json`, and exports downloadable `.py` modules and `.md` verification reports.

---

## System Architecture

```mermaid
flowchart LR
    A["1. Upload / Select COBOL<br/>(INTCALC, PAYROLL, INVLEDGER)"] --> B["Deterministic COBOL AST Parser<br/>(PICs, ROUNDED vs Truncated, COPY)"]
    B --> C["2. Gemini Proposal Engine<br/>(google-genai / Offline Fallback)"]
    C --> D["3. Differential Execution Sandbox<br/>(COBOL Baseline vs python -I)"]
    D -->|DIFF Detected| E["Root-Cause Analysis & Auto-Repair"]
    E --> C
    D -->|PASS Verified| F["4. Human Sign-Off & Report Export<br/>(data/runs/*.json & reports/*.md)"]
```

---

## Sample COBOL Benchmarks & Drift Caught

| Sample Module | Input Record | Naive Python (`float` + `round()`) | COBOL Fixed-Point Semantics | Root Cause |
|---|---|---|---|---|
| `INTCALC.cbl` (Banking) | `S 1012.50 292 S 0` | `34.42` | **`34.43`** | `34.425` rounds half-away-from-zero in COBOL `ROUNDED` vs. half-to-even in Python `round()` |
| `INTCALC.cbl` (Banking) | `C 12345.67 30 S 0` | `10.15` | **`10.14`** | `10.1471...` truncates when COBOL omits `ROUNDED` |
| `PAYROLL.cbl` (Payroll) | `E101 85.00 25.50 N` | `334.69` | **`334.68`** | Federal tax `2231.25 × 0.15 = 334.6875` truncates in COBOL |
| `INVLEDGER.cbl` (Inventory) | `SKU-101 25 10.10 R 25` | `507.52` | **`507.53`** | Carrying valuation `505.00 × 1.005 = 507.525` uses COBOL `ROUNDED` |
| `INVLEDGER.cbl` (Inventory) | `SKU-102 30 13.50 R 25` | `8.44` | **`8.43`** | Restock fee `337.50 × 0.025 = 8.4375` truncates in COBOL |

---

## Setup & Running Locally

### Option 1: Local Python (Windows / macOS / Linux)

```bash
git clone https://github.com/FURQAAN26/LegacyLens-AI.git
cd LegacyLens-AI

python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Optional: set GEMINI_API_KEY in .env (runs in Offline Fallback Mode if unset)

uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```
Open **`http://127.0.0.1:8000`** and click **`▶ Watch 1-Cent Bug Demo`**.

### Option 2: Docker (Includes Real GnuCOBOL `cobc`)

```bash
docker build -t legacylens-ai .
docker run -p 8000:8000 -e GEMINI_API_KEY="optional-key" legacylens-ai
```

### Automated Tests & Evaluation

```bash
pytest -v
python eval/run_eval.py --mode offline
```

---

## Repository Structure

```text
LegacyLens-AI/
├── .github/workflows/ci.yml   # GitHub Actions CI (gnucobol + pytest + eval)
├── backend/
│   ├── __init__.py
│   ├── app.py                 # FastAPI server, API routes & audit persistence
│   ├── cobol_parser.py        # Static COBOL AST / PIC / ROUNDED parser
│   ├── gemini_client.py       # google-genai Interactions client + fallback
│   └── sandbox.py             # GnuCOBOL / baseline & isolated python -I runner
├── cobol/sample/
│   ├── INTCALC.cbl            # Banking interest & fees (8 branches)
│   ├── PAYROLL.cbl            # Biweekly payroll, overtime & taxes
│   ├── INVLEDGER.cbl          # Inventory ledger, backorder & valuation
│   ├── test_inputs.txt
│   ├── payroll_inputs.txt
│   ├── inventory_inputs.txt
│   └── PROVENANCE.md
├── frontend/
│   ├── index.html             # Tailwind CSS verification workbench
│   ├── app.js                 # Upload, custom builder, PASS/DIFF, downloads
│   └── styles.css
├── eval/run_eval.py           # Automated drift-catch -> repair -> PASS eval
├── tests/test_legacylens.py   # End-to-end pytest suite
├── data/runs/                 # Local JSON audit logs
├── reports/                   # Exported verification reports
├── Dockerfile
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## Future Enterprise Roadmap

1. **Multi-File Copybook & JCL Resolution:** Recursive `COPY` dependency graphs, VSAM/DB2 data-access adapters, and JCL job orchestration.
2. **Cloud-Scale Parallel Verification:** Sharded Google Cloud Run Jobs executing millions of production batch records with deterministic diffing.
3. **CI/CD Migration Gates:** Automated GitHub Actions / Cloud Build quality gates blocking PR merges on any `$0.01+` behavioral divergence.
4. **Automated Test Suite Synthesis:** AI-generated boundary and negative test cases targeting uncovered `PROCEDURE DIVISION` branches.
