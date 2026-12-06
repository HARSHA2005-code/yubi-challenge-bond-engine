import unittest
from datetime import date
from decimal import Decimal

from bond_engine.daycount import year_fraction
from bond_engine.types import DayCountConvention


class TestDayCountConventions(unittest.TestCase):
    def test_zero_length_interval_is_zero(self) -> None:
        d = date(2026, 5, 15)
        for dc in DayCountConvention:
            self.assertEqual(
                year_fraction(d, d, dc, ref_start=d, ref_end=date(2026, 11, 15)),
                Decimal("0"),
            )

    def test_negative_interval_raises(self) -> None:
        with self.assertRaises(ValueError):
            year_fraction(date(2026, 6, 1), date(2026, 5, 1), DayCountConvention.ACT_365F)

    def test_act_360_and_365f(self) -> None:
        d1, d2 = date(2026, 1, 1), date(2026, 7, 1)  # 181 days
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.ACT_360),
            Decimal(181) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.ACT_365F),
            Decimal(181) / Decimal(365),
        )

    def test_act_act_isda_leap_year_boundary(self) -> None:
        # 2024 is leap (366), 2025 is non-leap (365)
        d1, d2 = date(2024, 10, 1), date(2025, 4, 1)
        expected = Decimal(92) / Decimal(366) + Decimal(90) / Decimal(365)
        got = year_fraction(d1, d2, DayCountConvention.ACT_ACT_ISDA)
        self.assertAlmostEqual(float(got), float(expected), places=14)

    def test_act_act_icma_regular_and_long_stub(self) -> None:
        # Regular semi-annual period
        s, e = date(2026, 6, 15), date(2026, 12, 15)
        got = year_fraction(
            s, e, DayCountConvention.ACT_ACT_ICMA, ref_start=s, ref_end=e, frequency=2
        )
        self.assertEqual(got, Decimal("0.5"))

        # Long first stub: 2026-04-15 to 2026-12-15 (8 months) with quasi-period 2026-06-15..2026-12-15
        stub_s = date(2026, 4, 15)
        got_long = year_fraction(
            stub_s, e, DayCountConvention.ACT_ACT_ICMA, ref_start=s, ref_end=e, frequency=2
        )
        # 61 days in quasi-period (Dec 15 2025..Jun 15 2026 = 182 days) + 0.5
        expected = Decimal(61) / (Decimal(2) * Decimal(182)) + Decimal("0.5")
        self.assertAlmostEqual(float(got_long), float(expected), places=14)

    def test_thirty_360_variants(self) -> None:
        # Jan 31 to Feb 28 (non-leap) -> 30/360 US gives 28 days, 30E/360 gives 28, 30E/360 ISDA gives 30 (non-termination)
        d1, d2 = date(2026, 1, 31), date(2026, 2, 28)
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.THIRTY_360_US),
            Decimal(28) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.THIRTY_E_360),
            Decimal(28) / Decimal(360),
        )
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.THIRTY_E_360_ISDA, is_termination=False),
            Decimal(30) / Decimal(360),
        )


if __name__ == "__main__":
    unittest.main()
