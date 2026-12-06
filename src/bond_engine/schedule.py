"""Deterministic coupon and principal amortization schedule builder."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from typing import Callable, List, Optional, Tuple

from bond_engine.calendar import HolidayCalendar, add_months, get_calendar
from bond_engine.daycount import year_fraction
from bond_engine.types import (
    AmortizationType,
    CashFlow,
    CouponType,
    StubConvention,
    TermSheet,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")
CASH_QUANTUM = Decimal("0.00000001")


def validate_term_sheet(ts: TermSheet) -> None:
    dated = ts.effective_dated_date()
    if ts.maturity_date <= dated:
        raise ValueError(f"{ts.bond_id}: maturity_date must be after dated_date")
    if ts.face_value <= ZERO:
        raise ValueError(f"{ts.bond_id}: face_value must be positive")
    if ts.coupon_type == CouponType.ZERO:
        if ts.frequency not in (0, 1, 2, 4, 12):
            raise ValueError(f"{ts.bond_id}: invalid frequency {ts.frequency}")
    elif ts.frequency not in (1, 2, 4, 12):
        raise ValueError(
            f"{ts.bond_id}: coupon-bearing bond frequency must be 1, 2, 4, or 12"
        )
    if ts.first_coupon_date is not None:
        if not (dated < ts.first_coupon_date <= ts.maturity_date):
            raise ValueError(f"{ts.bond_id}: first_coupon_date out of bounds")
    if ts.penultimate_coupon_date is not None:
        if not (dated <= ts.penultimate_coupon_date < ts.maturity_date):
            raise ValueError(f"{ts.bond_id}: penultimate_coupon_date out of bounds")
    if ts.amortization_type == AmortizationType.CUSTOM:
        if not ts.amortization_schedule:
            raise ValueError(f"{ts.bond_id}: CUSTOM amortization requires schedule")
        total_pct = sum(s.principal_pct for s in ts.amortization_schedule)
        if abs(total_pct - HUNDRED) > Decimal("0.000001"):
            raise ValueError(
                f"{ts.bond_id}: custom amortization percentages sum to {total_pct}, expected 100"
            )
    if ts.coupon_type == CouponType.FLOATING and ts.floating_spec is None:
        raise ValueError(f"{ts.bond_id}: FLOATING coupon requires floating_spec")


def _generate_unadjusted_dates(ts: TermSheet) -> Tuple[List[Tuple[date, date, date, date, bool]], bool]:
    """
    Build list of (accrual_start, accrual_end, ref_start, ref_end, is_stub) periods.
    """
    dated = ts.effective_dated_date()
    maturity = ts.maturity_date

    if ts.coupon_type == CouponType.ZERO:
        return [(dated, maturity, dated, maturity, False)], False

    step_months = 12 // ts.frequency
    periods: List[Tuple[date, date, date, date, bool]] = []

    # Handle explicit front/back stub boundaries or backward/forward stepping
    if ts.stub in (StubConvention.SHORT_LAST, StubConvention.LONG_LAST) or (
        ts.penultimate_coupon_date is not None and ts.first_coupon_date is None
    ):
        # Forward generation from dated (or first_coupon_date)
        anchor = ts.first_coupon_date if ts.first_coupon_date is not None else dated
        dates: List[date] = [dated]
        if ts.first_coupon_date is not None:
            dates.append(ts.first_coupon_date)
        k = 1
        end_limit = (
            ts.penultimate_coupon_date
            if ts.penultimate_coupon_date is not None
            else maturity
        )
        while True:
            nxt = add_months(anchor, k * step_months, preserve_eom=ts.end_of_month)
            if nxt >= end_limit:
                break
            dates.append(nxt)
            k += 1
        if ts.penultimate_coupon_date is not None and dates[-1] < ts.penultimate_coupon_date:
            dates.append(ts.penultimate_coupon_date)
        if dates[-1] < maturity:
            dates.append(maturity)

        # Merge last two if LONG_LAST and last period is shorter than regular
        if ts.stub == StubConvention.LONG_LAST and len(dates) >= 3:
            last_reg_end = add_months(
                dates[-2], step_months, preserve_eom=ts.end_of_month
            )
            if dates[-1] < last_reg_end:
                dates.pop(-2)

        for i in range(len(dates) - 1):
            s, e = dates[i], dates[i + 1]
            expected_end = add_months(s, step_months, preserve_eom=ts.end_of_month)
            is_stub = e != expected_end
            if is_stub:
                if i == 0:
                    r_end = e
                    r_start = add_months(e, -step_months, preserve_eom=ts.end_of_month)
                else:
                    r_start = s
                    r_end = expected_end
            else:
                r_start, r_end = s, e
            periods.append((s, e, r_start, r_end, is_stub))
        return periods, any(p[4] for p in periods)

    # Default: Backward generation from maturity (or penultimate_coupon_date)
    anchor = (
        ts.penultimate_coupon_date
        if ts.penultimate_coupon_date is not None
        else maturity
    )
    rev_dates: List[date] = [maturity]
    if ts.penultimate_coupon_date is not None:
        rev_dates.append(ts.penultimate_coupon_date)

    lower_bound = ts.first_coupon_date if ts.first_coupon_date is not None else dated
    k = 1
    while True:
        prev = add_months(anchor, -k * step_months, preserve_eom=ts.end_of_month)
        if prev <= lower_bound:
            break
        rev_dates.append(prev)
        k += 1

    if ts.first_coupon_date is not None and rev_dates[-1] > ts.first_coupon_date:
        rev_dates.append(ts.first_coupon_date)
    if rev_dates[-1] > dated:
        rev_dates.append(dated)

    dates = list(reversed(rev_dates))

    # Merge first two periods if LONG_FIRST and first period is shorter than a regular period
    if ts.stub == StubConvention.LONG_FIRST and len(dates) >= 3:
        expected_first_start = add_months(
            dates[1], -step_months, preserve_eom=ts.end_of_month
        )
        if dates[0] > expected_first_start:
            dates.pop(1)

    for i in range(len(dates) - 1):
        s, e = dates[i], dates[i + 1]
        expected_start = add_months(e, -step_months, preserve_eom=ts.end_of_month)
        is_stub = s != expected_start
        if is_stub:
            if i == 0:
                r_end = e
                r_start = expected_start
            else:
                r_start = s
                r_end = add_months(s, step_months, preserve_eom=ts.end_of_month)
        else:
            r_start, r_end = s, e
        periods.append((s, e, r_start, r_end, is_stub))

    return periods, any(p[4] for p in periods)


def _resolve_coupon_rate(
    ts: TermSheet,
    accrual_start: date,
    accrual_end: date,
    forward_rate_fn: Optional[Callable[[date, date], Decimal]],
) -> Decimal:
    if ts.coupon_type == CouponType.ZERO:
        return ZERO
    if ts.coupon_type == CouponType.FIXED:
        return ts.coupon_rate
    if ts.coupon_type == CouponType.STEP_UP:
        rate = ts.coupon_rate
        for step in sorted(ts.step_coupons, key=lambda x: x.effective_date):
            if step.effective_date <= accrual_start:
                rate = step.annual_rate
        return rate
    if ts.coupon_type == CouponType.FLOATING:
        spec = ts.floating_spec
        assert spec is not None
        if spec.fixing_override is not None:
            ref_rate = spec.fixing_override
        elif forward_rate_fn is not None:
            ref_rate = forward_rate_fn(accrual_start, accrual_end)
        else:
            ref_rate = ts.coupon_rate
        raw_rate = ref_rate + (spec.spread_bps / TEN_THOUSAND)
        if spec.floor_rate is not None:
            raw_rate = max(raw_rate, spec.floor_rate)
        if spec.cap_rate is not None:
            raw_rate = min(raw_rate, spec.cap_rate)
        return raw_rate
    raise ValueError(f"Unsupported coupon_type: {ts.coupon_type}")


def build_schedule(
    ts: TermSheet,
    *,
    calendar: Optional[HolidayCalendar] = None,
    forward_rate_fn: Optional[Callable[[date, date], Decimal]] = None,
) -> Tuple[CashFlow, ...]:
    """Generate a deterministic, principal-conserving cash-flow schedule."""
    validate_term_sheet(ts)
    cal = calendar if calendar is not None else get_calendar(ts.calendar)
    raw_periods, _ = _generate_unadjusted_dates(ts)
    n_periods = len(raw_periods)

    # Precompute principal repayments per period index (0..n-1)
    with localcontext() as ctx:
        ctx.prec = 28
        principals: List[Decimal] = [ZERO] * n_periods
        if ts.amortization_type == AmortizationType.BULLET:
            principals[-1] = ts.face_value
        elif ts.amortization_type == AmortizationType.LINEAR:
            slice_amt = (ts.face_value / Decimal(n_periods)).quantize(
                CASH_QUANTUM, rounding=ROUND_HALF_EVEN
            )
            for i in range(n_periods - 1):
                principals[i] = slice_amt
            principals[-1] = ts.face_value - sum(principals[:-1])
        elif ts.amortization_type == AmortizationType.CUSTOM:
            # Map each custom amortization slice to the closest period payment date
            raw_pay_dates = [
                cal.adjust(p[1], ts.payment_bdc) for p in raw_periods
            ]
            for sl in ts.amortization_schedule:
                best_idx = min(
                    range(n_periods),
                    key=lambda idx: abs((raw_pay_dates[idx] - sl.payment_date).days),
                )
                amt = (ts.face_value * sl.principal_pct / HUNDRED).quantize(
                    CASH_QUANTUM, rounding=ROUND_HALF_EVEN
                )
                principals[best_idx] += amt
            # Exact conservation adjustment on final non-zero or last period
            diff = ts.face_value - sum(principals)
            if diff != ZERO:
                principals[-1] += diff

        cash_flows: List[CashFlow] = []
        notional_rem = ts.face_value

        for idx, (u_start, u_end, r_start, r_end, is_stub) in enumerate(raw_periods):
            a_start = cal.adjust(u_start, ts.accrual_bdc)
            a_end = cal.adjust(u_end, ts.accrual_bdc)
            pay_date = cal.adjust(u_end, ts.payment_bdc)

            dcf = year_fraction(
                a_start,
                a_end,
                ts.day_count,
                ref_start=cal.adjust(r_start, ts.accrual_bdc),
                ref_end=cal.adjust(r_end, ts.accrual_bdc),
                frequency=ts.frequency if ts.frequency > 0 else 1,
                is_termination=(idx == n_periods - 1),
            )
            c_rate = _resolve_coupon_rate(ts, a_start, a_end, forward_rate_fn)
            coupon_amt = (notional_rem * c_rate * dcf).quantize(
                CASH_QUANTUM, rounding=ROUND_HALF_EVEN
            )
            prin_amt = principals[idx]
            total_amt = coupon_amt + prin_amt

            cash_flows.append(
                CashFlow(
                    period_index=idx + 1,
                    accrual_start=a_start,
                    accrual_end=a_end,
                    payment_date=pay_date,
                    ref_start=r_start,
                    ref_end=r_end,
                    day_count_fraction=dcf,
                    coupon_rate=c_rate,
                    notional_before=notional_rem,
                    coupon_amount=coupon_amt,
                    principal_amount=prin_amt,
                    total_amount=total_amt,
                    is_stub=is_stub,
                )
            )
            notional_rem -= prin_amt

    return tuple(cash_flows)
