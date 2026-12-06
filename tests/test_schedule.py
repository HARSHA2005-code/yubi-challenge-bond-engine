import unittest
from datetime import date
from decimal import Decimal

from bond_engine.calendar import HolidayCalendar
from bond_engine.schedule import build_schedule
from bond_engine.types import (
    AmortizationSlice,
    AmortizationType,
    BusinessDayConvention,
    CouponType,
    DayCountConvention,
    FloatingRateSpec,
    StepCoupon,
    StubConvention,
    TermSheet,
)


class TestSchedulesAndCalendars(unittest.TestCase):
    def test_eom_preserved_across_february(self) -> None:
        ts = TermSheet(
            bond_id="EOM-TEST",
            issue_date=date(2024, 1, 31),
            maturity_date=date(2024, 5, 31),
            frequency=12,
            end_of_month=True,
            day_count=DayCountConvention.THIRTY_360_US,
        )
        sched = build_schedule(ts)
        end_dates = [cf.accrual_end for cf in sched]
        self.assertEqual(
            end_dates,
            [date(2024, 2, 29), date(2024, 3, 31), date(2024, 4, 30), date(2024, 5, 31)],
        )

    def test_short_first_and_long_first_stubs(self) -> None:
        base_kwargs = dict(
            bond_id="STUB",
            issue_date=date(2026, 3, 1),
            maturity_date=date(2027, 6, 15),
            frequency=2,
            day_count=DayCountConvention.ACT_ACT_ICMA,
        )
        short_sched = build_schedule(TermSheet(**base_kwargs, stub=StubConvention.SHORT_FIRST))
        long_sched = build_schedule(TermSheet(**base_kwargs, stub=StubConvention.LONG_FIRST))
        # Short first: Mar 1->Jun 15, Jun 15->Dec 15, Dec 15->Jun 15 (3 periods)
        self.assertEqual(len(short_sched), 3)
        self.assertTrue(short_sched[0].is_stub)
        # Long first: Mar 1->Dec 15, Dec 15->Jun 15 (2 periods)
        self.assertEqual(len(long_sched), 2)
        self.assertTrue(long_sched[0].is_stub)

    def test_linear_and_custom_amortization_conserve_principal(self) -> None:
        ts_lin = TermSheet(
            bond_id="AMORT-LIN",
            issue_date=date(2025, 1, 15),
            maturity_date=date(2028, 1, 15),
            face_value=Decimal("1000"),
            frequency=2,
            amortization_type=AmortizationType.LINEAR,
        )
        sched_lin = build_schedule(ts_lin)
        self.assertEqual(sum(cf.principal_amount for cf in sched_lin), Decimal("1000"))

        ts_cust = TermSheet(
            bond_id="AMORT-CUST",
            issue_date=date(2025, 1, 15),
            maturity_date=date(2027, 1, 15),
            face_value=Decimal("500"),
            frequency=1,
            amortization_type=AmortizationType.CUSTOM,
            amortization_schedule=(
                AmortizationSlice(date(2026, 1, 15), Decimal("33.3333")),
                AmortizationSlice(date(2027, 1, 15), Decimal("66.6667")),
            ),
        )
        sched_cust = build_schedule(ts_cust)
        self.assertEqual(sum(cf.principal_amount for cf in sched_cust), Decimal("500"))

    def test_step_up_and_floating_caps_floors(self) -> None:
        ts_step = TermSheet(
            bond_id="STEP",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2028, 1, 1),
            coupon_rate=Decimal("0.05"),
            frequency=1,
            coupon_type=CouponType.STEP_UP,
            step_coupons=(StepCoupon(date(2027, 1, 1), Decimal("0.07")),),
        )
        sched_step = build_schedule(ts_step)
        self.assertEqual(sched_step[0].coupon_rate, Decimal("0.05"))
        self.assertEqual(sched_step[1].coupon_rate, Decimal("0.07"))

        ts_frn = TermSheet(
            bond_id="FRN",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2027, 1, 1),
            frequency=2,
            coupon_type=CouponType.FLOATING,
            floating_spec=FloatingRateSpec(
                index_name="TEST",
                spread_bps=Decimal("200"),
                cap_rate=Decimal("0.09"),
                floor_rate=Decimal("0.04"),
            ),
        )
        sched_capped = build_schedule(ts_frn, forward_rate_fn=lambda d1, d2: Decimal("0.08"))
        self.assertEqual(sched_capped[0].coupon_rate, Decimal("0.09"))
        sched_floored = build_schedule(ts_frn, forward_rate_fn=lambda d1, d2: Decimal("0.01"))
        self.assertEqual(sched_floored[0].coupon_rate, Decimal("0.04"))

    def test_calendar_modified_following(self) -> None:
        # 2026-10-31 is Saturday -> Following is Nov 2 (next month), so Modified Following -> Oct 30 (Friday)
        cal = HolidayCalendar("IN_MUMBAI")
        adj = cal.adjust(date(2026, 10, 31), BusinessDayConvention.MODIFIED_FOLLOWING)
        self.assertEqual(adj, date(2026, 10, 30))


if __name__ == "__main__":
    unittest.main()
