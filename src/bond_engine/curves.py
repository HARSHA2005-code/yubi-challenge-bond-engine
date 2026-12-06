"""Deterministic yield-curve construction, bootstrapping, and interpolation."""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date
from decimal import Decimal
from typing import Iterable, List, Sequence, Tuple

from bond_engine.daycount import year_fraction
from bond_engine.types import DayCountConvention, MarketQuote


class YieldCurve:
    """
    Zero-coupon / discount-factor curve using piecewise log-linear DF interpolation
    (equivalent to piecewise-constant instantaneous forward rates).
    """

    def __init__(
        self,
        valuation_date: date,
        tenors: Sequence[float],
        discount_factors: Sequence[float],
        day_count: DayCountConvention = DayCountConvention.ACT_365F,
    ) -> None:
        if len(tenors) != len(discount_factors) or not tenors:
            raise ValueError("tenors and discount_factors must be non-empty and equal length")

        pairs = sorted(zip(tenors, discount_factors), key=lambda x: x[0])
        if pairs[0][0] > 0.0:
            pairs.insert(0, (0.0, 1.0))
        elif abs(pairs[0][1] - 1.0) > 1e-12:
            raise ValueError("Discount factor at t=0 must be 1.0")

        self.valuation_date = valuation_date
        self.day_count = day_count
        self.tenors: Tuple[float, ...] = tuple(float(t) for t, _ in pairs)
        self.discount_factors: Tuple[float, ...] = tuple(float(df) for _, df in pairs)
        for i in range(len(self.tenors)):
            if self.discount_factors[i] <= 0.0:
                raise ValueError("Discount factors must be strictly positive")
            if i > 0 and self.tenors[i] <= self.tenors[i - 1]:
                raise ValueError("Curve tenors must be strictly increasing")
        self._log_dfs: Tuple[float, ...] = tuple(math.log(df) for df in self.discount_factors)

    def time_in_years(self, target_date: date) -> float:
        if target_date <= self.valuation_date:
            return 0.0
        if self.day_count == DayCountConvention.ACT_365F:
            return (target_date - self.valuation_date).days / 365.0
        if self.day_count == DayCountConvention.ACT_360:
            return (target_date - self.valuation_date).days / 360.0
        return float(year_fraction(self.valuation_date, target_date, self.day_count))

    def discount_factor_at_time(self, t: float) -> float:
        if t <= 0.0:
            return 1.0
        idx = bisect_right(self.tenors, t)
        if idx >= len(self.tenors):
            # Flat instantaneous forward extrapolation beyond final node
            t0, t1 = self.tenors[-2], self.tenors[-1]
            l0, l1 = self._log_dfs[-2], self._log_dfs[-1]
            slope = (l1 - l0) / (t1 - t0) if t1 > t0 else 0.0
            return math.exp(l1 + slope * (t - t1))
        t0, t1 = self.tenors[idx - 1], self.tenors[idx]
        l0, l1 = self._log_dfs[idx - 1], self._log_dfs[idx]
        w = (t - t0) / (t1 - t0)
        return math.exp(l0 + w * (l1 - l0))

    def discount_factor(self, target_date: date) -> float:
        return self.discount_factor_at_time(self.time_in_years(target_date))

    def zero_rate(self, t: float) -> float:
        if t <= 1e-12:
            if len(self.tenors) >= 2 and self.tenors[1] > 0.0:
                return -self._log_dfs[1] / self.tenors[1]
            return 0.0
        return -math.log(self.discount_factor_at_time(t)) / t

    def forward_rate(self, d1: date, d2: date, dc: DayCountConvention) -> Decimal:
        if d2 <= d1:
            return Decimal("0")
        df1 = self.discount_factor(d1)
        df2 = self.discount_factor(d2)
        alpha = float(year_fraction(d1, d2, dc))
        if alpha <= 0.0:
            return Decimal("0")
        fwd = (df1 / df2 - 1.0) / alpha
        return Decimal(f"{fwd:.12f}")

    def parallel_shift(self, shift_bps: float) -> "YieldCurve":
        """Return a new YieldCurve shifted in continuous zero rates by shift_bps."""
        dy = shift_bps / 10000.0
        new_dfs = [1.0]
        for t, df in zip(self.tenors[1:], self.discount_factors[1:]):
            new_dfs.append(df * math.exp(-dy * t))
        return YieldCurve(self.valuation_date, self.tenors, new_dfs, self.day_count)

    def bump_key_rate(
        self,
        target_tenor: float,
        all_key_tenors: Sequence[float],
        shift_bps: float,
    ) -> "YieldCurve":
        """Apply a triangular key-rate tent shift centered at target_tenor."""
        sorted_keys = sorted(all_key_tenors)
        pos = sorted_keys.index(target_tenor)
        left = sorted_keys[pos - 1] if pos > 0 else None
        right = sorted_keys[pos + 1] if pos + 1 < len(sorted_keys) else None
        dy = shift_bps / 10000.0

        def weight(t: float) -> float:
            if t <= 0.0:
                return 0.0
            if abs(t - target_tenor) < 1e-12:
                return 1.0
            if t < target_tenor:
                if left is None:
                    return 1.0
                if t <= left:
                    return 0.0
                return (t - left) / (target_tenor - left)
            else:
                if right is None:
                    return 1.0
                if t >= right:
                    return 0.0
                return (right - t) / (right - target_tenor)

        # Evaluate on union of curve tenors and key tenors so tent peak is captured accurately
        grid = sorted(set(self.tenors) | set(sorted_keys) | {0.0})
        new_dfs = []
        for t in grid:
            df_base = self.discount_factor_at_time(t)
            w = weight(t)
            new_dfs.append(df_base * math.exp(-dy * w * t))
        return YieldCurve(self.valuation_date, grid, new_dfs, self.day_count)

    @classmethod
    def flat(
        cls,
        valuation_date: date,
        continuous_rate: float,
        max_tenor: float = 30.0,
        day_count: DayCountConvention = DayCountConvention.ACT_365F,
    ) -> "YieldCurve":
        tenors = [0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, max_tenor]
        dfs = [math.exp(-continuous_rate * t) for t in tenors]
        return cls(valuation_date, tenors, dfs, day_count=day_count)

    @classmethod
    def bootstrap(
        cls,
        valuation_date: date,
        quotes: Iterable[MarketQuote],
        day_count: DayCountConvention = DayCountConvention.ACT_365F,
    ) -> "YieldCurve":
        """
        Bootstrap discount factors sequentially from money-market deposits and par coupon bonds.
        Guarantees exact calibration repricing across all quotes.
        """
        ordered = sorted(quotes, key=lambda q: float(q.maturity_years))
        if not ordered:
            raise ValueError("At least one market quote is required to bootstrap a curve")

        tenors: List[float] = [0.0]
        dfs: List[float] = [1.0]

        for q in ordered:
            t_mat = float(q.maturity_years)
            rate = float(q.rate)
            if t_mat <= tenors[-1]:
                raise ValueError(f"Duplicate or non-increasing quote maturity: {t_mat}")

            if q.instrument_type.upper() == "DEPOSIT":
                df_mat = 1.0 / (1.0 + rate * t_mat)
                tenors.append(t_mat)
                dfs.append(df_mat)
            elif q.instrument_type.upper() == "PAR_BOND":
                freq = q.frequency if q.frequency > 0 else 1
                dt = 1.0 / freq
                coupon_times: List[float] = []
                cur = t_mat
                while cur > 1e-9:
                    coupon_times.append(cur)
                    cur -= dt
                coupon_times.reverse()
                cpn = rate / freq

                # Partition prior coupon times into known (<= last node) vs interpolated (> last node)
                last_t = tenors[-1]
                last_log_df = math.log(dfs[-1])

                def par_residual(df_cand: float) -> float:
                    log_cand = math.log(df_cand)
                    pv = 0.0
                    for tc in coupon_times[:-1]:
                        if tc <= last_t + 1e-12:
                            tmp_curve = cls(valuation_date, tenors, dfs, day_count)
                            df_c = tmp_curve.discount_factor_at_time(tc)
                        else:
                            w = (tc - last_t) / (t_mat - last_t)
                            df_c = math.exp(last_log_df + w * (log_cand - last_log_df))
                        pv += cpn * df_c
                    pv += (1.0 + cpn) * df_cand
                    return pv - 1.0

                # Fast bisection/Brent over (1e-8, 2.0)
                lo, hi = 1e-8, 2.0
                f_lo, f_hi = par_residual(lo), par_residual(hi)
                if f_lo * f_hi > 0:
                    raise ValueError(f"Cannot bracket par bond bootstrap at maturity {t_mat}")
                for _ in range(90):
                    mid = 0.5 * (lo + hi)
                    f_mid = par_residual(mid)
                    if abs(f_mid) < 1e-14 or (hi - lo) < 1e-15:
                        df_mat = mid
                        break
                    if f_lo * f_mid <= 0:
                        hi, f_hi = mid, f_mid
                    else:
                        lo, f_lo = mid, f_mid
                else:
                    df_mat = 0.5 * (lo + hi)

                tenors.append(t_mat)
                dfs.append(df_mat)
            else:
                raise ValueError(f"Unsupported instrument_type: {q.instrument_type}")

        return cls(valuation_date, tenors, dfs, day_count=day_count)

    def verify_calibration(self, quotes: Iterable[MarketQuote]) -> float:
        """Return max absolute repricing error across calibration quotes."""
        max_err = 0.0
        for q in quotes:
            t_mat = float(q.maturity_years)
            rate = float(q.rate)
            if q.instrument_type.upper() == "DEPOSIT":
                implied = (1.0 / self.discount_factor_at_time(t_mat) - 1.0) / t_mat
                max_err = max(max_err, abs(implied - rate))
            elif q.instrument_type.upper() == "PAR_BOND":
                freq = q.frequency if q.frequency > 0 else 1
                dt = 1.0 / freq
                times: List[float] = []
                cur = t_mat
                while cur > 1e-9:
                    times.append(cur)
                    cur -= dt
                times.reverse()
                cpn = rate / freq
                pv = sum(cpn * self.discount_factor_at_time(t) for t in times[:-1]) + (
                    1.0 + cpn
                ) * self.discount_factor_at_time(t_mat)
                max_err = max(max_err, abs(pv - 1.0))
        return max_err
