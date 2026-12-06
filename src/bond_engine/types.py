"""Core immutable domain types and term-sheet specifications."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional, Sequence, Tuple


class DayCountConvention(str, Enum):
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT_ISDA"
    ACT_ACT_ICMA = "ACT/ACT_ICMA"
    THIRTY_360_US = "30/360_US"
    THIRTY_E_360 = "30E/360"
    THIRTY_E_360_ISDA = "30E/360_ISDA"


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"
    MODIFIED_PRECEDING = "MODIFIED_PRECEDING"


class StubConvention(str, Enum):
    NONE = "NONE"
    SHORT_FIRST = "SHORT_FIRST"
    LONG_FIRST = "LONG_FIRST"
    SHORT_LAST = "SHORT_LAST"
    LONG_LAST = "LONG_LAST"


class CouponType(str, Enum):
    FIXED = "FIXED"
    ZERO = "ZERO"
    STEP_UP = "STEP_UP"
    FLOATING = "FLOATING"


class AmortizationType(str, Enum):
    BULLET = "BULLET"
    LINEAR = "LINEAR"
    CUSTOM = "CUSTOM"


class CompoundingConvention(str, Enum):
    PERIODIC = "PERIODIC"
    ANNUAL = "ANNUAL"
    SEMI_ANNUAL = "SEMI_ANNUAL"
    QUARTERLY = "QUARTERLY"
    MONTHLY = "MONTHLY"
    CONTINUOUS = "CONTINUOUS"


class DiscountingConvention(str, Enum):
    STREET = "STREET"
    EXACT_DAYCOUNT = "EXACT_DAYCOUNT"


@dataclass(frozen=True)
class StepCoupon:
    effective_date: date
    annual_rate: Decimal


@dataclass(frozen=True)
class FloatingRateSpec:
    index_name: str
    spread_bps: Decimal
    cap_rate: Optional[Decimal] = None
    floor_rate: Optional[Decimal] = None
    fixing_override: Optional[Decimal] = None


@dataclass(frozen=True)
class CallPutOption:
    exercise_date: date
    strike_price_pct: Decimal  # e.g., Decimal("100.0") means 100% of remaining par
    option_type: str = "CALL"  # "CALL" or "PUT"


@dataclass(frozen=True)
class AmortizationSlice:
    payment_date: date
    principal_pct: Decimal  # percentage of original face value, sum must equal 100


@dataclass(frozen=True)
class TermSheet:
    """Canonical fixed-income security term sheet."""

    bond_id: str
    issue_date: date
    maturity_date: date
    face_value: Decimal = Decimal("100")
    coupon_rate: Decimal = Decimal("0.075")  # annual decimal e.g. 0.075 = 7.5%
    frequency: int = 2  # payments per year: 1, 2, 4, 12, or 0 for ZERO
    coupon_type: CouponType = CouponType.FIXED
    day_count: DayCountConvention = DayCountConvention.ACT_ACT_ICMA
    payment_bdc: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    accrual_bdc: BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    calendar: str = "NONE"
    stub: StubConvention = StubConvention.SHORT_FIRST
    end_of_month: bool = True
    dated_date: Optional[date] = None
    first_coupon_date: Optional[date] = None
    penultimate_coupon_date: Optional[date] = None
    amortization_type: AmortizationType = AmortizationType.BULLET
    amortization_schedule: Tuple[AmortizationSlice, ...] = ()
    step_coupons: Tuple[StepCoupon, ...] = ()
    floating_spec: Optional[FloatingRateSpec] = None
    options: Tuple[CallPutOption, ...] = ()
    ex_dividend_days: int = 0
    currency: str = "INR"
    compounding: CompoundingConvention = CompoundingConvention.PERIODIC
    discounting: DiscountingConvention = DiscountingConvention.STREET

    def effective_dated_date(self) -> date:
        return self.dated_date if self.dated_date is not None else self.issue_date


@dataclass(frozen=True)
class CashFlow:
    period_index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    day_count_fraction: Decimal
    coupon_rate: Decimal
    notional_before: Decimal
    coupon_amount: Decimal
    principal_amount: Decimal
    total_amount: Decimal
    is_stub: bool = False


@dataclass(frozen=True)
class MarketQuote:
    """Calibration instrument quote for yield curve construction."""

    instrument_type: str  # "DEPOSIT" or "PAR_BOND"
    maturity_years: Decimal
    rate: Decimal
    frequency: int = 2
    day_count: DayCountConvention = DayCountConvention.ACT_365F


@dataclass(frozen=True)
class PricingResult:
    bond_id: str
    settlement_date: date
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    ytm: Optional[Decimal]
    z_spread_bps: Optional[Decimal]
    macaulay_duration: Decimal
    modified_duration: Decimal
    effective_duration: Optional[Decimal]
    dv01: Decimal
    convexity: Decimal
    ytw: Optional[Decimal] = None
    workout_date: Optional[date] = None
    oas_price: Optional[Decimal] = None
    key_rate_durations: Tuple[Tuple[str, Decimal], ...] = ()
    remaining_cash_flows: int = 0


@dataclass(frozen=True)
class DemandBid:
    investor_id: str
    limit_price: Decimal
    quantity: Decimal


@dataclass(frozen=True)
class DemandPoint:
    price: Decimal
    ytm: Optional[Decimal]
    spread_bps: Optional[Decimal]
    demand_quantity: Decimal
    point_elasticity: Decimal
    fill_ratio: Decimal


@dataclass(frozen=True)
class ClearingResult:
    bond_id: str
    issue_size: Decimal
    clearing_price: Decimal
    clearing_ytm: Optional[Decimal]
    clearing_spread_bps: Optional[Decimal]
    total_demand_at_clearing: Decimal
    oversubscription_ratio: Decimal
    elasticity_at_clearing: Decimal
    yield_elasticity_at_clearing: Optional[Decimal]
    proceeds: Decimal
    allocations: Tuple[Tuple[str, Decimal], ...] = ()
    sensitivity_ladder: Tuple[DemandPoint, ...] = ()
