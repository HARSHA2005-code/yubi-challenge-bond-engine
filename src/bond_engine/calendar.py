"""Holiday calendars, date arithmetic, and business-day adjustment rules."""

from __future__ import annotations

import calendar as std_cal
from datetime import date, timedelta
from functools import lru_cache
from typing import FrozenSet, Iterable, Optional

from bond_engine.types import BusinessDayConvention


def is_end_of_month(d: date) -> bool:
    return d.day == std_cal.monthrange(d.year, d.month)[1]


def add_months(anchor: date, months: int, preserve_eom: bool = True) -> date:
    """Shift an anchor date by an integer number of months, preserving EOM if flagged."""
    total_months = (anchor.year * 12 + (anchor.month - 1)) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    last_day = std_cal.monthrange(year, month)[1]
    if preserve_eom and is_end_of_month(anchor):
        day = last_day
    else:
        day = min(anchor.day, last_day)
    return date(year, month, day)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    first_wd, days_in_month = std_cal.monthrange(year, month)
    if n > 0:
        offset = (weekday - first_wd) % 7
        day = 1 + offset + (n - 1) * 7
        return date(year, month, day)
    # last weekday of month (n == -1)
    last_date = date(year, month, days_in_month)
    back = (last_date.weekday() - weekday) % 7
    return last_date - timedelta(days=back)


def _observed_us_fixed(year: int, month: int, day: int) -> date:
    d = date(year, month, day)
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


@lru_cache(maxsize=64)
def _us_ny_holidays_for_year(year: int) -> FrozenSet[date]:
    return frozenset(
        {
            _observed_us_fixed(year, 1, 1),  # New Year's Day
            _nth_weekday_of_month(year, 1, 0, 3),  # MLK Jr. Day
            _nth_weekday_of_month(year, 2, 0, 3),  # Presidents' Day
            _nth_weekday_of_month(year, 5, 0, -1),  # Memorial Day
            _observed_us_fixed(year, 6, 19),  # Juneteenth
            _observed_us_fixed(year, 7, 4),  # Independence Day
            _nth_weekday_of_month(year, 9, 0, 1),  # Labor Day
            _nth_weekday_of_month(year, 10, 0, 2),  # Columbus Day
            _observed_us_fixed(year, 11, 11),  # Veterans Day
            _nth_weekday_of_month(year, 11, 3, 4),  # Thanksgiving
            _observed_us_fixed(year, 12, 25),  # Christmas Day
        }
    )


@lru_cache(maxsize=64)
def _in_mumbai_holidays_for_year(year: int) -> FrozenSet[date]:
    # Fixed national & Mumbai market holidays (floating lunar/festival dates can be passed via custom_holidays)
    return frozenset(
        {
            date(year, 1, 26),  # Republic Day
            date(year, 5, 1),  # Maharashtra Day
            date(year, 8, 15),  # Independence Day
            date(year, 10, 2),  # Gandhi Jayanti
            date(year, 12, 25),  # Christmas
        }
    )


@lru_cache(maxsize=64)
def _target_holidays_for_year(year: int) -> FrozenSet[date]:
    return frozenset(
        {
            date(year, 1, 1),
            date(year, 5, 1),
            date(year, 12, 25),
            date(year, 12, 26),
        }
    )


class HolidayCalendar:
    """Deterministic business-day calendar with built-in financial centers and custom holidays."""

    def __init__(
        self,
        name: str = "NONE",
        weekends: FrozenSet[int] = frozenset({5, 6}),
        custom_holidays: Optional[Iterable[date]] = None,
    ) -> None:
        self.name = name.upper()
        self.weekends = weekends if self.name != "NONE" else frozenset()
        self.custom_holidays: FrozenSet[date] = (
            frozenset(custom_holidays) if custom_holidays is not None else frozenset()
        )

    def is_holiday(self, d: date) -> bool:
        if d in self.custom_holidays:
            return True
        if self.name == "US_NY":
            return d in _us_ny_holidays_for_year(d.year)
        if self.name == "IN_MUMBAI":
            return d in _in_mumbai_holidays_for_year(d.year)
        if self.name == "TARGET":
            return d in _target_holidays_for_year(d.year)
        return False

    def is_business_day(self, d: date) -> bool:
        if self.name == "NONE" and not self.custom_holidays:
            return True
        return d.weekday() not in self.weekends and not self.is_holiday(d)

    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention == BusinessDayConvention.UNADJUSTED:
            return d
        if convention == BusinessDayConvention.FOLLOWING:
            cur = d
            while not self.is_business_day(cur):
                cur += timedelta(days=1)
            return cur
        if convention == BusinessDayConvention.PRECEDING:
            cur = d
            while not self.is_business_day(cur):
                cur -= timedelta(days=1)
            return cur
        if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
            adj = self.adjust(d, BusinessDayConvention.FOLLOWING)
            if adj.month != d.month:
                return self.adjust(d, BusinessDayConvention.PRECEDING)
            return adj
        if convention == BusinessDayConvention.MODIFIED_PRECEDING:
            adj = self.adjust(d, BusinessDayConvention.PRECEDING)
            if adj.month != d.month:
                return self.adjust(d, BusinessDayConvention.FOLLOWING)
            return adj
        raise ValueError(f"Unsupported BusinessDayConvention: {convention}")

    def shift_business_days(self, d: date, n: int) -> date:
        if n == 0:
            return d
        step = 1 if n > 0 else -1
        remaining = abs(n)
        cur = d
        while remaining > 0:
            cur += timedelta(days=step)
            if self.is_business_day(cur):
                remaining -= 1
        return cur


@lru_cache(maxsize=32)
def get_calendar(name: str) -> HolidayCalendar:
    return HolidayCalendar(name=name)
