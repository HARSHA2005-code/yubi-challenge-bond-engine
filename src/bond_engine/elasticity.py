"""Price elasticity of demand modeling and primary bond issuance clearing solver."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from typing import List, Optional, Protocol, Sequence, Tuple

from bond_engine.curves import YieldCurve
from bond_engine.pricing import price_from_yield, solve_ytm, solve_z_spread
from bond_engine.schedule import build_schedule
from bond_engine.types import ClearingResult, DemandBid, DemandPoint, TermSheet

ZERO = Decimal("0")
QTY_QUANTUM = Decimal("0.0001")
PRICE_QUANTUM = Decimal("0.0001")


class DemandModel(Protocol):
    def quantity(self, price: float) -> float: ...
    def dquantity_dprice(self, price: float) -> float: ...
    def elasticity(self, price: float) -> float: ...


class IsoelasticDemandCurve:
    """Constant-elasticity demand curve: Q(P) = Q0 * (P / P0)^epsilon (epsilon < 0)."""

    def __init__(self, ref_price: float, ref_quantity: float, elasticity_coef: float) -> None:
        if ref_price <= 0 or ref_quantity <= 0:
            raise ValueError("Reference price and quantity must be positive")
        if elasticity_coef > 0:
            raise ValueError("Demand elasticity must be non-positive for normal goods")
        self.p0 = float(ref_price)
        self.q0 = float(ref_quantity)
        self.eps = float(elasticity_coef)

    def quantity(self, price: float) -> float:
        if price <= 0:
            raise ValueError("Price must be strictly positive")
        return self.q0 * ((price / self.p0) ** self.eps)

    def dquantity_dprice(self, price: float) -> float:
        return self.eps * self.quantity(price) / price

    def elasticity(self, price: float) -> float:
        return self.eps


class LogisticDemandCurve:
    """
    Smooth institutional bookbuilding demand curve:
        Q(P) = Q_max / (1 + exp(kappa * (P - P_mid)))
    where kappa > 0 controls price sensitivity around fair value P_mid.
    """

    def __init__(self, max_quantity: float, midpoint_price: float, steepness: float) -> None:
        if max_quantity <= 0 or midpoint_price <= 0 or steepness < 0:
            raise ValueError("Invalid logistic demand parameters")
        self.q_max = float(max_quantity)
        self.p_mid = float(midpoint_price)
        self.kappa = float(steepness)

    def quantity(self, price: float) -> float:
        x = self.kappa * (price - self.p_mid)
        if x > 60.0:
            return 0.0
        if x < -60.0:
            return self.q_max
        return self.q_max / (1.0 + math.exp(x))

    def dquantity_dprice(self, price: float) -> float:
        q = self.quantity(price)
        return -self.kappa * q * (1.0 - q / self.q_max)

    def elasticity(self, price: float) -> float:
        q = self.quantity(price)
        if q <= 1e-15:
            return -self.kappa * price
        return -self.kappa * price * (1.0 - q / self.q_max)


class OrderBookDemand:
    """
    Aggregated investor limit-order demand book with exact clearing allocation
    and smoothed arc/kernel elasticity estimation.
    """

    def __init__(self, bids: Sequence[DemandBid], bandwidth: float = 0.25) -> None:
        if not bids:
            raise ValueError("OrderBookDemand requires at least one bid")
        for b in bids:
            if b.limit_price <= ZERO or b.quantity < ZERO:
                raise ValueError(f"Invalid bid from {b.investor_id}")
        self.bids: Tuple[DemandBid, ...] = tuple(
            sorted(bids, key=lambda b: b.limit_price, reverse=True)
        )
        self.bandwidth = float(bandwidth)

    def quantity(self, price: float) -> float:
        return sum(float(b.quantity) for b in self.bids if float(b.limit_price) >= price)

    def _smooth_quantity(self, price: float) -> float:
        bw = max(self.bandwidth, 1e-6)
        total = 0.0
        for b in self.bids:
            z = (price - float(b.limit_price)) / bw
            if z > 40.0:
                w = 0.0
            elif z < -40.0:
                w = 1.0
            else:
                w = 1.0 / (1.0 + math.exp(z))
            total += float(b.quantity) * w
        return total

    def dquantity_dprice(self, price: float) -> float:
        bw = max(self.bandwidth, 1e-6)
        slope = 0.0
        for b in self.bids:
            z = (price - float(b.limit_price)) / bw
            if -40.0 <= z <= 40.0:
                sig = 1.0 / (1.0 + math.exp(z))
                slope -= (float(b.quantity) / bw) * sig * (1.0 - sig)
        return slope

    def elasticity(self, price: float) -> float:
        q_smooth = self._smooth_quantity(price)
        if q_smooth <= 1e-12:
            return 0.0
        return (price / q_smooth) * self.dquantity_dprice(price)

    def allocate(self, clearing_price: float, issue_size: Decimal) -> Tuple[Tuple[str, Decimal], ...]:
        """
        Strict price-priority / pro-rata marginal auction allocation.
        Guarantees sum(allocations) <= issue_size and zero negative allocations.
        """
        strictly_above = [b for b in self.bids if b.limit_price > Decimal(f"{clearing_price:.8f}")]
        at_clearing = [b for b in self.bids if b.limit_price == Decimal(f"{clearing_price:.8f}")]

        # If clearing_price was solved continuously or between ticks, match >= clearing_price
        if not at_clearing:
            eligible = [b for b in self.bids if float(b.limit_price) >= clearing_price - 1e-9]
            total_elig = sum(b.quantity for b in eligible)
            if total_elig <= issue_size:
                return tuple((b.investor_id, b.quantity.quantize(QTY_QUANTUM)) for b in eligible)
            # Highest limit prices filled first, marginal bucket pro-rata
            return _priority_allocate(eligible, issue_size)

        with localcontext() as ctx:
            ctx.prec = 28
            rem = issue_size
            allocs: List[Tuple[str, Decimal]] = []
            above_qty = sum(b.quantity for b in strictly_above)
            if above_qty <= rem:
                for b in strictly_above:
                    allocs.append((b.investor_id, b.quantity.quantize(QTY_QUANTUM)))
                    rem -= b.quantity
                marginal_qty = sum(b.quantity for b in at_clearing)
                if marginal_qty > ZERO and rem > ZERO:
                    ratio = min(Decimal("1"), rem / marginal_qty)
                    for i, b in enumerate(at_clearing):
                        alloc = (b.quantity * ratio).quantize(
                            QTY_QUANTUM, rounding=ROUND_HALF_EVEN
                        )
                        alloc = min(alloc, rem)
                        allocs.append((b.investor_id, alloc))
                        rem -= alloc
            else:
                return _priority_allocate(strictly_above, issue_size)
            return tuple(allocs)


def _priority_allocate(
    bids: Sequence[DemandBid], issue_size: Decimal
) -> Tuple[Tuple[str, Decimal], ...]:
    # Group by identical limit_price descending
    by_price: List[Tuple[Decimal, List[DemandBid]]] = []
    for b in sorted(bids, key=lambda x: x.limit_price, reverse=True):
        if not by_price or by_price[-1][0] != b.limit_price:
            by_price.append((b.limit_price, [b]))
        else:
            by_price[-1][1].append(b)

    rem = issue_size
    allocs: List[Tuple[str, Decimal]] = []
    for _, group in by_price:
        if rem <= ZERO:
            break
        group_qty = sum(b.quantity for b in group)
        if group_qty <= rem:
            for b in group:
                allocs.append((b.investor_id, b.quantity.quantize(QTY_QUANTUM)))
            rem -= group_qty
        else:
            ratio = rem / group_qty
            for b in group:
                alloc = (b.quantity * ratio).quantize(QTY_QUANTUM, rounding=ROUND_HALF_EVEN)
                alloc = min(alloc, rem)
                allocs.append((b.investor_id, alloc))
                rem -= alloc
    return tuple(allocs)


def clear_primary_issuance(
    ts: TermSheet,
    settlement_date: date,
    issue_size: Decimal,
    demand_model: DemandModel,
    *,
    curve: Optional[YieldCurve] = None,
    min_price: Optional[Decimal] = None,
    max_price: Optional[Decimal] = None,
    ladder_ticks: int = 9,
) -> ClearingResult:
    """
    Find the maximum clearing price P* satisfying Q(P*) >= issue_size (bounded by [min_price, max_price]),
    compute clearing YTM, Z-spread, point price elasticity, yield elasticity, and investor allocations.
    """
    if issue_size <= ZERO:
        raise ValueError("issue_size must be positive")
    sched = build_schedule(ts)

    p_lo = float(min_price) if min_price is not None else float(ts.face_value) * 0.5
    p_hi = float(max_price) if max_price is not None else float(ts.face_value) * 1.5
    target_q = float(issue_size)

    if isinstance(demand_model, OrderBookDemand):
        # Exact discrete clearing price from sorted unique limit prices
        unique_prices = sorted({float(b.limit_price) for b in demand_model.bids}, reverse=True)
        chosen_p = p_lo
        for lp in unique_prices:
            if lp < p_lo or lp > p_hi:
                continue
            if demand_model.quantity(lp) >= target_q - 1e-9:
                chosen_p = lp
                break
        else:
            # Undersubscribed: clear at lowest eligible bid or min_price
            eligible = [lp for lp in unique_prices if p_lo <= lp <= p_hi]
            chosen_p = min(eligible) if eligible else p_lo
    else:
        q_lo = demand_model.quantity(p_lo)
        q_hi = demand_model.quantity(p_hi)
        if q_lo < target_q:
            chosen_p = p_lo
        elif q_hi >= target_q:
            chosen_p = p_hi
        else:
            lo, hi = p_lo, p_hi
            for _ in range(80):
                mid = 0.5 * (lo + hi)
                if demand_model.quantity(mid) >= target_q:
                    lo = mid
                else:
                    hi = mid
                if hi - lo < 1e-10:
                    break
            chosen_p = lo

    p_dec = Decimal(f"{chosen_p:.6f}").quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)
    total_q = demand_model.quantity(chosen_p)
    eps_d = demand_model.elasticity(chosen_p)

    ytm_clear: Optional[Decimal] = None
    spread_clear: Optional[Decimal] = None
    yield_elast: Optional[Decimal] = None
    try:
        ytm_clear = solve_ytm(ts, settlement_date, p_dec, is_clean=True, schedule=sched)
        pr_res = price_from_yield(ts, settlement_date, ytm_clear, schedule=sched)
        # Yield elasticity: dQ/Q / (dy/y) = -epsilon_d * ModDur * y
        y_elast_val = -eps_d * float(pr_res.modified_duration) * float(ytm_clear)
        yield_elast = Decimal(f"{y_elast_val:.6f}")
        if curve is not None:
            spread_clear = solve_z_spread(
                ts, settlement_date, curve, p_dec, is_clean=True, schedule=sched
            )
    except ValueError:
        pass

    filled = min(total_q, target_q)
    proceeds = (Decimal(f"{filled:.6f}") * p_dec / Decimal("100")).quantize(
        PRICE_QUANTUM, rounding=ROUND_HALF_EVEN
    )

    allocs: Tuple[Tuple[str, Decimal], ...] = ()
    if isinstance(demand_model, OrderBookDemand):
        allocs = demand_model.allocate(chosen_p, issue_size)

    # Generate sensitivity ladder around clearing price (+/- 2.0 price points)
    ladder: List[DemandPoint] = []
    half = ladder_ticks // 2
    step = float(ts.face_value) * 0.005  # 0.5% of face per tick
    for offset in range(-half, half + 1):
        p_tick = max(p_lo * 0.5, chosen_p + offset * step)
        p_tick_dec = Decimal(f"{p_tick:.6f}").quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)
        q_tick = demand_model.quantity(p_tick)
        e_tick = demand_model.elasticity(p_tick)
        fill_tick = min(1.0, q_tick / target_q)
        y_tick: Optional[Decimal] = None
        s_tick: Optional[Decimal] = None
        try:
            y_tick = solve_ytm(ts, settlement_date, p_tick_dec, is_clean=True, schedule=sched)
            if curve is not None:
                s_tick = solve_z_spread(
                    ts, settlement_date, curve, p_tick_dec, is_clean=True, schedule=sched
                )
        except ValueError:
            pass
        ladder.append(
            DemandPoint(
                price=p_tick_dec,
                ytm=y_tick,
                spread_bps=s_tick,
                demand_quantity=Decimal(f"{q_tick:.4f}"),
                point_elasticity=Decimal(f"{e_tick:.6f}"),
                fill_ratio=Decimal(f"{fill_tick:.6f}"),
            )
        )

    return ClearingResult(
        bond_id=ts.bond_id,
        issue_size=issue_size,
        clearing_price=p_dec,
        clearing_ytm=ytm_clear,
        clearing_spread_bps=spread_clear,
        total_demand_at_clearing=Decimal(f"{total_q:.4f}"),
        oversubscription_ratio=Decimal(f"{(total_q / target_q):.6f}"),
        elasticity_at_clearing=Decimal(f"{eps_d:.6f}"),
        yield_elasticity_at_clearing=yield_elast,
        proceeds=proceeds,
        allocations=allocs,
        sensitivity_ladder=tuple(ladder),
    )
