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

from mrc.agent.models import CalcResult, Signal, Submission
from mrc.agent.verifier import TOLERANCE, _dates_in, _numbers_in, ungrounded_names, unsupported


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
    texts: dict[str, str] = field(default_factory=dict)  # the words of each result (and the question), for the name check

    def add(self, ref: str, content: Any) -> None:
        raw = content if isinstance(content, str) else json.dumps(content, default=str)
        content = _structured(content) if isinstance(content, str) else content
        self.numbers[ref] = set(_numbers_in(content))
        self.dates[ref] = set(_dates_in(content))
        self.texts[ref] = raw

    def to_dict(self) -> dict[str, Any]:
        return {"numbers": {k: sorted(v) for k, v in self.numbers.items()}, "dates": {k: sorted(v) for k, v in self.dates.items()},
                "texts": dict(self.texts)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Provenance":
        return cls(numbers={k: set(v) for k, v in d["numbers"].items()}, dates={k: set(v) for k, v in d["dates"].items()}, texts=dict(d["texts"]))

    def add_text(self, ref: str, text: str) -> None:
        """Text the agent was given outright (the question): usable for the name check, but not a result anything can cite."""
        self.texts[ref] = text

    def corpus(self) -> str:
        return " ".join(self.texts.values())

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
        if not _near(abs(n), nums):  # a minus sign ("7 days early" is -7) is the caller's, the magnitude must be traceable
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

    def to_dict(self) -> dict[str, Any]:
        return {"ids": [[kind, key, sid] for (kind, key), sid in self._ids.items()],
                "current": {sid: s.model_dump() for sid, s in self.current.items()}, "shown": sorted(self._shown)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SignalBook":
        book = cls()
        book._ids = {(kind, key): sid for kind, key, sid in d["ids"]}
        book.current = {sid: Signal(**s) for sid, s in d["current"].items()}
        book._shown = set(d["shown"])
        return book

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


def _check_what_if(sub: Submission, seen: Provenance) -> list[str]:
    """A what-if changes inputs in calculations only. Its inputs are what the user wrote; its delta is traced to results or to the user."""
    w = sub.what_if
    if w is None:
        return []
    problems = []
    said = " ".join(v for k, v in seen.texts.items() if k == "question" or k.startswith("user_"))
    nums, dates = set(_numbers_in(said)), set(_dates_in(said))
    unknown = [r for r in w.refs if r not in seen.numbers]
    if not w.refs or unknown:
        problems.append("what_if must cite the calculation results that give the difference" + (f"; {', '.join(unknown)} do not exist" if unknown else ""))
    for r in w.refs:
        nums |= seen.numbers.get(r, set())
        dates |= seen.dates.get(r, set())
    if not w.changed_inputs:
        problems.append("what_if must list the inputs it changed (they are assumptions from the user's message, not data)")
    bad = unsupported(" ".join([w.hypothesis, w.delta, *w.changed_inputs]), nums, dates)
    if bad:
        problems.append(f"what_if states {', '.join(bad)}, which are neither in the user's message nor in the results it cites")
    return problems


CAPS_AT_MEDIUM = ("source_disagreement", "supplier_date_differs", "stale_record", "old_count")  # rulebook: HIGH needs fresh, agreeing sources


def _check_actions(sub: Submission, seen: Provenance, calcs: list[CalcResult], can_gather: bool = False) -> list[str]:
    """An action is shown only if a cited evaluate_option result of its kind says feasible; its figures and dates trace to what it cites."""
    problems = []
    evaluated = {c.id: c for c in calcs if c.tool == "evaluate_option"}
    for a in sub.actions:
        label = f"action '{a.summary[:50]}'"
        unknown = [r for r in a.refs if r not in seen.numbers]
        if not a.refs or unknown:
            problems.append(f"{label} must cite the evaluate_option result (calc_N) that says it is feasible"
                            + (f"; {', '.join(unknown)} do not exist" if unknown else ""))
            continue
        cited = [evaluated[r] for r in a.refs if r in evaluated]
        if not cited:
            problems.append(f"{label} cites no evaluate_option result: evaluate it, then cite that result")
            continue
        verdicts = [c for c in cited if c.result.get("kind") == a.kind]
        if not any(c.result.get("feasible") for c in verdicts):
            problems.append(f"{label} is not feasible according to the result it cites (or that result is for another kind of action): "
                            "never recommend an action the evaluation says is infeasible")
            continue
        nums = set().union(*(seen.numbers[r] for r in a.refs))
        dates = set().union(*(seen.dates[r] for r in a.refs))
        bad = unsupported(" ".join(filter(None, [a.summary, a.effect])), nums, dates)
        if bad:
            problems.append(f"{label} states {', '.join(bad)}, which the results it cites do not contain")
        if a.act_by and a.act_by not in dates:
            problems.append(f"{label} gives the date to act by as {a.act_by}, which the results it cites do not contain")
    if sub.do_nothing is not None:
        refs = [r for r in sub.do_nothing.refs if r in seen.numbers]
        bad = unsupported(sub.do_nothing.summary, set().union(*(seen.numbers[r] for r in refs)) if refs else set(),
                          set().union(*(seen.dates[r] for r in refs)) if refs else set())
        if not sub.do_nothing.refs or bad:
            problems.append("do_nothing must cite the result its exposure comes from" + (f"; {', '.join(bad)} is not in it" if bad else ""))
    elif sub.actions:
        problems.append("when you recommend actions, also say what doing nothing costs (do_nothing, citing the exposure calculation)")
    if sub.verdict in ("NO", "AT RISK") and not sub.actions:
        if can_gather and not evaluated:
            problems.append("the verdict is NO or AT RISK and no option was evaluated: reply with the insufficient form asking for the options "
                            "(an expedite of an open order, approved substitutes, a reorder from an approved supplier) to be evaluated; do not escalate yet")
        elif len((sub.escalation or "").split()) < 4:
            problems.append("the verdict is NO or AT RISK: list the feasible actions, or say in escalation, in a sentence, why none is feasible "
                            "and who should decide")
    return problems


def check_answer(sub: Submission, seen: Provenance, signals: dict[str, Signal], calcs: list[CalcResult] | None = None,
                 can_gather: bool = False) -> list[str]:
    """Why a submission is not acceptable yet; an empty list means it is."""
    problems = _check_actions(sub, seen, calcs or [], can_gather) + _check_what_if(sub, seen)
    prose = [*sub.assumptions, *sub.not_verified, *(a.summary for a in sub.actions), *(a.effect or "" for a in sub.actions),
             sub.do_nothing.summary if sub.do_nothing else ""]
    ghosts = ungrounded_names(" . ".join(prose), seen.corpus())
    if ghosts:
        problems.append(f"{', '.join(ghosts)} appear in no result or in the question; use the names the results give")
    capped = sorted({s.kind for s in signals.values() if s.kind in CAPS_AT_MEDIUM})
    if sub.confidence == "HIGH" and capped:
        problems.append(f"confidence HIGH needs fresh sources that agree, but these were detected: {', '.join(capped)}; "
                        "the rulebook allows MEDIUM at most")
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
