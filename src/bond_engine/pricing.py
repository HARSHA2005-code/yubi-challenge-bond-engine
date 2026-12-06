"""High-precision deterministic bond pricing, risk analytics, YTM/Z-spread solvers, and OAS."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from typing import Callable, List, Optional, Sequence, Tuple

from bond_engine.curves import YieldCurve
from bond_engine.daycount import year_fraction
from bond_engine.schedule import build_schedule
from bond_engine.types import (
    CashFlow,
    CompoundingConvention,
    CouponType,
    DiscountingConvention,
    PricingResult,
    TermSheet,
)

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
PRICE_QUANTUM = Decimal("0.00000001")
DEFAULT_KEY_TENORS: Tuple[float, ...] = (0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 20.0, 30.0)


def _compounding_frequency(ts: TermSheet) -> Optional[int]:
    if ts.compounding == CompoundingConvention.CONTINUOUS:
        return None
    if ts.compounding == CompoundingConvention.ANNUAL:
        return 1
    if ts.compounding == CompoundingConvention.SEMI_ANNUAL:
        return 2
    if ts.compounding == CompoundingConvention.QUARTERLY:
        return 4
    if ts.compounding == CompoundingConvention.MONTHLY:
        return 12
    # PERIODIC
    return ts.frequency if ts.frequency > 0 else 1


def accrued_interest(
    ts: TermSheet,
    schedule: Sequence[CashFlow],
    settlement_date: date,
) -> Decimal:
    """Compute exact Decimal accrued interest (including ex-dividend negative accrual)."""
    if ts.coupon_type == CouponType.ZERO or not schedule:
        return ZERO
    if settlement_date <= ts.effective_dated_date() or settlement_date >= ts.maturity_date:
        return ZERO

    with localcontext() as ctx:
        ctx.prec = 28
        for idx, cf in enumerate(schedule):
            if cf.accrual_start <= settlement_date < cf.accrual_end:
                if settlement_date == cf.accrual_start:
                    return ZERO
                is_term = idx == len(schedule) - 1
                # Ex-dividend rule: if settling within ex_dividend_days before payment,
                # seller retains the coupon and buyer receives negative accrued.
                if (
                    ts.ex_dividend_days > 0
                    and (cf.payment_date - settlement_date).days <= ts.ex_dividend_days
                ):
                    rem_frac = year_fraction(
                        settlement_date,
                        cf.accrual_end,
                        ts.day_count,
                        ref_start=cf.ref_start,
                        ref_end=cf.ref_end,
                        frequency=ts.frequency if ts.frequency > 0 else 1,
                        is_termination=is_term,
                    )
                    return -(cf.notional_before * cf.coupon_rate * rem_frac)

                acc_frac = year_fraction(
                    cf.accrual_start,
                    settlement_date,
                    ts.day_count,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    frequency=ts.frequency if ts.frequency > 0 else 1,
                    is_termination=is_term,
                )
                return cf.notional_before * cf.coupon_rate * acc_frac
    return ZERO


def _remaining_flows_and_exponents(
    ts: TermSheet,
    schedule: Sequence[CashFlow],
    settlement_date: date,
) -> Tuple[List[Tuple[float, float, float]], Decimal]:
    """
    Return ([(cf_amount, time_years, period_exponent), ...], accrued_decimal).
    period_exponent is expressed in compounding periods (or years if continuous).
    """
    accrued = accrued_interest(ts, schedule, settlement_date)
    freq = _compounding_frequency(ts)
    bond_freq = ts.frequency if ts.frequency > 0 else 1

    # Filter flows payable strictly after settlement_date (respecting ex-dividend)
    active_flows: List[Tuple[int, CashFlow]] = []
    for idx, cf in enumerate(schedule):
        if cf.payment_date <= settlement_date:
            continue
        if (
            ts.ex_dividend_days > 0
            and cf.accrual_start <= settlement_date < cf.accrual_end
            and (cf.payment_date - settlement_date).days <= ts.ex_dividend_days
        ):
            # Ex-dividend coupon goes to seller, only principal (if any) belongs to buyer
            if cf.principal_amount > ZERO:
                modified = CashFlow(
                    period_index=cf.period_index,
                    accrual_start=cf.accrual_start,
                    accrual_end=cf.accrual_end,
                    payment_date=cf.payment_date,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    day_count_fraction=cf.day_count_fraction,
                    coupon_rate=ZERO,
                    notional_before=cf.notional_before,
                    coupon_amount=ZERO,
                    principal_amount=cf.principal_amount,
                    total_amount=cf.principal_amount,
                    is_stub=cf.is_stub,
                )
                active_flows.append((idx, modified))
            continue
        active_flows.append((idx, cf))

    if not active_flows:
        return [], accrued

    # Determine fractional first period omega for STREET convention
    use_street = (
        ts.discounting == DiscountingConvention.STREET
        and ts.coupon_type != CouponType.ZERO
        and settlement_date >= ts.effective_dated_date()
        and freq is not None
    )

    omega = 1.0
    if use_street:
        first_idx, first_cf = active_flows[0]
        if first_cf.accrual_start < settlement_date < first_cf.accrual_end:
            rem = float(
                year_fraction(
                    settlement_date,
                    first_cf.accrual_end,
                    ts.day_count,
                    ref_start=first_cf.ref_start,
                    ref_end=first_cf.ref_end,
                    frequency=bond_freq,
                    is_termination=(first_idx == len(schedule) - 1),
                )
            )
            full = float(first_cf.day_count_fraction)
            omega = rem / full if full > 0 else 1.0
        elif first_cf.is_stub:
            omega = float(first_cf.day_count_fraction) * bond_freq

    out: List[Tuple[float, float, float]] = []
    for k, (orig_idx, cf) in enumerate(active_flows):
        t_years = float(
            year_fraction(
                settlement_date,
                cf.payment_date,
                ts.day_count,
                ref_start=cf.ref_start,
                ref_end=cf.ref_end,
                frequency=bond_freq,
                is_termination=(orig_idx == len(schedule) - 1),
            )
        )
        if freq is None:
            exponent = t_years
        elif use_street:
            # Map periods into compounding frequency units
            scale = float(freq) / float(bond_freq)
            if k == 0:
                exponent = omega * scale
            else:
                # Account for any non-regular stub in street mode
                if cf.is_stub:
                    prev_exp = out[-1][2]
                    exponent = prev_exp + float(cf.day_count_fraction) * float(freq)
                else:
                    exponent = (omega + k) * scale
        else:
            exponent = t_years * float(freq)
        out.append((float(cf.total_amount), t_years, exponent))

    return out, accrued


def _eval_yield_metrics(
    flows: Sequence[Tuple[float, float, float]],
    freq: Optional[int],
    y: float,
) -> Tuple[float, float, float, float]:
    """
    Return (dirty_price, dP_dy, d2P_dy2, macaulay_duration) at annual yield y.
    """
    if not flows:
        return 0.0, 0.0, 0.0, 0.0

    pv = 0.0
    dp_dy = 0.0
    d2p_dy2 = 0.0
    weighted_t = 0.0

    if freq is None:
        # Continuous compounding: DF = exp(-y * t)
        for amt, t_yr, exp_t in flows:
            df = math.exp(-y * exp_t)
            c_pv = amt * df
            pv += c_pv
            dp_dy -= exp_t * c_pv
            d2p_dy2 += (exp_t * exp_t) * c_pv
            weighted_t += t_yr * c_pv
    else:
        base = 1.0 + y / freq
        if base <= 0.0:
            raise ValueError(f"Yield {y} results in non-positive compounding base")
        inv_base = 1.0 / base
        inv_freq = 1.0 / freq
        for amt, t_yr, k in flows:
            df = base ** (-k)
            c_pv = amt * df
            pv += c_pv
            d_k = -k * inv_freq * inv_base * c_pv
            dp_dy += d_k
            d2p_dy2 += k * (k + 1.0) * (inv_freq * inv_freq) * (inv_base * inv_base) * c_pv
            weighted_t += (k * inv_freq) * c_pv

    mac_dur = weighted_t / pv if pv > 0.0 else 0.0
    return pv, dp_dy, d2p_dy2, mac_dur


def price_from_yield(
    ts: TermSheet,
    settlement_date: date,
    ytm: Decimal,
    *,
    schedule: Optional[Sequence[CashFlow]] = None,
) -> PricingResult:
    """Compute exact clean/dirty price, accrued interest, duration, DV01, and convexity from YTM."""
    sched = schedule if schedule is not None else build_schedule(ts)
    flows, accrued = _remaining_flows_and_exponents(ts, sched, settlement_date)
    freq = _compounding_frequency(ts)
    y_float = float(ytm)

    dirty_f, dp_dy, d2p_dy2, mac_dur_f = _eval_yield_metrics(flows, freq, y_float)
    with localcontext() as ctx:
        ctx.prec = 28
        dirty_d = Decimal(f"{dirty_f:.12f}")
        clean_d = dirty_d - accrued

    mod_dur_f = (-dp_dy / dirty_f) if dirty_f > 0 else 0.0
    dv01_f = -dp_dy * 0.0001
    conv_f = (d2p_dy2 / dirty_f) if dirty_f > 0 else 0.0

    return PricingResult(
        bond_id=ts.bond_id,
        settlement_date=settlement_date,
        clean_price=clean_d.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        dirty_price=dirty_d.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        accrued_interest=accrued.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        ytm=ytm,
        z_spread_bps=None,
        macaulay_duration=Decimal(f"{mac_dur_f:.8f}"),
        modified_duration=Decimal(f"{mod_dur_f:.8f}"),
        effective_duration=None,
        dv01=Decimal(f"{dv01_f:.8f}"),
        convexity=Decimal(f"{conv_f:.8f}"),
        remaining_cash_flows=len(flows),
    )


def _solve_root_newton_brent(
    fn_and_deriv: Callable[[float], Tuple[float, float]],
    target: float,
    lo: float,
    hi: float,
    tol: float = 1e-12,
    max_iter: int = 100,
) -> float:
    """Safeguarded Newton-Raphson + bisection/Brent hybrid guaranteed to stay within bracket."""
    f_lo = fn_and_deriv(lo)[0] - target
    f_hi = fn_and_deriv(hi)[0] - target
    if abs(f_lo) <= tol:
        return lo
    if abs(f_hi) <= tol:
        return hi
    if f_lo * f_hi > 0:
        raise ValueError(
            f"Root not bracketed in [{lo}, {hi}]: f(lo)={f_lo:.6g}, f(hi)={f_hi:.6g}"
        )

    # Ensure lo has f_lo > 0 and hi has f_hi < 0 for decreasing pricing functions
    if f_lo < 0:
        lo, hi = hi, lo
        f_lo, f_hi = f_hi, f_lo

    x = 0.5 * (lo + hi)
    for _ in range(max_iter):
        val, deriv = fn_and_deriv(x)
        err = val - target
        if abs(err) <= tol or abs(hi - lo) <= 1e-14:
            return x
        if err > 0:
            lo, f_lo = x, err
        else:
            hi, f_hi = x, err

        # Newton proposal
        if abs(deriv) > 1e-16:
            x_new = x - err / deriv
        else:
            x_new = 0.5 * (lo + hi)

        # Safeguard: fall back to midpoint if Newton exits open bracket
        min_b, max_b = (lo, hi) if lo < hi else (hi, lo)
        if not (min_b < x_new < max_b):
            x_new = 0.5 * (lo + hi)
        x = x_new

    return x


def _solve_ytm_from_flows(
    flows: Sequence[Tuple[float, float, float]],
    freq: Optional[int],
    target_dirty: float,
    face_value: Decimal,
) -> Decimal:
    lo = -0.90 if freq is None else -float(freq) * 0.90
    hi = 10.0

    def fn_d(y: float) -> Tuple[float, float]:
        pv, dp, _, _ = _eval_yield_metrics(flows, freq, y)
        return pv, dp

    tol = 1e-12 * float(face_value)
    root = _solve_root_newton_brent(fn_d, target_dirty, lo, hi, tol=tol)
    return Decimal(f"{root:.10f}")


def solve_ytm(
    ts: TermSheet,
    settlement_date: date,
    price: Decimal,
    *,
    is_clean: bool = True,
    schedule: Optional[Sequence[CashFlow]] = None,
) -> Decimal:
    """Solve deterministic Yield-to-Maturity matching target clean or dirty price."""
    sched = schedule if schedule is not None else build_schedule(ts)
    flows, accrued = _remaining_flows_and_exponents(ts, sched, settlement_date)
    if not flows:
        return ZERO

    freq = _compounding_frequency(ts)
    target_dirty = float(price + accrued) if is_clean else float(price)
    if target_dirty <= 0.0:
        raise ValueError("Target dirty price must be strictly positive")

    return _solve_ytm_from_flows(flows, freq, target_dirty, ts.face_value)


def price_from_curve(
    ts: TermSheet,
    settlement_date: date,
    curve: YieldCurve,
    *,
    z_spread_bps: Decimal = ZERO,
    schedule: Optional[Sequence[CashFlow]] = None,
    compute_krd: bool = False,
    compute_oas: bool = False,
    rate_vol: float = 0.01,
) -> PricingResult:
    """
    Price a bond off a bootstrapped zero-discount YieldCurve with optional Z-spread,
    effective duration, key-rate durations, YTW, and binomial-tree OAS price.
    """
    sched = schedule if schedule is not None else build_schedule(
        ts,
        forward_rate_fn=(
            lambda d1, d2: curve.forward_rate(d1, d2, ts.day_count)
        )
        if ts.coupon_type == CouponType.FLOATING
        else None,
    )
    flows, accrued = _remaining_flows_and_exponents(ts, sched, settlement_date)
    if not flows:
        return PricingResult(
            bond_id=ts.bond_id,
            settlement_date=settlement_date,
            clean_price=ZERO,
            dirty_price=ZERO,
            accrued_interest=ZERO,
            ytm=ZERO,
            z_spread_bps=z_spread_bps,
            macaulay_duration=ZERO,
            modified_duration=ZERO,
            effective_duration=ZERO,
            dv01=ZERO,
            convexity=ZERO,
            remaining_cash_flows=0,
        )

    z = float(z_spread_bps) / 10000.0
    active_cfs = [cf for cf in sched if cf.payment_date > settlement_date]

    t_settle_curve = curve.time_in_years(settlement_date)
    df_settle_curve = max(curve.discount_factor_at_time(t_settle_curve), 1e-15)
    bump_bps = 1.0
    dy = bump_bps / 10000.0

    # Precompute curve cash-flow PV terms once (and evaluate +/- 1bp parallel shift inline!)
    cf_curve_terms: List[Tuple[float, float, float]] = []
    dirty_f = 0.0
    pv_up = 0.0
    pv_dn = 0.0
    for cf in active_cfs:
        t_pay_abs = curve.time_in_years(cf.payment_date)
        t_val = max(t_pay_abs - t_settle_curve, 0.0)
        df_pay = curve.discount_factor_at_time(t_pay_abs) / df_settle_curve
        amt = float(cf.total_amount)
        if (
            ts.ex_dividend_days > 0
            and cf.accrual_start <= settlement_date < cf.accrual_end
            and (cf.payment_date - settlement_date).days <= ts.ex_dividend_days
        ):
            amt = float(cf.principal_amount)
        cf_curve_terms.append((amt, t_pay_abs, t_val))
        pv_cf = amt * df_pay * math.exp(-z * t_val)
        dirty_f += pv_cf
        shift_factor = math.exp(-dy * t_val)
        pv_up += pv_cf * shift_factor
        pv_dn += pv_cf / shift_factor

    def pv_on_curve(c: YieldCurve, z_val: float) -> float:
        t0_c = c.time_in_years(settlement_date)
        df0_c = max(c.discount_factor_at_time(t0_c), 1e-15)
        total = 0.0
        for amt, t_pay_abs, t_val in cf_curve_terms:
            df_pay = c.discount_factor_at_time(t_pay_abs) / df0_c
            total += amt * df_pay * math.exp(-z_val * t_val)
        return total

    with localcontext() as ctx:
        ctx.prec = 28
        dirty_d = Decimal(f"{dirty_f:.12f}")
        clean_d = dirty_d - accrued

    freq = _compounding_frequency(ts)
    ytm = _solve_ytm_from_flows(flows, freq, dirty_f, ts.face_value)
    _, dp_dy, d2p_dy2, mac_dur_f = _eval_yield_metrics(flows, freq, float(ytm))
    mod_dur_f = (-dp_dy / dirty_f) if dirty_f > 0 else 0.0
    dv01_f = -dp_dy * 0.0001
    conv_f = (d2p_dy2 / dirty_f) if dirty_f > 0 else 0.0
    eff_dur = (pv_dn - pv_up) / (2.0 * dirty_f * dy) if dirty_f > 0 else 0.0

    krds: Tuple[Tuple[str, Decimal], ...] = ()
    if compute_krd:
        krd_list: List[Tuple[str, Decimal]] = []
        for kt in DEFAULT_KEY_TENORS:
            c_up = curve.bump_key_rate(kt, DEFAULT_KEY_TENORS, bump_bps)
            c_dn = curve.bump_key_rate(kt, DEFAULT_KEY_TENORS, -bump_bps)
            k_dur = (pv_on_curve(c_dn, z) - pv_on_curve(c_up, z)) / (
                2.0 * dirty_f * dy
            )
            krd_list.append((f"{kt:g}Y", Decimal(f"{k_dur:.6f}")))
        krds = tuple(krd_list)

    ytw: Optional[Decimal] = None
    workout_dt: Optional[date] = None
    oas_price: Optional[Decimal] = None
    if ts.options:
        ytw, workout_dt = compute_ytw(ts, settlement_date, clean_d, schedule=sched)
        if compute_oas:
            oas_f = price_callable_binomial_tree(
                ts, sched, settlement_date, curve, z_spread_bps=z_spread_bps, sigma=rate_vol
            )
            oas_price = Decimal(f"{oas_f:.8f}")

    return PricingResult(
        bond_id=ts.bond_id,
        settlement_date=settlement_date,
        clean_price=clean_d.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        dirty_price=dirty_d.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        accrued_interest=accrued.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_EVEN),
        ytm=ytm,
        z_spread_bps=z_spread_bps,
        macaulay_duration=Decimal(f"{mac_dur_f:.8f}"),
        modified_duration=Decimal(f"{mod_dur_f:.8f}"),
        effective_duration=Decimal(f"{eff_dur:.8f}"),
        dv01=Decimal(f"{dv01_f:.8f}"),
        convexity=Decimal(f"{conv_f:.8f}"),
        ytw=ytw,
        workout_date=workout_dt,
        oas_price=oas_price,
        key_rate_durations=krds,
        remaining_cash_flows=len(active_cfs),
    )


def solve_z_spread(
    ts: TermSheet,
    settlement_date: date,
    curve: YieldCurve,
    price: Decimal,
    *,
    is_clean: bool = True,
    schedule: Optional[Sequence[CashFlow]] = None,
) -> Decimal:
    """Solve constant Z-spread (in basis points) over YieldCurve matching target price."""
    sched = schedule if schedule is not None else build_schedule(ts)
    accrued = accrued_interest(ts, sched, settlement_date)
    target_dirty = float(price + accrued) if is_clean else float(price)
    active_cfs = [cf for cf in sched if cf.payment_date > settlement_date]
    if not active_cfs:
        return ZERO

    base_df = max(curve.discount_factor(settlement_date), 1e-15)
    t0 = curve.time_in_years(settlement_date)
    terms: List[Tuple[float, float, float]] = []
    for cf in active_cfs:
        t_val = max(curve.time_in_years(cf.payment_date) - t0, 0.0)
        df_pay = curve.discount_factor(cf.payment_date) / base_df
        terms.append((float(cf.total_amount), df_pay, t_val))

    def fn_d(z: float) -> Tuple[float, float]:
        pv = 0.0
        dp = 0.0
        for amt, df_p, t_v in terms:
            val = amt * df_p * math.exp(-z * t_v)
            pv += val
            dp -= t_v * val
        return pv, dp

    tol = 1e-12 * float(ts.face_value)
    z_root = _solve_root_newton_brent(fn_d, target_dirty, -0.5, 5.0, tol=tol)
    return Decimal(f"{z_root * 10000.0:.6f}")


def compute_ytw(
    ts: TermSheet,
    settlement_date: date,
    clean_price: Decimal,
    *,
    schedule: Optional[Sequence[CashFlow]] = None,
) -> Tuple[Decimal, date]:
    """Compute Yield-to-Worst and corresponding workout date across maturity and embedded options."""
    sched = schedule if schedule is not None else build_schedule(ts)
    ytm = solve_ytm(ts, settlement_date, clean_price, is_clean=True, schedule=sched)
    candidates: List[Tuple[Decimal, date]] = [(ytm, ts.maturity_date)]

    for opt in ts.options:
        if opt.exercise_date <= settlement_date or opt.exercise_date >= ts.maturity_date:
            continue
        if opt.option_type.upper() != "CALL":
            continue
        # Truncate schedule at exercise date, adding stub coupon accrued to exercise_date if needed
        trunc_cfs = [cf for cf in sched if cf.payment_date <= opt.exercise_date]
        last_paid = trunc_cfs[-1].payment_date if trunc_cfs else ts.effective_dated_date()
        if trunc_cfs:
            rem_notional = trunc_cfs[-1].notional_before - trunc_cfs[-1].principal_amount
        else:
            rem_notional = ts.face_value
        strike_amt = (rem_notional * opt.strike_price_pct) / HUNDRED

        if opt.exercise_date > last_paid:
            # Find period spanning opt.exercise_date to compute stub coupon
            spanning = next(
                (
                    cf
                    for cf in sched
                    if cf.accrual_start <= opt.exercise_date <= cf.payment_date
                ),
                sched[-1],
            )
            stub_dcf = year_fraction(
                last_paid,
                opt.exercise_date,
                ts.day_count,
                ref_start=spanning.ref_start,
                ref_end=spanning.ref_end,
                frequency=ts.frequency if ts.frequency > 0 else 1,
            )
            stub_cpn = rem_notional * spanning.coupon_rate * stub_dcf
            trunc_cfs.append(
                CashFlow(
                    period_index=len(trunc_cfs) + 1,
                    accrual_start=last_paid,
                    accrual_end=opt.exercise_date,
                    payment_date=opt.exercise_date,
                    ref_start=spanning.ref_start,
                    ref_end=spanning.ref_end,
                    day_count_fraction=stub_dcf,
                    coupon_rate=spanning.coupon_rate,
                    notional_before=rem_notional,
                    coupon_amount=stub_cpn,
                    principal_amount=strike_amt,
                    total_amount=stub_cpn + strike_amt,
                    is_stub=True,
                )
            )
        else:
            last_cf = trunc_cfs[-1]
            trunc_cfs[-1] = CashFlow(
                period_index=last_cf.period_index,
                accrual_start=last_cf.accrual_start,
                accrual_end=last_cf.accrual_end,
                payment_date=opt.exercise_date,
                ref_start=last_cf.ref_start,
                ref_end=last_cf.ref_end,
                day_count_fraction=last_cf.day_count_fraction,
                coupon_rate=last_cf.coupon_rate,
                notional_before=last_cf.notional_before,
                coupon_amount=last_cf.coupon_amount,
                principal_amount=last_cf.principal_amount + strike_amt,
                total_amount=last_cf.coupon_amount + last_cf.principal_amount + strike_amt,
                is_stub=last_cf.is_stub,
            )
        try:
            y_opt = solve_ytm(ts, settlement_date, clean_price, is_clean=True, schedule=trunc_cfs)
            candidates.append((y_opt, opt.exercise_date))
        except ValueError:
            continue

    worst_y, worst_d = min(candidates, key=lambda x: x[0])
    return worst_y, worst_d


def price_callable_binomial_tree(
    ts: TermSheet,
    schedule: Sequence[CashFlow],
    settlement_date: date,
    curve: YieldCurve,
    *,
    z_spread_bps: Decimal = ZERO,
    sigma: float = 0.01,
    steps_per_year: int = 12,
) -> float:
    """
    Deterministic Ho-Lee binomial short-rate lattice calibrated to YieldCurve
    to price embedded call/put options via backward induction.
    """
    t0 = curve.time_in_years(settlement_date)
    t_mat = max(curve.time_in_years(ts.maturity_date) - t0, 0.0)
    if t_mat <= 0.0:
        return 0.0

    n_steps = max(2, int(round(t_mat * steps_per_year)))
    dt = t_mat / n_steps
    z = float(z_spread_bps) / 10000.0
    base_df = max(curve.discount_factor(settlement_date), 1e-15)

    # Calibrate additive drift theta_i at each time step via forward Arrow-Debreu prices
    # Short rate r(i, j) = alpha_i + (2*j - i) * sigma * sqrt(dt)
    dx = sigma * math.sqrt(dt)
    alphas: List[float] = []
    ad_prices = [1.0]  # Arrow-Debreu state prices at step i

    for i in range(n_steps):
        target_df = curve.discount_factor_at_time(t0 + (i + 1) * dt) / base_df
        # Sum_j AD_j * exp(-(alpha_i + (2j - i)*dx)*dt) == target_df
        weighted = sum(
            ad_prices[j] * math.exp(-((2 * j - i) * dx) * dt)
            for j in range(i + 1)
        )
        alpha_i = math.log(max(weighted, 1e-18) / max(target_df, 1e-18)) / dt
        alphas.append(alpha_i)

        next_ad = [0.0] * (i + 2)
        for j in range(i + 1):
            r_ij = alpha_i + (2 * j - i) * dx
            disc = math.exp(-r_ij * dt)
            next_ad[j] += 0.5 * ad_prices[j] * disc
            next_ad[j + 1] += 0.5 * ad_prices[j] * disc
        ad_prices = next_ad

    # Map cash flows & options onto nearest tree steps
    step_cfs = [0.0] * (n_steps + 1)
    step_rem_notional = [float(ts.face_value)] * (n_steps + 1)
    for cf in schedule:
        if cf.payment_date <= settlement_date:
            continue
        t_cf = max(curve.time_in_years(cf.payment_date) - t0, 0.0)
        s = min(n_steps, max(1, int(round(t_cf / dt))))
        step_cfs[s] += float(cf.total_amount)
        rem_after = float(cf.notional_before - cf.principal_amount)
        for idx_s in range(s, n_steps + 1):
            step_rem_notional[idx_s] = rem_after

    step_calls: dict[int, float] = {}
    step_puts: dict[int, float] = {}
    for opt in ts.options:
        if opt.exercise_date <= settlement_date or opt.exercise_date >= ts.maturity_date:
            continue
        t_opt = max(curve.time_in_years(opt.exercise_date) - t0, 0.0)
        s = min(n_steps - 1, max(1, int(round(t_opt / dt))))
        strike_val = step_rem_notional[s] * float(opt.strike_price_pct) / 100.0
        if opt.option_type.upper() == "CALL":
            step_calls[s] = strike_val
        else:
            step_puts[s] = strike_val

    # Backward induction from terminal step
    values = [step_cfs[n_steps]] * (n_steps + 1)
    for i in range(n_steps - 1, -1, -1):
        new_vals = [0.0] * (i + 1)
        alpha_i = alphas[i]
        for j in range(i + 1):
            r_ij = alpha_i + (2 * j - i) * dx + z
            disc = math.exp(-r_ij * dt)
            hold = 0.5 * (values[j] + values[j + 1]) * disc
            if i in step_calls:
                hold = min(hold, step_calls[i])
            if i in step_puts:
                hold = max(hold, step_puts[i])
            new_vals[j] = hold + step_cfs[i]
        values = new_vals

    return values[0]
