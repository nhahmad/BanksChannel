import json
from types import SimpleNamespace

import pytest

from loan_agent import calculations as calc
from loan_agent.agent import LoanAgent
from loan_agent.calculations import Loan
from loan_agent.store import LoanStore, months_between
from loan_agent.tools import TOOL_SCHEMAS, LoanTools


def make_loan(**kw):
    base = dict(
        name="Main St",
        original_principal=1_000_000,
        annual_rate=0.06,
        amortization_months=300,
        term_months=120,
        start_date="2022-01-01",
    )
    base.update(kw)
    return Loan(**base)


def closed_form_balance(p, annual_rate, amort, n):
    r = annual_rate / 12
    pmt = calc.amortizing_payment(p, annual_rate, amort)
    return p * (1 + r) ** n - pmt * ((1 + r) ** n - 1) / r


# --- calculations ----------------------------------------------------------


def test_amortizing_payment_known_value():
    assert calc.amortizing_payment(1_000_000, 0.06, 300) == pytest.approx(6443.01, abs=0.01)


def test_zero_rate_payment():
    assert calc.amortizing_payment(120_000, 0.0, 120) == pytest.approx(1000)


def test_balance_matches_closed_form():
    loan = make_loan()
    for n in (1, 12, 60, 120):
        assert calc.balance_after(loan, n) == pytest.approx(closed_form_balance(1_000_000, 0.06, 300, n), rel=1e-9)


def test_fully_amortizing_loan_ends_at_zero():
    loan = make_loan(amortization_months=120, term_months=120)
    assert calc.balloon_balance(loan) == pytest.approx(0, abs=1e-6)


def test_interest_only_period():
    loan = make_loan(interest_only_months=24)
    assert calc.current_payment(loan, 0) == pytest.approx(5000)
    assert calc.balance_after(loan, 24) == pytest.approx(1_000_000)
    assert calc.current_payment(loan, 24) == pytest.approx(6443.01, abs=0.01)
    # After IO, it amortizes like a fresh 300-month loan.
    assert calc.balance_after(loan, 36) == pytest.approx(closed_form_balance(1_000_000, 0.06, 300, 12), rel=1e-9)


def test_prepayment_step_down():
    loan = make_loan(prepayment_schedule=[0.05, 0.04, 0.03])
    assert calc.prepayment_penalty(loan, 0, 100_000) == pytest.approx(5000)
    assert calc.prepayment_penalty(loan, 25, 100_000) == pytest.approx(3000)
    assert calc.prepayment_penalty(loan, 36, 100_000) == 0


def test_ratios():
    assert calc.dscr(125_000, 100_000) == pytest.approx(1.25)
    assert calc.ltv(650_000, 1_000_000) == pytest.approx(0.65)
    assert calc.debt_yield(90_000, 1_000_000) == pytest.approx(0.09)
    assert calc.dscr(1, 0) is None


def test_max_loan_binding_constraint():
    res = calc.max_loan_amount(2_000_000, 150_000, 0.065, 300, max_ltv=0.65, min_dscr=1.25, min_debt_yield=0.09)
    assert res["limits"]["ltv"] == pytest.approx(1_300_000)
    assert res["limits"]["debt_yield"] == pytest.approx(1_666_666.67, abs=1)
    dscr_limit = res["limits"]["dscr"]
    assert calc.amortizing_payment(dscr_limit, 0.065, 300) * 12 * 1.25 == pytest.approx(150_000)
    assert res["binding_constraint"] == min(res["limits"], key=res["limits"].get)


def test_refinance_lower_rate_saves_money():
    loan = make_loan(annual_rate=0.075, annual_noi=120_000, property_value=1_600_000)
    res = calc.refinance_scenario(loan, 36, new_rate=0.06, new_amortization_months=300, new_term_months=84,
                                  closing_costs=15_000)
    assert res["payoff_balance"] == pytest.approx(calc.balance_after(loan, 36))
    assert res["new_principal"] == pytest.approx(res["payoff_balance"])
    assert res["monthly_savings"] > 0
    assert res["breakeven_months"] == pytest.approx(15_000 / res["monthly_savings"])
    assert res["horizon_months"] == 84
    assert res["net_savings_over_horizon"] > 0
    assert res["dscr_new"] > res["dscr_current"]


def test_refinance_rolled_costs_and_cash_out():
    loan = make_loan(prepayment_schedule=[0.03, 0.02, 0.01])
    res = calc.refinance_scenario(loan, 12, new_rate=0.055, new_amortization_months=300, new_term_months=120,
                                  closing_costs=10_000, cash_out=50_000, roll_costs_into_loan=True)
    payoff = calc.balance_after(loan, 12)
    penalty = payoff * 0.02
    assert res["prepayment_penalty"] == pytest.approx(penalty)
    assert res["new_principal"] == pytest.approx(payoff + 50_000 + 10_000 + penalty)
    assert res["cash_due_at_closing"] == 0


def test_same_terms_refi_with_no_costs_is_neutral():
    loan = make_loan()
    res = calc.refinance_scenario(loan, 24, new_rate=0.06, new_amortization_months=276, new_term_months=96)
    assert res["monthly_savings"] == pytest.approx(0, abs=1e-6)
    assert res["net_savings_over_horizon"] == pytest.approx(0, abs=1e-4)


def test_invalid_loan_rejected():
    with pytest.raises(ValueError):
        make_loan(original_principal=-1).validate()
    with pytest.raises(ValueError):
        make_loan(interest_only_months=500).validate()


# --- store -----------------------------------------------------------------


def test_months_between():
    assert months_between("2022-01-15", "2022-01-31") == 0
    assert months_between("2022-01-15", "2022-02-14") == 0
    assert months_between("2022-01-15", "2022-02-15") == 1
    assert months_between("2022-01-01", "2025-01-01") == 36
    assert months_between("2030-01-01", "2025-01-01") == 0


def test_store_round_trip(tmp_path):
    store = LoanStore(tmp_path / "loans.json")
    store.upsert(make_loan())
    assert store.get("main st").original_principal == 1_000_000
    store.update("Main St", {"annual_rate": 0.065})
    assert store.get("Main St").annual_rate == 0.065
    with pytest.raises(ValueError):
        store.update("Main St", {"bogus": 1})
    store.delete("Main St")
    assert store.list() == []
    with pytest.raises(KeyError):
        store.get("Main St")


# --- tools -----------------------------------------------------------------


@pytest.fixture
def tools(tmp_path):
    return LoanTools(LoanStore(tmp_path / "loans.json"))


def call(tools, tool_name, **args):
    out, is_error = tools.run(tool_name, args)
    return json.loads(out), is_error


def test_every_schema_has_a_handler(tools):
    for schema in TOOL_SCHEMAS:
        assert schema["name"] in tools._handlers
        assert schema["input_schema"]["type"] == "object"


def test_tool_flow(tools):
    out, err = call(tools, "add_loan", name="Main St", original_principal=1_000_000, annual_rate=0.06,
                    amortization_months=300, term_months=120, start_date="2022-01-01",
                    annual_noi=110_000, property_value=1_500_000)
    assert not err
    status, err = call(tools, "loan_status", name="Main St", as_of="2025-01-01")
    assert not err
    assert status["months_elapsed"] == 36
    assert status["monthly_payment"] == pytest.approx(6443.01, abs=0.01)
    assert status["maturity"] == "2032-01"
    assert status["dscr"] == pytest.approx(110_000 / (6443.01 * 12), abs=1e-3)

    refi, err = call(tools, "refinance_scenario", name="Main St", new_rate=0.05, new_amortization_months=300,
                     new_term_months=60, closing_costs=12_000, as_of="2025-01-01")
    assert not err and refi["monthly_savings"] > 0

    cmp, err = call(tools, "compare_refinance_offers", name="Main St", as_of="2025-01-01", offers=[
        {"label": "Bank A", "new_rate": 0.055, "new_amortization_months": 300, "new_term_months": 84},
        {"label": "Bank B", "new_rate": 0.05, "new_amortization_months": 300, "new_term_months": 84},
    ])
    assert not err and cmp["offers"][0]["label"] == "Bank B"

    summary, _ = call(tools, "portfolio_summary", as_of="2025-01-01")
    assert summary["loan_count"] == 1

    sched, _ = call(tools, "amortization_schedule", name="Main St")
    assert len(sched["years"]) == 10


def test_tool_errors_are_reported(tools):
    out, err = call(tools, "loan_status", name="Nope")
    assert err and "No loan named" in out["error"]
    out, err = call(tools, "add_loan", name="Bad")
    assert err
    out, err = tools.run("not_a_tool", {})
    assert err


# --- agent loop (no network) ----------------------------------------------


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def test_agent_runs_tools_then_answers(tools):
    tools.run("add_loan", dict(name="Main St", original_principal=1_000_000, annual_rate=0.06,
                               amortization_months=300, term_months=120, start_date="2022-01-01"))
    tool_use = SimpleNamespace(type="tool_use", id="t1", name="loan_status", input={"name": "Main St"})
    first = SimpleNamespace(stop_reason="tool_use", content=[tool_use])
    final = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Payment is $6,443.")])
    client = FakeClient([first, final])
    agent = LoanAgent(tools=tools, client=client)

    assert agent.ask("What's my payment on Main St?") == "Payment is $6,443."
    result_msg = client.calls[1]["messages"][2]
    assert result_msg["role"] == "user"
    assert result_msg["content"][0]["tool_use_id"] == "t1"
    assert result_msg["content"][0]["is_error"] is False
    assert client.calls[0]["model"] == "claude-opus-5-5"
