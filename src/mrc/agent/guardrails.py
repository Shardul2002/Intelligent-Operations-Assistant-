"""Guardrails: checks that are the same for every question (docs/design/b4-pipeline.md). Pure functions and small
holders, no LLM and no I/O. They never decide anything about the data - they check that what the agent hands in traces
to evidence, to a calculation, or to a signal it was shown.

- calculation inputs: every number or date passed to a supply_calc tool appears in an earlier tool result, an earlier
  calculation, the question or the as-of date. A sum typed in by the model is not in any of them, so it is rejected.
- the answer: every key number cites results, and its value appears in them; every detected signal is disclosed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from mrc.agent.models import Signal, Submission
from mrc.agent.verifier import TOLERANCE, _dates_in, _numbers_in


MAX_TEXT = 40  # characters: a key number's text is a figure with its unit, not a sentence or a result object


def _structured(payload: str) -> Any:
    try:
        return json.loads(payload)
    except (TypeError, ValueError):
        return payload


@dataclass
class Provenance:
    """Every number and date the agent has been shown, by the result it appeared in (call_N or calc_N)."""

    numbers: dict[str, set[float]] = field(default_factory=dict)
    dates: dict[str, set[str]] = field(default_factory=dict)

    def add(self, ref: str, content: Any) -> None:
        content = _structured(content) if isinstance(content, str) else content
        self.numbers[ref] = set(_numbers_in(content))
        self.dates[ref] = set(_dates_in(content))

    def known_numbers(self) -> set[float]:
        return set().union(*self.numbers.values()) if self.numbers else set()

    def known_dates(self) -> set[str]:
        return set().union(*self.dates.values()) if self.dates else set()


def _near(n: float, pool: Iterable[float]) -> bool:
    return any(abs(n - a) <= TOLERANCE for a in pool)


def check_calc_args(args: dict[str, Any], seen: Provenance, context: str) -> list[str]:
    """Numbers and dates in a calculation's inputs that no earlier result (nor the question) contains.
    `context` is text the agent was given outright (the question and the as-of date)."""
    nums = seen.known_numbers() | set(_numbers_in(context))
    dates = seen.known_dates() | set(_dates_in(context))
    problems = []
    for d in dict.fromkeys(_dates_in(args)):
        if d not in dates:
            problems.append(f"date {d}{_named(args, d, _dates_in)} appears in no tool result")
    for n in dict.fromkeys(_numbers_in(args)):
        if not _near(n, nums):
            problems.append(f"number {n:g}{_named(args, n, _numbers_in)} appears in no tool result")
    return problems


def _named(args: dict[str, Any], target: Any, extract) -> str:
    """' (in `daily_rate`)': the argument a refused value was passed in, so the agent knows which input to fix."""
    names = [k for k, v in args.items() if target in set(extract(v))]
    return f" (in `{'`, `'.join(names)}`)" if names else ""


class SignalBook:
    """Gives each detected signal a stable id (sig_1, ...) so the agent can disclose it by id. A signal that grows as
    more evidence arrives (e.g. more stale rows from one source) keeps its id."""

    def __init__(self) -> None:
        self._ids: dict[tuple[str, str], str] = {}
        self.current: dict[str, Signal] = {}
        self._shown: set[str] = set()

    def update(self, signals: list[Signal]) -> list[tuple[str, Signal]]:
        """Take the latest detection; return the (id, signal) pairs not shown to the agent before."""
        self.current = {}
        fresh = []
        for s in signals:
            sid = self._ids.setdefault((s.kind, s.key), f"sig_{len(self._ids) + 1}")
            self.current[sid] = s
            if sid not in self._shown:
                self._shown.add(sid)
                fresh.append((sid, s))
        return fresh


def check_answer(sub: Submission, seen: Provenance, signals: dict[str, Signal]) -> list[str]:
    """Why a submission is not acceptable yet; an empty list means it is."""
    problems = []
    marked = [k.label for k in sub.key_numbers if k.headline]
    if len(marked) > 1:
        problems.append(f"{len(marked)} key numbers are marked headline ({', '.join(marked)}); mark only the one that answers the question")
    if sub.verdict == "N/A" and not marked:
        problems.append('a quantity answer must mark the key number that IS the answer with "headline": true')
    for k in sub.key_numbers:
        if len(k.text) > MAX_TEXT or any(c in k.text for c in '{}[]"'):
            problems.append(f"key number '{k.label}': text must be the figure as a person would say it (for example "
                            f"'113.2 days' or 'INR 480,000'), not a data structure or a sentence")
        if not k.refs:
            problems.append(f"key number '{k.label}' cites nothing: refs must name the call_N / calc_N result it came from")
            continue
        unknown = [r for r in k.refs if r not in seen.numbers]
        if unknown:
            problems.append(f"key number '{k.label}' cites {', '.join(unknown)}, which do not exist; "
                            f"the results so far are: {', '.join(sorted(seen.numbers)) or 'none'}")
            continue
        if isinstance(k.value, (int, float)) and not isinstance(k.value, bool):
            pool = set().union(*(seen.numbers[r] for r in k.refs))
            if not _near(float(k.value), pool):
                problems.append(f"key number '{k.label}' = {k.value:g} is not in {', '.join(k.refs)}; "
                                "a derived figure must come from a supply_calc result, not from your own arithmetic")
    disclosed = {d.signal_id for d in sub.disclosed}
    for sid in disclosed - set(signals):
        problems.append(f"disclosed {sid}, which is not a detected signal")
    for sid, s in signals.items():
        if sid not in disclosed:
            problems.append(f"{sid} [{s.kind}] is not disclosed: {s.summary}")
    for d in sub.disclosed:
        if not d.handling.strip():
            problems.append(f"disclosure of {d.signal_id} says nothing about how it was handled")
    return problems
