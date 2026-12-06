"""Reproducible throughput, latency, and cross-worker determinism benchmarks."""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import List, Tuple

from bond_engine.curves import YieldCurve
from bond_engine.engine import BondPricingEngine
from bond_engine.pricing import price_from_curve
from bond_engine.types import (
    AmortizationType,
    BusinessDayConvention,
    CouponType,
    DayCountConvention,
    FloatingRateSpec,
    MarketQuote,
    TermSheet,
)


@dataclass(frozen=True)
class BenchmarkReport:
    bond_count: int
    workers: int
    single_elapsed_ms: float
    single_throughput_bps: float
    parallel_elapsed_ms: float
    parallel_throughput_bps: float
    speedup: float
    p50_latency_us: float
    p95_latency_us: float
    p99_latency_us: float
    deterministic_sha256_match: bool
    digest_sha256: str
    curve_max_repricing_error: float


def generate_synthetic_portfolio(
    n: int,
    valuation_date: date = date(2026, 12, 6),
) -> Tuple[YieldCurve, List[MarketQuote], List[TermSheet]]:
    quotes = [
        MarketQuote("DEPOSIT", Decimal("0.25"), Decimal("0.0645"), 1, DayCountConvention.ACT_365F),
        MarketQuote("DEPOSIT", Decimal("0.50"), Decimal("0.0660"), 1, DayCountConvention.ACT_365F),
        MarketQuote("PAR_BOND", Decimal("1.0"), Decimal("0.0675"), 2, DayCountConvention.ACT_ACT_ICMA),
        MarketQuote("PAR_BOND", Decimal("2.0"), Decimal("0.0692"), 2, DayCountConvention.ACT_ACT_ICMA),
        MarketQuote("PAR_BOND", Decimal("5.0"), Decimal("0.0718"), 2, DayCountConvention.ACT_ACT_ICMA),
        MarketQuote("PAR_BOND", Decimal("10.0"), Decimal("0.0738"), 2, DayCountConvention.ACT_ACT_ICMA),
        MarketQuote("PAR_BOND", Decimal("15.0"), Decimal("0.0745"), 2, DayCountConvention.ACT_ACT_ICMA),
    ]
    curve = YieldCurve.bootstrap(valuation_date, quotes)
    dcs = [
        DayCountConvention.ACT_ACT_ICMA,
        DayCountConvention.THIRTY_360_US,
        DayCountConvention.ACT_365F,
        DayCountConvention.ACT_360,
    ]
    freqs = [1, 2, 4]
    bonds: List[TermSheet] = []
    for i in range(n):
        yrs = 2 + (i % 12)
        issue = date(2024, 1, 15) + timedelta(days=(i % 90))
        mat = date(issue.year + yrs, issue.month, min(issue.day, 28))
        dc = dcs[i % len(dcs)]
        freq = freqs[i % len(freqs)]
        mod = i % 10
        if mod == 0:
            ctype = CouponType.ZERO
            freq_use = 0
            amort = AmortizationType.BULLET
            fl = None
        elif mod == 1:
            ctype = CouponType.FIXED
            freq_use = freq
            amort = AmortizationType.LINEAR
            fl = None
        elif mod == 2:
            ctype = CouponType.FLOATING
            freq_use = 4
            amort = AmortizationType.BULLET
            fl = FloatingRateSpec("MIBOR_3M", Decimal("115"), Decimal("0.11"), Decimal("0.05"))
        else:
            ctype = CouponType.FIXED
            freq_use = freq
            amort = AmortizationType.BULLET
            fl = None

        bonds.append(
            TermSheet(
                bond_id=f"BENCH-{i:05d}",
                issue_date=issue,
                maturity_date=mat,
                face_value=Decimal("100"),
                coupon_rate=Decimal("0.068") + Decimal(i % 25) * Decimal("0.001"),
                frequency=freq_use,
                coupon_type=ctype,
                day_count=dc,
                payment_bdc=BusinessDayConvention.MODIFIED_FOLLOWING,
                calendar="IN_MUMBAI" if i % 2 == 0 else "NONE",
                amortization_type=amort,
                floating_spec=fl,
            )
        )
    return curve, quotes, bonds


def run_benchmark(bond_count: int = 1000, workers: int = 4) -> BenchmarkReport:
    val_date = date(2026, 12, 6)
    settlement = date(2026, 12, 8)
    curve, quotes, bonds = generate_synthetic_portfolio(bond_count, val_date)
    max_err = curve.verify_calibration(quotes)

    # Measure single-bond latency distribution on a 250-bond deterministic slice
    sample_slice = bonds[: min(250, bond_count)]
    latencies_us: List[float] = []
    for b in sample_slice:
        t_s = time.perf_counter()
        price_from_curve(b, settlement, curve)
        latencies_us.append((time.perf_counter() - t_s) * 1_000_000.0)
    latencies_us.sort()
    p50 = statistics.median(latencies_us)
    p95 = latencies_us[min(len(latencies_us) - 1, int(0.95 * len(latencies_us)))]
    p99 = latencies_us[min(len(latencies_us) - 1, int(0.99 * len(latencies_us)))]

    single_engine = BondPricingEngine(workers=1)
    single_res = single_engine.price_portfolio(bonds, settlement, curve)

    par_engine = BondPricingEngine(workers=workers)
    par_res = par_engine.price_portfolio(bonds, settlement, curve)

    return BenchmarkReport(
        bond_count=bond_count,
        workers=workers,
        single_elapsed_ms=single_res.elapsed_ms,
        single_throughput_bps=single_res.throughput_bonds_per_sec,
        parallel_elapsed_ms=par_res.elapsed_ms,
        parallel_throughput_bps=par_res.throughput_bonds_per_sec,
        speedup=single_res.elapsed_ms / max(par_res.elapsed_ms, 1e-9),
        p50_latency_us=p50,
        p95_latency_us=p95,
        p99_latency_us=p99,
        deterministic_sha256_match=(single_res.digest_sha256 == par_res.digest_sha256),
        digest_sha256=single_res.digest_sha256,
        curve_max_repricing_error=max_err,
    )
