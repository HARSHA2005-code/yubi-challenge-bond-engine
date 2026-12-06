**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine  
**Candidate Name:** Harsha Vardhan Mutyala  
**Institution & Roll Identifier:** Vellore Institute Of Technology | 23BAI0164  
**GitHub Repository Link:** https://github.com/HARSHA2005-code/yubi-challenge-bond-engine  
**Target Commit Hash:** d6f44bf06d69741dd03b1fa352cb64c023239eee

## 1. Problem Definition
Institutional debt platforms require a deterministic pricing engine capable of valuing heterogeneous fixed-income securities across complex term-sheet conventions, calibrated yield curves, and primary-issuance demand elasticity without floating-point drift or environmental non-determinism.

## 2. Solution Approach with Use Case
**User Flow (Secondary Valuation & Primary DCM Issuance):**
1. Load market deposit/par-bond quotes and bootstrap a zero-discount curve.
2. Parse bond term sheets (`FIXED`, `ZERO`, `STEP_UP`, `FLOATING`, `LINEAR`/`CUSTOM` amortizing, `CALL`/`PUT` options) and generate exact accrual/payment schedules across financial calendars.
3. Compute clean/dirty prices, accrued interest, YTM, Z-spread, duration/DV01/convexity, key-rate durations, Yield-to-Worst, and binomial-tree OAS.
4. Model investor demand via logistic bookbuilding or discrete limit-order books to clear primary issuances, compute point/yield elasticity, and allocate pro-rata.

**Key Design Trade-off:** Zero external runtime dependencies using Python's C-accelerated `Decimal` (`prec=28`) for cash-flow accounting and IEEE-754 `float` for iterative root-finding/lattices. This guarantees 100% container reproducibility while retaining sub-millisecond median latency.

## 3. User Interface Design
Provides a structured CLI (`python -m bond_engine run | benchmark`) emitting either formatted fixed-width valuation/clearing tables for desk analysts or canonical JSON (`--json --out`) containing curve calibration error, SHA-256 batch digests, per-bond risk metrics, and demand sensitivity ladders.

## 4. System Architecture & Technical Approach
- **Day-Count & Schedules:** Exact 28-digit `Decimal` fractions for `ACT/360`, `ACT/365F`, `ACT/ACT_ISDA`, `ACT/ACT_ICMA` (with Rule 251 quasi-period long-stub splitting), `30/360_US`, `30E/360`, and `30E/360_ISDA`. Anchor-offset month arithmetic preserves end-of-month across February boundaries.
- **Curve Bootstrapping:** Sequential bootstrapping solves par-bond residuals via bracketed bisection with piecewise log-linear discount-factor interpolation (piecewise-constant forward rates).
- **Solvers & Lattice:** YTM and Z-spread use a safeguarded Newton-Raphson/Brent hybrid with analytical derivatives inside $[-0.90f, 10.0]$. Embedded options use a Ho-Lee binomial short-rate tree calibrated via forward Arrow-Debreu state prices.
- **Demand Elasticity:** Supports isoelastic ($Q_0(P/P_0)^\varepsilon$), logistic ($Q_{\max}/(1+e^{\kappa(P-P_{\text{mid}})})$), and smoothed kernel order-book models, solving $Q(P^*)\ge S$ and deriving yield elasticity $\varepsilon_y = -\varepsilon_d D_{\text{mod}} y$.

## 5. Invariants, Concurrency & Edge Conditions
**Verified Invariants:**
- Exact principal conservation ($\sum \text{principal}_k = \text{face\_value}$) via final-period residual reconciliation.
- Clean + Accrued = Dirty identity (including negative ex-dividend accrued interest).
- Strict price-yield monotonicity ($y_1 < y_2 \implies P_1 > P_2$) and positive convexity (Jensen's inequality).
- YTM/Z-spread round-trip parity ($<10^{-7}$) and analytical vs. finite-difference DV01 agreement.
- Pro-rata order-book allocation cap ($\sum \text{alloc}_i \le \text{issue\_size}$).
- Cross-worker determinism: single-process and multi-process batches preserve ordering and produce bit-identical canonical JSON SHA-256 digests.

**Edge Cases Tested:** Leap-year `ACT/ACT_ISDA` splits, `ACT/ACT_ICMA` long stubs, EOM Feb-29 schedules, negative (-3%) and distressed (+65%) yields, ex-dividend windows, callable vs. bullet upper bounds, and zero-length intervals.

## 6. Empirical Benchmarks & Performance Metrics
*Environment:* Python 3.15.2 on Windows, zero external dependencies, 2,000 mixed bonds (fixed, zero, linear-amortizing, capped/floored FRN):
- **Curve Calibration Max Error:** $9.881 \times 10^{-15}$ (synthetic 7-node curve) and $8.660 \times 10^{-15}$ (8-node sample curve).
- **Single-Worker Throughput:** **632 bonds/s** (3,164.9 ms for 2,000 bonds).
- **Parallel (4 Workers) Throughput:** **1,127 bonds/s** (1,774.8 ms, **1.78× speedup**), **SHA-256 Parity = True**.
- **Per-Bond Latency:** `p50 = 811.3 µs`, `p95 = 11,550.4 µs`, `p99 = 19,982.1 µs`.

## 7. Trade-Off Analysis & Scalability Limits
- **Python vs. Compiled Rust/C++:** Pure stdlib Python eliminates native build failures at the cost of ~5–10× raw loop overhead compared to SIMD Rust.
- **Process Spawn Overhead:** `ProcessPoolExecutor` on Windows incurs process-spawn overhead, limiting 4-worker speedup on 2,000 bonds to 1.78× (stronger scaling emerges at 10,000+ bonds).
- **10× Scale Bottlenecks & Remediation:** At 20,000+ bonds or real-time tick repricing, schedule regeneration per quote and Python object overhead dominate. Remediation: cache immutable `CashFlow` schedules keyed by term-sheet hash, evaluate cash-flow arrays in vectorized Cython/Rust/NumPy SIMD kernels, and pre-warm persistent worker pools.

## 8. AI Assistance Audit Log (Mandatory)
- **AI Tools Used:** Antigravity Agentic Coding Assistant (Gemini 4 Hydrogen).
- **Diagnosed Flaws & Fixes:**
  1. *Off-Cycle Call Exercise Truncation:* Initial `compute_ytw` filtered `cf.payment_date <= exercise_date` without accruing stub coupon interest up to off-cycle call dates, understating call cash flows. Fixed by computing stub `year_fraction` from the prior coupon date to `exercise_date`.
  2. *Triple Schedule-Exponent Recomputation & Context Overhead:* Initial `price_from_curve` recomputed `_remaining_flows_and_exponents` three times and invoked `decimal.localcontext()` per cash flow, inflating `p99` latency to 75.5 ms (161 bonds/s). Fixed by sharing precomputed flow arrays, folding $\pm 1\text{ bp}$ curve bumps inline, and using a module-level `Context(prec=28)`—reducing `p99` latency ~3.8× to 19.98 ms and boosting parallel throughput to 1,127 bonds/s.
