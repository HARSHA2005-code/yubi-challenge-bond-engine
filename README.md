# Yubi High-Precision Bond Pricing & Demand Elasticity Engine

Deterministic, zero-external-runtime-dependency fixed-income engine for **Problem Statement 1: High-Precision Bond Pricing Engine** (Yubi Engineering Campus Challenge).

## Architectural Execution Flow

```
TermSheet + MarketQuote[] + DemandModel
   │
   ▼
[1] HolidayCalendar & Business-Day Adjustment (calendar.py)
   │  UNADJUSTED / FOLLOWING / MODIFIED_FOLLOWING / PRECEDING / IN_MUMBAI / US_NY / TARGET
   ▼
[2] Deterministic Schedule Builder & Day-Count Engine (schedule.py, daycount.py)
   │  28-digit Decimal math | ACT/360, ACT/365F, ACT/ACT ISDA & ICMA (long stubs),
   │  30/360 US, 30E/360, 30E/360 ISDA | Bullet, Linear/Custom Amortizing, Step-Up, FRN
   ▼
[3] Yield Curve Bootstrapper (curves.py)
   │  Sequential Deposit + Par-Bond bootstrapping with log-linear DF interpolation (<1e-14 error)
   ▼
[4] Pricing, Risk & Embedded Options (pricing.py)
   │  Clean/Dirty/Accrued (incl. ex-div), safeguarded Newton+Brent YTM & Z-Spread,
   │  Macaulay/Modified/Effective Duration, DV01, Convexity, Key-Rate Durations,
   │  Yield-to-Worst & Ho-Lee Binomial Lattice OAS
   ▼
[5] Primary Issuance Price Elasticity & Clearing Solver (elasticity.py)
   │  Isoelastic, Logistic Bookbuilding, & Order-Book Pro-Rata Clearing + Yield Elasticity
   ▼
[6] Deterministic Batch Engine & SHA-256 Parity Verification (engine.py, benchmark.py)
```

## Repository Structure

```
yubi-challenge-bond-engine/
├── README.md
├── SUBMISSION.md
├── Dockerfile
├── Makefile
├── pyproject.toml
├── data/
│   ├── sample_market.json
│   └── sample_bonds.json
├── src/bond_engine/
│   ├── __init__.py
│   ├── __main__.py
│   ├── types.py
│   ├── calendar.py
│   ├── daycount.py
│   ├── schedule.py
│   ├── curves.py
│   ├── pricing.py
│   ├── elasticity.py
│   ├── engine.py
│   ├── benchmark.py
│   └── cli.py
└── tests/
    ├── test_daycount.py
    ├── test_schedule.py
    ├── test_curves.py
    ├── test_pricing.py
    ├── test_elasticity.py
    ├── test_invariants.py
    └── test_cli_e2e.py
```

## One-Command Execution Routine

Run the complete end-to-end pipeline (curve bootstrapping, 6-instrument complex portfolio valuation, primary issuance demand-elasticity clearing, and 1,000-bond throughput/determinism benchmark) in ~2 seconds:

**Via Docker (recommended pinned environment):**
```bash
docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine
```

**Via Make:**
```bash
make run
```

**Via Python (Windows PowerShell / Linux / macOS):**
```powershell
$env:PYTHONPATH="src"; python -m bond_engine run
```
```bash
PYTHONPATH=src python3 -m bond_engine run
```

## Running Tests & Benchmarks

```bash
# Full unit, edge-case, and randomized invariant verification suite (26 test cases)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Standalone throughput & SHA-256 cross-worker parity benchmark
PYTHONPATH=src python3 -m bond_engine benchmark --count 2000 --workers 4

# Export full evaluation JSON report
PYTHONPATH=src python3 -m bond_engine run --json --out artifacts/evaluation_report.json
```
