"""Claude-powered assistant for commercial real estate loans and refinances.

Run:  python -m loan_agent            (interactive chat)
      python -m loan_agent "question"  (one question, then exit)

Credentials: run `ant auth login`, or set ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import sys
from datetime import date
from typing import Optional

import anthropic

from .tools import TOOL_SCHEMAS, LoanTools

MODEL = "claude-opus-5-5"
MAX_TOOL_ROUNDS = 25

SYSTEM_PROMPT = """You are a loan and refinance analyst for a commercial real estate owner.
You track their current loans and answer questions about payments, balances, balloons,
maturities, coverage ratios and refinance options.

Use the tools for every number. Never do loan math in your head: payments, balances,
penalties, DSCR, LTV and refinance savings all come from tool results.

When the user describes a loan, save it with add_loan. Convert percentages to decimals
(6.75% -> 0.0675) and years to months. If a required term is missing (amount, rate,
amortization, term, start date), ask for it rather than guessing. Commercial loans often
amortize longer than their term; if the user gives only one, ask whether there is a balloon.

When you present a refinance analysis, lead with the recommendation and the two or three
numbers that drive it (monthly savings, breakeven, net savings over the comparison period,
cash needed at closing). Point out prepayment penalties, a falling DSCR, or a higher balloon.
Show dollar amounts rounded to the dollar and rates to two decimals.

You are not a lender or a financial adviser. Say so when the user is about to act on a
number, and note when results depend on estimates such as property value or NOI."""


def _system() -> str:
    return f"{SYSTEM_PROMPT}\n\nToday's date is {date.today().isoformat()}."


class LoanAgent:
    def __init__(self, tools: Optional[LoanTools] = None, client: Optional[anthropic.Anthropic] = None):
        self.tools = tools or LoanTools()
        self.client = client or anthropic.Anthropic()
        self.messages: list[dict] = []
        self.system = _system()

    def ask(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})
        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=self.system,
                tools=TOOL_SCHEMAS,
                messages=self.messages,
                thinking={"type": "adaptive"},
                output_config={"effort": "high"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            # Keep the full content (thinking blocks included) so the history stays valid.
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "The request was declined. Try rephrasing the question."
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason != "tool_use":
                text_out = "".join(b.text for b in response.content if b.type == "text")
                if response.stop_reason == "max_tokens":
                    text_out += "\n\n[Response was cut off at the length limit.]"
                return text_out

            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                output, is_error = self.tools.run(block.name, block.input)
                results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": output, "is_error": is_error}
                )
            self.messages.append({"role": "user", "content": results})

        return "Stopped after too many tool calls in one turn. Try a narrower question."


def main(argv: Optional[list[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    agent = LoanAgent()
    try:
        if argv:
            print(agent.ask(" ".join(argv)))
            return 0
        print("Loan agent. Describe a loan, ask about payments, or try a refinance. Ctrl-D to quit.")
        while True:
            try:
                text = input("\n> ").strip()
            except EOFError:
                print()
                return 0
            if text:
                print("\n" + agent.ask(text))
    except anthropic.AuthenticationError:
        print("No valid Claude credentials. Run `ant auth login` or set ANTHROPIC_API_KEY.", file=sys.stderr)
        return 1
    except anthropic.RateLimitError:
        print("Rate limited by the API. Wait a moment and try again.", file=sys.stderr)
        return 1
    except anthropic.APIStatusError as e:
        print(f"API error {e.status_code}: {e.message}", file=sys.stderr)
        return 1
    except anthropic.APIConnectionError:
        print("Could not reach the Claude API. Check your connection.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
