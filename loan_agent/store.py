"""JSON-file storage for tracked loans.

Loan data stays on your machine, outside the repository: by default in
``~/.loan_agent/loans.json``, or wherever ``LOAN_AGENT_DB`` points.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, fields
from datetime import date
from pathlib import Path
from typing import Optional

from .calculations import Loan

DEFAULT_PATH = Path.home() / ".loan_agent" / "loans.json"


def default_path() -> Path:
    env = os.environ.get("LOAN_AGENT_DB")
    return Path(env).expanduser() if env else DEFAULT_PATH


def months_between(start: str, as_of: Optional[str] = None) -> int:
    """Whole monthly payments made from ``start`` through ``as_of`` (default today)."""
    s = date.fromisoformat(start)
    e = date.fromisoformat(as_of) if as_of else date.today()
    months = (e.year - s.year) * 12 + (e.month - s.month)
    if e.day < s.day:
        months -= 1
    return max(months, 0)


class LoanStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else default_path()

    def _read(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        with self.path.open() as f:
            return json.load(f)

    def _write(self, data: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        os.replace(tmp, self.path)

    @staticmethod
    def _key(name: str) -> str:
        return name.strip().lower()

    def list(self) -> list[Loan]:
        return [self._to_loan(d) for d in self._read().values()]

    def get(self, name: str) -> Loan:
        data = self._read()
        key = self._key(name)
        if key not in data:
            known = ", ".join(d["name"] for d in data.values()) or "none"
            raise KeyError(f"No loan named {name!r}. Tracked loans: {known}")
        return self._to_loan(data[key])

    def upsert(self, loan: Loan) -> Loan:
        loan.validate()
        date.fromisoformat(loan.start_date)
        data = self._read()
        data[self._key(loan.name)] = asdict(loan)
        self._write(data)
        return loan

    def update(self, name: str, changes: dict) -> Loan:
        loan = self.get(name)
        allowed = {f.name for f in fields(Loan)} - {"name"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unknown fields: {', '.join(sorted(unknown))}")
        current = asdict(loan)
        current.update(changes)
        return self.upsert(self._to_loan(current))

    def delete(self, name: str) -> None:
        data = self._read()
        key = self._key(name)
        if key not in data:
            raise KeyError(f"No loan named {name!r}")
        del data[key]
        self._write(data)

    @staticmethod
    def _to_loan(d: dict) -> Loan:
        known = {f.name for f in fields(Loan)}
        return Loan(**{k: v for k, v in d.items() if k in known})
