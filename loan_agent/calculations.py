"""Pure loan math for commercial real estate loans and refinances.

Everything here is deterministic and side-effect free so it can be unit tested
and called from the agent's tools. Rates are annual decimals (0.065 = 6.5%).
Payments are monthly. Commercial loans often amortize over a longer schedule
than their term (e.g. 10-year term on a 25-year amortization), leaving a
balloon at maturity; ``amortization_months`` and ``term_months`` model that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


def monthly_rate(annual_rate: float) -> float:
    return annual_rate / 12.0


def amortizing_payment(principal: float, annual_rate: float, amortization_months: int) -> float:
    """Level monthly principal-and-interest payment."""
    if amortization_months <= 0:
        raise ValueError("amortization_months must be positive")
    if principal <= 0:
        return 0.0
    r = monthly_rate(annual_rate)
    if r == 0:
        return principal / amortization_months
    return principal * r / (1 - (1 + r) ** -amortization_months)


def interest_only_payment(principal: float, annual_rate: float) -> float:
    return principal * monthly_rate(annual_rate)


@dataclass
class Loan:
    """A loan as tracked by the agent."""

    name: str
    original_principal: float
    annual_rate: float
    amortization_months: int
    term_months: int
    start_date: str  # ISO date of first accrual month, YYYY-MM-DD
    interest_only_months: int = 0
    lender: str = ""
    property_name: str = ""
    property_value: Optional[float] = None
    annual_noi: Optional[float] = None
    # Prepayment penalty as a step-down schedule: percent of balance by loan year,
    # e.g. [0.05, 0.04, 0.03, 0.02, 0.01] for a 5-4-3-2-1. Empty means none.
    prepayment_schedule: list[float] = field(default_factory=list)
    notes: str = ""

    def validate(self) -> None:
        if not self.name:
            raise ValueError("name is required")
        if self.original_principal <= 0:
            raise ValueError("original_principal must be positive")
        if self.annual_rate < 0:
            raise ValueError("annual_rate cannot be negative")
        if self.amortization_months <= 0 or self.term_months <= 0:
            raise ValueError("amortization_months and term_months must be positive")
        if self.interest_only_months < 0 or self.interest_only_months > self.term_months:
            raise ValueError("interest_only_months must be between 0 and term_months")


@dataclass
class ScheduleRow:
    month: int
    payment: float
    interest: float
    principal: float
    balance: float


def schedule(loan: Loan, months: Optional[int] = None) -> list[ScheduleRow]:
    """Month-by-month schedule through ``months`` (default: the full term).

    Interest-only months come first; the loan then amortizes over its full
    ``amortization_months`` from the post-IO balance (the usual CRE convention).
    """
    loan.validate()
    n = loan.term_months if months is None else min(months, loan.term_months)
    r = monthly_rate(loan.annual_rate)
    balance = loan.original_principal
    amort_payment = amortizing_payment(balance, loan.annual_rate, loan.amortization_months)
    rows: list[ScheduleRow] = []
    for m in range(1, n + 1):
        interest = balance * r
        if m <= loan.interest_only_months:
            payment = interest
            principal = 0.0
        else:
            payment = min(amort_payment, balance + interest)
            principal = payment - interest
        balance = max(balance - principal, 0.0)
        rows.append(ScheduleRow(m, payment, interest, principal, balance))
    return rows


def current_payment(loan: Loan, months_elapsed: int) -> float:
    """Payment due in the month after ``months_elapsed`` payments."""
    loan.validate()
    if months_elapsed < loan.interest_only_months:
        return interest_only_payment(loan.original_principal, loan.annual_rate)
    return amortizing_payment(loan.original_principal, loan.annual_rate, loan.amortization_months)


def balance_after(loan: Loan, months_elapsed: int) -> float:
    """Outstanding principal after ``months_elapsed`` payments."""
    if months_elapsed <= 0:
        return loan.original_principal
    rows = schedule(loan, months_elapsed)
    return rows[-1].balance


def balloon_balance(loan: Loan) -> float:
    """Principal due at maturity."""
    return balance_after(loan, loan.term_months)


def interest_paid(loan: Loan, from_month: int, to_month: int) -> float:
    """Total interest paid in months from_month..to_month inclusive (1-based)."""
    rows = schedule(loan, to_month)
    return sum(r.interest for r in rows[max(from_month, 1) - 1 : to_month])


def prepayment_penalty(loan: Loan, months_elapsed: int, balance: float) -> float:
    if not loan.prepayment_schedule:
        return 0.0
    year_index = months_elapsed // 12
    if year_index >= len(loan.prepayment_schedule):
        return 0.0
    return balance * loan.prepayment_schedule[year_index]


def dscr(annual_noi: float, annual_debt_service: float) -> Optional[float]:
    if annual_debt_service <= 0:
        return None
    return annual_noi / annual_debt_service


def ltv(balance: float, property_value: float) -> Optional[float]:
    if property_value <= 0:
        return None
    return balance / property_value


def debt_yield(annual_noi: float, balance: float) -> Optional[float]:
    if balance <= 0:
        return None
    return annual_noi / balance


def max_loan_amount(
    property_value: Optional[float],
    annual_noi: Optional[float],
    annual_rate: float,
    amortization_months: int,
    max_ltv: Optional[float] = None,
    min_dscr: Optional[float] = None,
    min_debt_yield: Optional[float] = None,
) -> dict:
    """Largest loan that satisfies each lender constraint given; the binding one wins."""
    limits: dict[str, float] = {}
    if max_ltv is not None and property_value:
        limits["ltv"] = property_value * max_ltv
    if min_dscr is not None and annual_noi:
        max_annual_ds = annual_noi / min_dscr
        payment_per_dollar = amortizing_payment(1.0, annual_rate, amortization_months) * 12
        limits["dscr"] = max_annual_ds / payment_per_dollar
    if min_debt_yield is not None and annual_noi:
        limits["debt_yield"] = annual_noi / min_debt_yield
    if not limits:
        raise ValueError("Give at least one constraint with the data it needs")
    binding = min(limits, key=limits.get)
    return {"max_loan": limits[binding], "binding_constraint": binding, "limits": limits}


def refinance_scenario(
    loan: Loan,
    months_elapsed: int,
    new_rate: float,
    new_amortization_months: int,
    new_term_months: int,
    closing_costs: float = 0.0,
    cash_out: float = 0.0,
    roll_costs_into_loan: bool = False,
    new_interest_only_months: int = 0,
) -> dict:
    """Compare keeping the current loan against refinancing it today.

    The comparison horizon is the shorter of the new term and the current
    loan's remaining term, so both sides are measured over the same months.
    """
    loan.validate()
    if months_elapsed < 0 or months_elapsed >= loan.term_months:
        raise ValueError("months_elapsed must be within the current loan's term")

    payoff = balance_after(loan, months_elapsed)
    penalty = prepayment_penalty(loan, months_elapsed, payoff)
    upfront = closing_costs + penalty
    new_principal = payoff + cash_out + (upfront if roll_costs_into_loan else 0.0)
    out_of_pocket = 0.0 if roll_costs_into_loan else upfront

    new_loan = Loan(
        name=f"{loan.name} (refi)",
        original_principal=new_principal,
        annual_rate=new_rate,
        amortization_months=new_amortization_months,
        term_months=new_term_months,
        start_date=loan.start_date,
        interest_only_months=new_interest_only_months,
        property_value=loan.property_value,
        annual_noi=loan.annual_noi,
    )
    new_loan.validate()

    remaining = loan.term_months - months_elapsed
    horizon = min(remaining, new_term_months)

    old_rows = schedule(loan, months_elapsed + horizon)[months_elapsed:]
    new_rows = schedule(new_loan, horizon)

    old_payment = old_rows[0].payment
    new_payment = new_rows[0].payment
    monthly_savings = old_payment - new_payment

    old_interest = sum(r.interest for r in old_rows)
    new_interest = sum(r.interest for r in new_rows)

    # Net cost over the horizon: payments made, plus balance still owed at the
    # end, plus cash paid at closing, minus cash taken out.
    old_cost = sum(r.payment for r in old_rows) + old_rows[-1].balance
    new_cost = sum(r.payment for r in new_rows) + new_rows[-1].balance + out_of_pocket - cash_out

    breakeven = None
    if monthly_savings > 0 and upfront > 0:
        breakeven = upfront / monthly_savings
    elif upfront == 0 and monthly_savings > 0:
        breakeven = 0.0

    result = {
        "payoff_balance": payoff,
        "prepayment_penalty": penalty,
        "closing_costs": closing_costs,
        "cash_out": cash_out,
        "new_principal": new_principal,
        "cash_due_at_closing": out_of_pocket,
        "current_payment": old_payment,
        "new_payment": new_payment,
        "monthly_savings": monthly_savings,
        "breakeven_months": breakeven,
        "horizon_months": horizon,
        "interest_over_horizon_current": old_interest,
        "interest_over_horizon_new": new_interest,
        "net_savings_over_horizon": old_cost - new_cost,
        "balance_at_horizon_current": old_rows[-1].balance,
        "balance_at_horizon_new": new_rows[-1].balance,
        "new_balloon": balloon_balance(new_loan),
    }
    if loan.annual_noi:
        result["dscr_current"] = dscr(loan.annual_noi, old_payment * 12)
        result["dscr_new"] = dscr(loan.annual_noi, new_payment * 12)
    if loan.property_value:
        result["ltv_new"] = ltv(new_principal, loan.property_value)
    return result
