"""Agent tools: JSON schemas for Claude plus the functions that run them."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Callable, Optional

from . import calculations as calc
from .calculations import Loan
from .store import LoanStore, months_between

_AS_OF = {
    "type": "string",
    "description": "Date to measure from, YYYY-MM-DD. Defaults to today.",
}

_LOAN_FIELDS = {
    "name": {"type": "string", "description": "Unique short name for the loan, e.g. 'Main St retail'."},
    "original_principal": {"type": "number", "description": "Original loan amount in dollars."},
    "annual_rate": {"type": "number", "description": "Annual interest rate as a decimal, e.g. 0.0675 for 6.75%."},
    "amortization_months": {"type": "integer", "description": "Amortization period in months, e.g. 300 for 25 years."},
    "term_months": {"type": "integer", "description": "Loan term to maturity in months, e.g. 120 for 10 years."},
    "start_date": {"type": "string", "description": "Loan start date (first accrual month), YYYY-MM-DD."},
    "interest_only_months": {"type": "integer", "description": "Initial interest-only months. Default 0."},
    "lender": {"type": "string"},
    "property_name": {"type": "string"},
    "property_value": {"type": "number", "description": "Current estimated property value in dollars."},
    "annual_noi": {"type": "number", "description": "Property's annual net operating income in dollars."},
    "prepayment_schedule": {
        "type": "array",
        "items": {"type": "number"},
        "description": "Prepayment penalty by loan year as decimals of the balance, e.g. [0.05,0.04,0.03,0.02,0.01].",
    },
    "notes": {"type": "string"},
}

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "add_loan",
        "description": "Start tracking a loan, or replace one with the same name.",
        "input_schema": {
            "type": "object",
            "properties": _LOAN_FIELDS,
            "required": ["name", "original_principal", "annual_rate", "amortization_months", "term_months", "start_date"],
        },
    },
    {
        "name": "update_loan",
        "description": "Change fields on a tracked loan, e.g. a new property value, NOI or rate.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Name of the loan to change."},
                "changes": {
                    "type": "object",
                    "properties": {k: v for k, v in _LOAN_FIELDS.items() if k != "name"},
                    "description": "Fields to set.",
                },
            },
            "required": ["name", "changes"],
        },
    },
    {
        "name": "remove_loan",
        "description": "Stop tracking a loan (for example after it was paid off or refinanced). Only call when the user asks.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "list_loans",
        "description": "List every tracked loan with its stored terms.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "loan_status",
        "description": "Current payment, balance, balloon, maturity, prepayment penalty, DSCR, LTV and debt yield for one loan.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "as_of": _AS_OF},
            "required": ["name"],
        },
    },
    {
        "name": "portfolio_summary",
        "description": "Totals across all tracked loans: balances, monthly debt service, weighted average rate, upcoming maturities.",
        "input_schema": {"type": "object", "properties": {"as_of": _AS_OF}},
    },
    {
        "name": "amortization_schedule",
        "description": "Yearly amortization summary for a loan (interest, principal, ending balance per loan year).",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "refinance_scenario",
        "description": (
            "Compare keeping a tracked loan against refinancing it into new terms: new payment, monthly savings, "
            "breakeven, prepayment penalty, interest and net savings over the comparison period, new DSCR and LTV."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Tracked loan to refinance."},
                "new_rate": {"type": "number", "description": "New annual rate as a decimal."},
                "new_amortization_months": {"type": "integer"},
                "new_term_months": {"type": "integer"},
                "closing_costs": {"type": "number", "description": "Lender, legal, appraisal and other costs in dollars."},
                "cash_out": {"type": "number", "description": "Extra cash taken out at closing in dollars."},
                "roll_costs_into_loan": {"type": "boolean", "description": "Finance the costs and penalty instead of paying cash."},
                "new_interest_only_months": {"type": "integer"},
                "as_of": _AS_OF,
            },
            "required": ["name", "new_rate", "new_amortization_months", "new_term_months"],
        },
    },
    {
        "name": "compare_refinance_offers",
        "description": "Run refinance_scenario for several lender offers on the same loan and rank them by net savings.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "offers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string"},
                            "new_rate": {"type": "number"},
                            "new_amortization_months": {"type": "integer"},
                            "new_term_months": {"type": "integer"},
                            "closing_costs": {"type": "number"},
                            "cash_out": {"type": "number"},
                            "roll_costs_into_loan": {"type": "boolean"},
                            "new_interest_only_months": {"type": "integer"},
                        },
                        "required": ["label", "new_rate", "new_amortization_months", "new_term_months"],
                    },
                },
                "as_of": _AS_OF,
            },
            "required": ["name", "offers"],
        },
    },
    {
        "name": "max_loan_amount",
        "description": (
            "Largest loan a lender would size given LTV, DSCR and/or debt-yield limits. "
            "Pass a tracked loan's name to use its property value and NOI, or give them directly."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "property_value": {"type": "number"},
                "annual_noi": {"type": "number"},
                "annual_rate": {"type": "number"},
                "amortization_months": {"type": "integer"},
                "max_ltv": {"type": "number", "description": "e.g. 0.65"},
                "min_dscr": {"type": "number", "description": "e.g. 1.25"},
                "min_debt_yield": {"type": "number", "description": "e.g. 0.09"},
            },
            "required": ["annual_rate", "amortization_months"],
        },
    },
    {
        "name": "payment_calculator",
        "description": "Monthly payment, balloon and total interest for hypothetical terms, without saving a loan.",
        "input_schema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number"},
                "annual_rate": {"type": "number"},
                "amortization_months": {"type": "integer"},
                "term_months": {"type": "integer"},
                "interest_only_months": {"type": "integer"},
            },
            "required": ["principal", "annual_rate", "amortization_months"],
        },
    },
]


def _r(x: Any) -> Any:
    """Round floats for readable tool output."""
    if isinstance(x, float):
        return round(x, 4) if abs(x) < 10 else round(x, 2)
    if isinstance(x, dict):
        return {k: _r(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_r(v) for v in x]
    return x


def _add_months(iso: str, months: int) -> str:
    from datetime import date

    d = date.fromisoformat(iso)
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, 1).isoformat()[:7]


class LoanTools:
    def __init__(self, store: Optional[LoanStore] = None):
        self.store = store or LoanStore()
        self._handlers: dict[str, Callable[..., Any]] = {
            "add_loan": self.add_loan,
            "update_loan": self.update_loan,
            "remove_loan": self.remove_loan,
            "list_loans": self.list_loans,
            "loan_status": self.loan_status,
            "portfolio_summary": self.portfolio_summary,
            "amortization_schedule": self.amortization_schedule,
            "refinance_scenario": self.refinance_scenario,
            "compare_refinance_offers": self.compare_refinance_offers,
            "max_loan_amount": self.max_loan_amount,
            "payment_calculator": self.payment_calculator,
        }

    def run(self, name: str, args: dict) -> tuple[str, bool]:
        """Run a tool. Returns (JSON text, is_error)."""
        handler = self._handlers.get(name)
        if handler is None:
            return json.dumps({"error": f"Unknown tool {name}"}), True
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool input must be an object"}), True
        try:
            return json.dumps(_r(handler(**args))), False
        except (KeyError, ValueError, TypeError) as e:
            msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
            return json.dumps({"error": msg}), True

    # --- loan records -------------------------------------------------------

    def add_loan(self, **fields) -> dict:
        loan = self.store.upsert(Loan(**fields))
        return {"saved": asdict(loan)}

    def update_loan(self, name: str, changes: dict) -> dict:
        return {"saved": asdict(self.store.update(name, changes))}

    def remove_loan(self, name: str) -> dict:
        self.store.delete(name)
        return {"removed": name}

    def list_loans(self) -> dict:
        return {"loans": [asdict(l) for l in self.store.list()]}

    # --- analysis -----------------------------------------------------------

    def _status(self, loan: Loan, as_of: Optional[str]) -> dict:
        elapsed = min(months_between(loan.start_date, as_of), loan.term_months)
        bal = calc.balance_after(loan, elapsed)
        matured = elapsed >= loan.term_months
        payment = 0.0 if matured else calc.current_payment(loan, elapsed)
        out = {
            "name": loan.name,
            "lender": loan.lender,
            "property": loan.property_name,
            "months_elapsed": elapsed,
            "months_remaining": loan.term_months - elapsed,
            "maturity": _add_months(loan.start_date, loan.term_months),
            "in_interest_only_period": elapsed < loan.interest_only_months,
            "monthly_payment": payment,
            "annual_debt_service": payment * 12,
            "current_balance": bal,
            "balloon_at_maturity": calc.balloon_balance(loan),
            "prepayment_penalty_today": calc.prepayment_penalty(loan, elapsed, bal),
            "annual_rate": loan.annual_rate,
        }
        if loan.interest_only_months and elapsed < loan.interest_only_months:
            out["payment_after_interest_only"] = calc.amortizing_payment(
                loan.original_principal, loan.annual_rate, loan.amortization_months
            )
        if loan.annual_noi and payment:
            out["dscr"] = calc.dscr(loan.annual_noi, payment * 12)
            out["debt_yield"] = calc.debt_yield(loan.annual_noi, bal)
        if loan.property_value:
            out["ltv"] = calc.ltv(bal, loan.property_value)
            out["equity"] = loan.property_value - bal
        if matured:
            out["warning"] = "Loan is at or past maturity."
        return out

    def loan_status(self, name: str, as_of: Optional[str] = None) -> dict:
        return self._status(self.store.get(name), as_of)

    def portfolio_summary(self, as_of: Optional[str] = None) -> dict:
        statuses = [self._status(l, as_of) for l in self.store.list()]
        total_bal = sum(s["current_balance"] for s in statuses)
        wavg = sum(s["annual_rate"] * s["current_balance"] for s in statuses) / total_bal if total_bal else None
        return {
            "loan_count": len(statuses),
            "total_balance": total_bal,
            "total_monthly_payment": sum(s["monthly_payment"] for s in statuses),
            "weighted_average_rate": wavg,
            "maturities": sorted(
                ({"name": s["name"], "maturity": s["maturity"], "balloon": s["balloon_at_maturity"]} for s in statuses),
                key=lambda x: x["maturity"],
            ),
            "loans": statuses,
        }

    def amortization_schedule(self, name: str) -> dict:
        loan = self.store.get(name)
        rows = calc.schedule(loan)
        years = []
        for i in range(0, len(rows), 12):
            chunk = rows[i : i + 12]
            years.append(
                {
                    "loan_year": i // 12 + 1,
                    "payments": sum(r.payment for r in chunk),
                    "interest": sum(r.interest for r in chunk),
                    "principal": sum(r.principal for r in chunk),
                    "ending_balance": chunk[-1].balance,
                }
            )
        return {"name": loan.name, "years": years, "balloon": rows[-1].balance}

    def refinance_scenario(self, name: str, as_of: Optional[str] = None, **terms) -> dict:
        loan = self.store.get(name)
        elapsed = months_between(loan.start_date, as_of)
        return {"loan": loan.name, **calc.refinance_scenario(loan, elapsed, **terms)}

    def compare_refinance_offers(self, name: str, offers: list[dict], as_of: Optional[str] = None) -> dict:
        if not offers:
            raise ValueError("Give at least one offer")
        loan = self.store.get(name)
        elapsed = months_between(loan.start_date, as_of)
        results = []
        for offer in offers:
            offer = dict(offer)
            label = offer.pop("label")
            results.append({"label": label, **calc.refinance_scenario(loan, elapsed, **offer)})
        results.sort(key=lambda r: r["net_savings_over_horizon"], reverse=True)
        return {
            "loan": loan.name,
            "ranked_by": "net_savings_over_horizon",
            "note": "Offers with different terms are compared over different horizons; check horizon_months.",
            "offers": results,
        }

    def max_loan_amount(
        self,
        annual_rate: float,
        amortization_months: int,
        name: Optional[str] = None,
        property_value: Optional[float] = None,
        annual_noi: Optional[float] = None,
        max_ltv: Optional[float] = None,
        min_dscr: Optional[float] = None,
        min_debt_yield: Optional[float] = None,
    ) -> dict:
        if name:
            loan = self.store.get(name)
            property_value = property_value if property_value is not None else loan.property_value
            annual_noi = annual_noi if annual_noi is not None else loan.annual_noi
        return calc.max_loan_amount(
            property_value, annual_noi, annual_rate, amortization_months, max_ltv, min_dscr, min_debt_yield
        )

    def payment_calculator(
        self,
        principal: float,
        annual_rate: float,
        amortization_months: int,
        term_months: Optional[int] = None,
        interest_only_months: int = 0,
    ) -> dict:
        loan = Loan(
            name="hypothetical",
            original_principal=principal,
            annual_rate=annual_rate,
            amortization_months=amortization_months,
            term_months=term_months or amortization_months,
            start_date="2000-01-01",
            interest_only_months=interest_only_months,
        )
        rows = calc.schedule(loan)
        out = {
            "amortizing_payment": calc.amortizing_payment(principal, annual_rate, amortization_months),
            "total_interest_over_term": sum(r.interest for r in rows),
            "balloon_at_maturity": rows[-1].balance,
        }
        if interest_only_months:
            out["interest_only_payment"] = calc.interest_only_payment(principal, annual_rate)
        return out
