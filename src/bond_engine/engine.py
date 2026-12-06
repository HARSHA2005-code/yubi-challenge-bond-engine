"""Deterministic high-throughput batch pricing engine and JSON serialization."""

from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from bond_engine.curves import YieldCurve
from bond_engine.pricing import price_from_curve
from bond_engine.types import (
    AmortizationSlice,
    AmortizationType,
    BusinessDayConvention,
    CallPutOption,
    CompoundingConvention,
    CouponType,
    DayCountConvention,
    DiscountingConvention,
    FloatingRateSpec,
    MarketQuote,
    PricingResult,
    StepCoupon,
    StubConvention,
    TermSheet,
)


@dataclass(frozen=True)
class BatchResult:
    results: Tuple[PricingResult, ...]
    elapsed_ms: float
    throughput_bonds_per_sec: float
    digest_sha256: str


def _price_chunk_worker(
    args: Tuple[
        Sequence[TermSheet],
        date,
        date,
        Tuple[float, ...],
        Tuple[float, ...],
        DayCountConvention,
        Sequence[Decimal],
        bool,
        bool,
    ]
) -> List[PricingResult]:
    (
        chunk,
        settlement_date,
        val_date,
        tenors,
        dfs,
        curve_dc,
        z_spreads,
        compute_krd,
        compute_oas,
    ) = args
    curve = YieldCurve(val_date, tenors, dfs, day_count=curve_dc)
    out: List[PricingResult] = []
    for ts, z_bps in zip(chunk, z_spreads):
        out.append(
            price_from_curve(
                ts,
                settlement_date,
                curve,
                z_spread_bps=z_bps,
                compute_krd=compute_krd,
                compute_oas=compute_oas,
            )
        )
    return out


def pricing_result_to_dict(res: PricingResult) -> Dict[str, Any]:
    return {
        "bond_id": res.bond_id,
        "settlement_date": res.settlement_date.isoformat(),
        "clean_price": str(res.clean_price),
        "dirty_price": str(res.dirty_price),
        "accrued_interest": str(res.accrued_interest),
        "ytm": str(res.ytm) if res.ytm is not None else None,
        "z_spread_bps": str(res.z_spread_bps) if res.z_spread_bps is not None else None,
        "macaulay_duration": str(res.macaulay_duration),
        "modified_duration": str(res.modified_duration),
        "effective_duration": (
            str(res.effective_duration) if res.effective_duration is not None else None
        ),
        "dv01": str(res.dv01),
        "convexity": str(res.convexity),
        "ytw": str(res.ytw) if res.ytw is not None else None,
        "workout_date": res.workout_date.isoformat() if res.workout_date is not None else None,
        "oas_price": str(res.oas_price) if res.oas_price is not None else None,
        "key_rate_durations": [
            {"tenor": k, "duration": str(v)} for k, v in res.key_rate_durations
        ],
        "remaining_cash_flows": res.remaining_cash_flows,
    }


def canonical_digest(results: Sequence[PricingResult]) -> str:
    payload = json.dumps(
        [pricing_result_to_dict(r) for r in results],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class BondPricingEngine:
    """High-throughput deterministic pricing engine supporting single & multi-process execution."""

    def __init__(self, workers: int = 1) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.workers = workers

    def price_portfolio(
        self,
        term_sheets: Sequence[TermSheet],
        settlement_date: date,
        curve: YieldCurve,
        *,
        z_spreads_bps: Optional[Sequence[Decimal]] = None,
        compute_krd: bool = False,
        compute_oas: bool = False,
    ) -> BatchResult:
        n = len(term_sheets)
        spreads = (
            list(z_spreads_bps)
            if z_spreads_bps is not None
            else [Decimal("0")] * n
        )
        if len(spreads) != n:
            raise ValueError("z_spreads_bps length must match term_sheets length")

        t0 = time.perf_counter()
        if self.workers == 1 or n < 64:
            results = [
                price_from_curve(
                    ts,
                    settlement_date,
                    curve,
                    z_spread_bps=z_bps,
                    compute_krd=compute_krd,
                    compute_oas=compute_oas,
                )
                for ts, z_bps in zip(term_sheets, spreads)
            ]
        else:
            chunk_size = max(1, (n + self.workers - 1) // self.workers)
            tasks = []
            for start in range(0, n, chunk_size):
                end = min(n, start + chunk_size)
                tasks.append(
                    (
                        term_sheets[start:end],
                        settlement_date,
                        curve.valuation_date,
                        curve.tenors,
                        curve.discount_factors,
                        curve.day_count,
                        spreads[start:end],
                        compute_krd,
                        compute_oas,
                    )
                )
            results = []
            with ProcessPoolExecutor(max_workers=self.workers) as pool:
                for chunk_res in pool.map(_price_chunk_worker, tasks):
                    results.extend(chunk_res)

        elapsed_s = max(time.perf_counter() - t0, 1e-9)
        digest = canonical_digest(results)
        return BatchResult(
            results=tuple(results),
            elapsed_ms=elapsed_s * 1000.0,
            throughput_bonds_per_sec=n / elapsed_s,
            digest_sha256=digest,
        )


def parse_market_quotes(raw: Dict[str, Any]) -> Tuple[date, YieldCurve, List[MarketQuote]]:
    val_date = date.fromisoformat(raw["valuation_date"])
    quotes = [
        MarketQuote(
            instrument_type=q["instrument_type"],
            maturity_years=Decimal(str(q["maturity_years"])),
            rate=Decimal(str(q["rate"])),
            frequency=int(q.get("frequency", 2)),
            day_count=DayCountConvention(q.get("day_count", "ACT/365F")),
        )
        for q in raw["quotes"]
    ]
    curve = YieldCurve.bootstrap(val_date, quotes)
    return val_date, curve, quotes


def parse_term_sheet(d: Dict[str, Any]) -> TermSheet:
    steps = tuple(
        StepCoupon(
            effective_date=date.fromisoformat(s["effective_date"]),
            annual_rate=Decimal(str(s["annual_rate"])),
        )
        for s in d.get("step_coupons", [])
    )
    amorts = tuple(
        AmortizationSlice(
            payment_date=date.fromisoformat(a["payment_date"]),
            principal_pct=Decimal(str(a["principal_pct"])),
        )
        for a in d.get("amortization_schedule", [])
    )
    opts = tuple(
        CallPutOption(
            exercise_date=date.fromisoformat(o["exercise_date"]),
            strike_price_pct=Decimal(str(o["strike_price_pct"])),
            option_type=o.get("option_type", "CALL"),
        )
        for o in d.get("options", [])
    )
    fl = None
    if d.get("floating_spec") is not None:
        fs = d["floating_spec"]
        fl = FloatingRateSpec(
            index_name=fs["index_name"],
            spread_bps=Decimal(str(fs["spread_bps"])),
            cap_rate=Decimal(str(fs["cap_rate"])) if fs.get("cap_rate") is not None else None,
            floor_rate=Decimal(str(fs["floor_rate"])) if fs.get("floor_rate") is not None else None,
            fixing_override=(
                Decimal(str(fs["fixing_override"]))
                if fs.get("fixing_override") is not None
                else None
            ),
        )
    return TermSheet(
        bond_id=d["bond_id"],
        issue_date=date.fromisoformat(d["issue_date"]),
        maturity_date=date.fromisoformat(d["maturity_date"]),
        face_value=Decimal(str(d.get("face_value", "100"))),
        coupon_rate=Decimal(str(d.get("coupon_rate", "0"))),
        frequency=int(d.get("frequency", 2)),
        coupon_type=CouponType(d.get("coupon_type", "FIXED")),
        day_count=DayCountConvention(d.get("day_count", "ACT/ACT_ICMA")),
        payment_bdc=BusinessDayConvention(d.get("payment_bdc", "MODIFIED_FOLLOWING")),
        accrual_bdc=BusinessDayConvention(d.get("accrual_bdc", "UNADJUSTED")),
        calendar=d.get("calendar", "NONE"),
        stub=StubConvention(d.get("stub", "SHORT_FIRST")),
        end_of_month=bool(d.get("end_of_month", True)),
        dated_date=date.fromisoformat(d["dated_date"]) if d.get("dated_date") else None,
        first_coupon_date=(
            date.fromisoformat(d["first_coupon_date"]) if d.get("first_coupon_date") else None
        ),
        penultimate_coupon_date=(
            date.fromisoformat(d["penultimate_coupon_date"])
            if d.get("penultimate_coupon_date")
            else None
        ),
        amortization_type=AmortizationType(d.get("amortization_type", "BULLET")),
        amortization_schedule=amorts,
        step_coupons=steps,
        floating_spec=fl,
        options=opts,
        ex_dividend_days=int(d.get("ex_dividend_days", 0)),
        currency=d.get("currency", "INR"),
        compounding=CompoundingConvention(d.get("compounding", "PERIODIC")),
        discounting=DiscountingConvention(d.get("discounting", "STREET")),
    )
