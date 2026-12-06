"""Randomized property-based invariant verification and adversarial edge-case suite."""

import random
import unittest
from datetime import date, timedelta
from decimal import Decimal

from bond_engine.curves import YieldCurve
from bond_engine.daycount import year_fraction
from bond_engine.engine import BondPricingEngine
from bond_engine.pricing import price_from_curve, price_from_yield, solve_ytm
from bond_engine.schedule import build_schedule
from bond_engine.types import (
    AmortizationType,
    BusinessDayConvention,
    CouponType,
    DayCountConvention,
    StubConvention,
    TermSheet,
)


class TestSystemInvariants(unittest.TestCase):
    def _random_term_sheet(self, rng: random.Random, idx: int) -> TermSheet:
        dcs = list(DayCountConvention)
        freqs = [1, 2, 4, 12]
        stubs = [
            StubConvention.SHORT_FIRST,
            StubConvention.LONG_FIRST,
            StubConvention.SHORT_LAST,
        ]
        issue = date(2025, 1, 1) + timedelta(days=rng.randint(0, 365))
        years = rng.randint(2, 12)
        mat = date(issue.year + years, rng.randint(1, 12), rng.randint(1, 28))
        is_zero = (idx % 7 == 0)
        freq = 0 if is_zero else rng.choice(freqs)
        ctype = CouponType.ZERO if is_zero else CouponType.FIXED
        amort = (
            AmortizationType.LINEAR
            if (not is_zero and idx % 5 == 0)
            else AmortizationType.BULLET
        )
        return TermSheet(
            bond_id=f"INV-{idx:04d}",
            issue_date=issue,
            maturity_date=mat,
            face_value=Decimal(str(rng.choice([100, 1000]))),
            coupon_rate=Decimal("0") if is_zero else Decimal(f"0.0{rng.randint(3, 12)}"),
            frequency=freq,
            coupon_type=ctype,
            day_count=rng.choice(dcs),
            payment_bdc=BusinessDayConvention.MODIFIED_FOLLOWING,
            calendar=rng.choice(["NONE", "IN_MUMBAI", "US_NY"]),
            stub=rng.choice(stubs),
            amortization_type=amort,
        )

    def test_randomized_financial_invariants(self) -> None:
        rng = random.Random(20261206)
        settle = date(2026, 12, 8)

        for i in range(120):
            ts = self._random_term_sheet(rng, i)
            sched = build_schedule(ts)

            # Invariant 1: Exact Principal Conservation
            self.assertEqual(
                sum(cf.principal_amount for cf in sched),
                ts.face_value,
                f"Principal conservation violated for {ts.bond_id}",
            )

            # Invariant 2: Clean + Accrued == Dirty
            y1 = Decimal(f"{rng.uniform(-0.02, 0.06):.4f}")
            y2 = y1 + Decimal("0.0400")
            y_mid = (y1 + y2) / Decimal("2")

            r1 = price_from_yield(ts, settle, y1, schedule=sched)
            r_mid = price_from_yield(ts, settle, y_mid, schedule=sched)
            r2 = price_from_yield(ts, settle, y2, schedule=sched)

            self.assertLessEqual(
                abs(r1.dirty_price - (r1.clean_price + r1.accrued_interest)),
                Decimal("0.00000002"),
            )

            # Invariant 3: Strict Price-Yield Monotonicity (y1 < y_mid < y2 => P1 > P_mid > P2)
            self.assertGreater(r1.dirty_price, r_mid.dirty_price)
            self.assertGreater(r_mid.dirty_price, r2.dirty_price)

            # Invariant 4: Positive Convexity (Jensen's Inequality)
            self.assertGreater(float(r_mid.convexity), 0.0)
            avg_end_p = (r1.dirty_price + r2.dirty_price) / Decimal("2")
            self.assertLess(r_mid.dirty_price, avg_end_p)

            # Invariant 5: YTM Round-Trip Exactness
            solved_y = solve_ytm(ts, settle, r_mid.clean_price, is_clean=True, schedule=sched)
            self.assertAlmostEqual(float(solved_y), float(y_mid), places=7)

            # Invariant 6: Modified Duration / DV01 Finite-Difference Consistency
            dy = Decimal("0.0001")
            p_up = price_from_yield(ts, settle, y_mid + dy, schedule=sched).dirty_price
            p_dn = price_from_yield(ts, settle, y_mid - dy, schedule=sched).dirty_price
            fd_dv01 = float((p_dn - p_up) / Decimal("2"))
            self.assertAlmostEqual(float(r_mid.dv01), fd_dv01, delta=1e-4 * float(ts.face_value))

    def test_day_count_monotonicity_across_all_conventions(self) -> None:
        d1 = date(2024, 2, 28)
        d2 = date(2024, 3, 1)
        d3 = date(2025, 3, 1)
        for dc in DayCountConvention:
            f12 = year_fraction(d1, d2, dc, ref_start=d1, ref_end=date(2024, 8, 28), frequency=2)
            f13 = year_fraction(d1, d3, dc, ref_start=d1, ref_end=date(2024, 8, 28), frequency=2)
            self.assertGreaterEqual(f12, Decimal("0"))
            self.assertGreater(f13, f12)

    def test_cross_worker_sha256_determinism(self) -> None:
        rng = random.Random(42)
        bonds = [self._random_term_sheet(rng, i) for i in range(128)]
        val_date = date(2026, 12, 6)
        settle = date(2026, 12, 8)
        curve = YieldCurve.flat(val_date, 0.071)

        res_1 = BondPricingEngine(workers=1).price_portfolio(bonds, settle, curve)
        res_4 = BondPricingEngine(workers=4).price_portfolio(bonds, settle, curve)
        self.assertEqual(res_1.digest_sha256, res_4.digest_sha256)
        self.assertEqual(len(res_1.results), 128)


if __name__ == "__main__":
    unittest.main()
