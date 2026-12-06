import unittest
from datetime import date
from decimal import Decimal

from bond_engine.curves import YieldCurve
from bond_engine.elasticity import (
    IsoelasticDemandCurve,
    LogisticDemandCurve,
    OrderBookDemand,
    clear_primary_issuance,
)
from bond_engine.types import DemandBid, TermSheet


class TestPriceElasticityAndClearing(unittest.TestCase):
    def setUp(self) -> None:
        self.ts = TermSheet(
            bond_id="PRIMARY-2031",
            issue_date=date(2026, 12, 8),
            maturity_date=date(2031, 12, 8),
            coupon_rate=Decimal("0.08"),
            frequency=2,
        )
        self.settle = date(2026, 12, 8)
        self.curve = YieldCurve.flat(date(2026, 12, 6), 0.07)

    def test_isoelastic_analytical_vs_numerical_elasticity(self) -> None:
        model = IsoelasticDemandCurve(ref_price=100.0, ref_quantity=1000.0, elasticity_coef=-2.5)
        p = 101.5
        eps = 1e-4
        num_deriv = (model.quantity(p + eps) - model.quantity(p - eps)) / (2.0 * eps)
        num_elast = (p / model.quantity(p)) * num_deriv
        self.assertAlmostEqual(model.elasticity(p), -2.5, places=10)
        self.assertAlmostEqual(num_elast, -2.5, places=6)

    def test_logistic_clearing_and_yield_elasticity(self) -> None:
        model = LogisticDemandCurve(max_quantity=2000.0, midpoint_price=100.0, steepness=0.8)
        res = clear_primary_issuance(
            self.ts, self.settle, Decimal("1000"), model, curve=self.curve
        )
        # At Q = Q_max / 2 = 1000, clearing price should be exact midpoint 100.0
        self.assertAlmostEqual(float(res.clearing_price), 100.0, places=4)
        self.assertAlmostEqual(float(res.oversubscription_ratio), 1.0, places=4)
        self.assertLess(float(res.elasticity_at_clearing), 0.0)
        self.assertGreater(float(res.yield_elasticity_at_clearing), 0.0)

    def test_order_book_pro_rata_allocation_conservation(self) -> None:
        bids = [
            DemandBid("B1", Decimal("101.00"), Decimal("400")),
            DemandBid("B2", Decimal("100.50"), Decimal("400")),
            DemandBid("B3", Decimal("100.50"), Decimal("400")),
            DemandBid("B4", Decimal("99.50"), Decimal("500")),
        ]
        book = OrderBookDemand(bids)
        issue_size = Decimal("1000")
        res = clear_primary_issuance(
            self.ts, self.settle, issue_size, book, curve=self.curve
        )
        self.assertEqual(res.clearing_price, Decimal("100.5000"))
        total_alloc = sum(q for _, q in res.allocations)
        self.assertLessEqual(total_alloc, issue_size)
        self.assertEqual(total_alloc, issue_size)
        alloc_map = dict(res.allocations)
        self.assertEqual(alloc_map["B1"], Decimal("400.0000"))
        self.assertEqual(alloc_map["B2"], Decimal("300.0000"))
        self.assertEqual(alloc_map["B3"], Decimal("300.0000"))
        self.assertNotIn("B4", alloc_map)


if __name__ == "__main__":
    unittest.main()
