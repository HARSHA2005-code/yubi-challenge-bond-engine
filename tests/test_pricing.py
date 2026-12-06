import unittest
from datetime import date
from decimal import Decimal

from bond_engine.curves import YieldCurve
from bond_engine.pricing import (
    accrued_interest,
    price_from_curve,
    price_from_yield,
    solve_ytm,
    solve_z_spread,
)
from bond_engine.schedule import build_schedule
from bond_engine.types import (
    CallPutOption,
    CouponType,
    DayCountConvention,
    TermSheet,
)


class TestPricingAndRisk(unittest.TestCase):
    def test_par_bond_identity_on_coupon_date(self) -> None:
        ts = TermSheet(
            bond_id="PAR",
            issue_date=date(2025, 6, 15),
            maturity_date=date(2030, 6, 15),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            day_count=DayCountConvention.ACT_ACT_ICMA,
        )
        res = price_from_yield(ts, date(2026, 12, 15), Decimal("0.08"))
        self.assertEqual(res.accrued_interest, Decimal("0.00000000"))
        self.assertEqual(res.clean_price, Decimal("100.00000000"))
        self.assertEqual(res.dirty_price, Decimal("100.00000000"))

    def test_ex_dividend_negative_accrued(self) -> None:
        ts = TermSheet(
            bond_id="EXDIV",
            issue_date=date(2026, 6, 15),
            maturity_date=date(2030, 6, 15),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            ex_dividend_days=7,
            day_count=DayCountConvention.ACT_ACT_ICMA,
        )
        sched = build_schedule(ts)
        # Settle 3 days before 2026-12-15 coupon payment -> inside ex-div window -> negative accrued
        ai = accrued_interest(ts, sched, date(2026, 12, 12))
        self.assertLess(ai, Decimal("0"))

    def test_ytm_solver_negative_and_distressed_yields(self) -> None:
        ts = TermSheet(
            bond_id="YTM-EXTREME",
            issue_date=date(2026, 1, 15),
            maturity_date=date(2031, 1, 15),
            coupon_rate=Decimal("0.05"),
            frequency=2,
            day_count=DayCountConvention.THIRTY_360_US,
        )
        settle = date(2026, 12, 8)
        for target_y in (Decimal("-0.03"), Decimal("0.05"), Decimal("0.65")):
            pr = price_from_yield(ts, settle, target_y)
            solved = solve_ytm(ts, settle, pr.clean_price, is_clean=True)
            self.assertAlmostEqual(float(solved), float(target_y), places=8)

    def test_z_spread_round_trip(self) -> None:
        val_date = date(2026, 12, 6)
        curve = YieldCurve.flat(val_date, 0.068)
        ts = TermSheet(
            bond_id="ZSPREAD",
            issue_date=date(2026, 3, 1),
            maturity_date=date(2031, 3, 1),
            coupon_rate=Decimal("0.0825"),
            frequency=2,
            day_count=DayCountConvention.ACT_365F,
        )
        settle = date(2026, 12, 8)
        res = price_from_curve(
            ts, settle, curve, z_spread_bps=Decimal("145"), compute_krd=True
        )
        solved_z = solve_z_spread(ts, settle, curve, res.clean_price, is_clean=True)
        self.assertAlmostEqual(float(solved_z), 145.0, places=4)
        # Sum of KRDs approximates effective duration
        krd_sum = sum(float(v) for _, v in res.key_rate_durations)
        self.assertAlmostEqual(krd_sum, float(res.effective_duration), places=2)

    def test_callable_oas_bounded_by_bullet_price(self) -> None:
        val_date = date(2026, 12, 6)
        curve = YieldCurve.flat(val_date, 0.065)
        bullet = TermSheet(
            bond_id="BULLET",
            issue_date=date(2025, 12, 15),
            maturity_date=date(2032, 12, 15),
            coupon_rate=Decimal("0.09"),
            frequency=2,
        )
        callable_bond = TermSheet(
            bond_id="CALLABLE",
            issue_date=date(2025, 12, 15),
            maturity_date=date(2032, 12, 15),
            coupon_rate=Decimal("0.09"),
            frequency=2,
            options=(CallPutOption(date(2028, 12, 15), Decimal("100.0"), "CALL"),),
        )
        settle = date(2026, 12, 8)
        res_b = price_from_curve(bullet, settle, curve, compute_oas=True)
        res_c = price_from_curve(callable_bond, settle, curve, compute_oas=True)
        self.assertIsNotNone(res_c.oas_price)
        self.assertLessEqual(float(res_c.oas_price), float(res_b.dirty_price) + 0.05)
        self.assertLessEqual(float(res_c.ytw), float(res_c.ytm) + 1e-9)

    def test_zero_coupon_bond(self) -> None:
        ts = TermSheet(
            bond_id="ZERO",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2031, 1, 1),
            coupon_rate=Decimal("0"),
            frequency=0,
            coupon_type=CouponType.ZERO,
            day_count=DayCountConvention.ACT_365F,
        )
        res = price_from_yield(ts, date(2026, 1, 1), Decimal("0.08"))
        self.assertEqual(res.accrued_interest, Decimal("0.00000000"))
        self.assertLess(res.clean_price, Decimal("100"))


if __name__ == "__main__":
    unittest.main()
