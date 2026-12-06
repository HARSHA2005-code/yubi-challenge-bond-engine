"""High-precision Decimal day-count fraction implementations."""

from __future__ import annotations

import calendar as std_cal
from datetime import date
from decimal import Context, Decimal
from typing import Optional

from bond_engine.calendar import add_months
from bond_engine.types import DayCountConvention

ZERO = Decimal("0")
ONE = Decimal("1")
D360 = Decimal("360")
D365 = Decimal("365")
D366 = Decimal("366")
_CTX = Context(prec=28)


def _is_last_day_of_feb(d: date) -> bool:
    return d.month == 2 and d.day == std_cal.monthrange(d.year, 2)[1]


def _days_in_year(year: int) -> Decimal:
    return D366 if std_cal.isleap(year) else D365


def year_fraction(
    d1: date,
    d2: date,
    convention: DayCountConvention,
    *,
    ref_start: Optional[date] = None,
    ref_end: Optional[date] = None,
    frequency: int = 2,
    is_termination: bool = False,
) -> Decimal:
    """
    Compute exact Decimal year fraction alpha(d1, d2) under standard market conventions.

    Enforces alpha(d, d) == 0 and rejects d2 < d1.
    """
    if d2 < d1:
        raise ValueError(f"End date {d2} precedes start date {d1}")
    if d1 == d2:
        return ZERO

    if convention == DayCountConvention.ACT_360:
        return _CTX.divide(Decimal((d2 - d1).days), D360)

    if convention == DayCountConvention.ACT_365F:
        return _CTX.divide(Decimal((d2 - d1).days), D365)

    if convention == DayCountConvention.ACT_ACT_ISDA:
        if d1.year == d2.year:
            return _CTX.divide(Decimal((d2 - d1).days), _days_in_year(d1.year))
        total = ZERO
        year_end = date(d1.year + 1, 1, 1)
        total = _CTX.add(total, _CTX.divide(Decimal((year_end - d1).days), _days_in_year(d1.year)))
        for _ in range(d1.year + 1, d2.year):
            total = _CTX.add(total, ONE)
        year_start = date(d2.year, 1, 1)
        total = _CTX.add(total, _CTX.divide(Decimal((d2 - year_start).days), _days_in_year(d2.year)))
        return total

    if convention == DayCountConvention.ACT_ACT_ICMA:
        freq = frequency if frequency > 0 else 1
        r_start = ref_start if ref_start is not None else d1
        r_end = ref_end if ref_end is not None else d2
        if r_end <= r_start:
            raise ValueError("ACT/ACT_ICMA requires ref_end > ref_start")
        if d1 >= r_start and d2 <= r_end:
            return _CTX.divide(
                Decimal((d2 - d1).days),
                Decimal(freq * (r_end - r_start).days),
            )
        step_months = 12 // freq if 12 % freq == 0 else 12
        total = ZERO
        cur_start = r_start
        cur_end = r_end
        while d1 < cur_start:
            prev_start = add_months(cur_start, -step_months, preserve_eom=True)
            overlap_s = max(d1, prev_start)
            overlap_e = min(d2, cur_start)
            if overlap_e > overlap_s:
                part = _CTX.divide(
                    Decimal((overlap_e - overlap_s).days),
                    Decimal(freq * (cur_start - prev_start).days),
                )
                total = _CTX.add(total, part)
            cur_start = prev_start
        overlap_s = max(d1, r_start)
        overlap_e = min(d2, r_end)
        if overlap_e > overlap_s:
            part = _CTX.divide(
                Decimal((overlap_e - overlap_s).days),
                Decimal(freq * (r_end - r_start).days),
            )
            total = _CTX.add(total, part)
        while d2 > cur_end:
            next_end = add_months(cur_end, step_months, preserve_eom=True)
            overlap_s = max(d1, cur_end)
            overlap_e = min(d2, next_end)
            if overlap_e > overlap_s:
                part = _CTX.divide(
                    Decimal((overlap_e - overlap_s).days),
                    Decimal(freq * (next_end - cur_end).days),
                )
                total = _CTX.add(total, part)
            cur_end = next_end
        return total

    if convention == DayCountConvention.THIRTY_360_US:
        dd1 = 30 if d1.day == 31 else d1.day
        dd2 = 30 if (d2.day == 31 and dd1 == 30) else d2.day
        num = 360 * (d2.year - d1.year) + 30 * (d2.month - d1.month) + (dd2 - dd1)
        return _CTX.divide(Decimal(num), D360)

    if convention == DayCountConvention.THIRTY_E_360:
        dd1 = 30 if d1.day == 31 else d1.day
        dd2 = 30 if d2.day == 31 else d2.day
        num = 360 * (d2.year - d1.year) + 30 * (d2.month - d1.month) + (dd2 - dd1)
        return _CTX.divide(Decimal(num), D360)

    if convention == DayCountConvention.THIRTY_E_360_ISDA:
        dd1 = 30 if (d1.day == 31 or _is_last_day_of_feb(d1)) else d1.day
        dd2 = (
            30
            if (d2.day == 31 or (_is_last_day_of_feb(d2) and not is_termination))
            else d2.day
        )
        num = 360 * (d2.year - d1.year) + 30 * (d2.month - d1.month) + (dd2 - dd1)
        return _CTX.divide(Decimal(num), D360)

    raise ValueError(f"Unsupported DayCountConvention: {convention}")
