import unittest
from datetime import date
from decimal import Decimal

from bond_engine.curves import YieldCurve
from bond_engine.types import DayCountConvention, MarketQuote


class TestYieldCurve(unittest.TestCase):
    def test_bootstrap_exact_repricing(self) -> None:
        val_date = date(2026, 12, 6)
        quotes = [
            MarketQuote("DEPOSIT", Decimal("0.25"), Decimal("0.0620"), 1, DayCountConvention.ACT_365F),
            MarketQuote("DEPOSIT", Decimal("0.50"), Decimal("0.0640"), 1, DayCountConvention.ACT_365F),
            MarketQuote("PAR_BOND", Decimal("1.0"), Decimal("0.0660"), 2, DayCountConvention.ACT_ACT_ICMA),
            MarketQuote("PAR_BOND", Decimal("2.0"), Decimal("0.0685"), 2, DayCountConvention.ACT_ACT_ICMA),
            MarketQuote("PAR_BOND", Decimal("5.0"), Decimal("0.0715"), 2, DayCountConvention.ACT_ACT_ICMA),
            MarketQuote("PAR_BOND", Decimal("10.0"), Decimal("0.0740"), 2, DayCountConvention.ACT_ACT_ICMA),
        ]
        curve = YieldCurve.bootstrap(val_date, quotes)
        max_err = curve.verify_calibration(quotes)
        self.assertLess(max_err, 1e-11)

        # Discount factors must be strictly decreasing for positive rates
        dfs = [curve.discount_factor_at_time(t) for t in (0.0, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0)]
        for i in range(1, len(dfs)):
            self.assertLess(dfs[i], dfs[i - 1])

    def test_parallel_shift_moves_zero_rates(self) -> None:
        val_date = date(2026, 12, 6)
        c0 = YieldCurve.flat(val_date, 0.07)
        c_up = c0.parallel_shift(50.0)
        self.assertAlmostEqual(c_up.zero_rate(5.0), 0.075, places=10)


if __name__ == "__main__":
    unittest.main()
