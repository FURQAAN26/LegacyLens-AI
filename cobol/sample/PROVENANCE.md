# Provenance & Licensing — Sample COBOL Modules

## Authorship & License
- **Modules:** `INTCALC.cbl`, `PAYROLL.cbl`, `INVLEDGER.cbl`
- **Author:** Self-authored originally for **LegacyLens AI** (CODERED '26 — Niveus Solutions Track)
- **License:** MIT License
- **External Code / Datasets:** None. All COBOL modules and input suites are synthetic and created specifically to benchmark COBOL fixed-point decimal semantics (`ROUNDED` half-away-from-zero vs. unrounded truncation) against AI-generated Python code.

## Critical Financial Drift Cases
| Module | Input | COBOL Semantics | Naive Python (`float` + `round()`) |
|---|---|---|---|
| `INTCALC.cbl` | `S 1012.50 292 S 0` | `INT=34.43` (`ROUNDED`) | `34.42` |
| `INTCALC.cbl` | `C 12345.67 30 S 0` | `INT=10.14` (truncated) | `10.15` |
| `PAYROLL.cbl` | `E101 85.00 25.50 N` | `TAX=334.68` (truncated) | `334.69` |
| `INVLEDGER.cbl` | `SKU-101 25 10.10 R 25` | `VAL=507.53` (`ROUNDED`) | `507.52` |
| `INVLEDGER.cbl` | `SKU-102 30 13.50 R 25` | `FEE=8.43` (truncated) | `8.44` |
