# Loan and refinance agent

A Claude-powered assistant that tracks your current commercial real estate loans
and answers questions about payments, balances, balloons, coverage ratios and
refinance options. All loan math is done in plain Python (`calculations.py`);
Claude decides which calculations to run and explains the results.

## Setup

```bash
pip install -r loan_agent/requirements.txt
ant auth login        # or set ANTHROPIC_API_KEY
python -m loan_agent  # interactive chat
python -m loan_agent "What's my total monthly debt service?"
```

Loan data is saved to `~/.loan_agent/loans.json` (override with `LOAN_AGENT_DB`).
It is never written inside the repository.

## What it can do

| Tool | Purpose |
|---|---|
| `add_loan`, `update_loan`, `remove_loan`, `list_loans` | Track loans: amount, rate, amortization, term, start date, interest-only months, lender, property value, NOI, prepayment step-down |
| `loan_status` | Current payment, balance, balloon, maturity, prepayment penalty, DSCR, LTV, debt yield |
| `portfolio_summary` | Totals, weighted average rate, upcoming maturities |
| `amortization_schedule` | Yearly interest, principal and ending balance |
| `refinance_scenario` | Keep vs. refinance: new payment, savings, breakeven, penalty, net savings, new DSCR/LTV, cash-out and rolled-in costs |
| `compare_refinance_offers` | Rank several lender offers |
| `max_loan_amount` | Sizing under LTV, DSCR and debt-yield limits |
| `payment_calculator` | Hypothetical terms without saving a loan |

## Conventions

- Monthly payments, rates as annual decimals, 30/360-style monthly interest.
- Interest-only months come first; the loan then amortizes over its full amortization period.
- Refinance comparisons run over the shorter of the new term and the current loan's remaining term.
- Results are estimates for planning, not lender quotes.

## Tests

```bash
python -m pytest tests
```
