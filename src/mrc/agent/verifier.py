"""Verifier (first check): every number and date in the card's wording must appear in a calculation result, an
Evidence Item or the verdict's own key numbers. Deterministic; catches a figure the model made up or misquoted
(the B2 run that attributed a date to a field that does not exist)."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Iterable

from mrc.agent.models import CalcResult, Computation, EvidenceItem
from mrc.mcp_servers.textmeta import _MONTH, _MONTHS

TOLERANCE = 0.051  # a quoted number may differ from the real one by rounding (113.15 -> 113.2), no more

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ID = re.compile(r"\b[A-Z][A-Za-z]*(?:-[A-Za-z0-9]+)+\b")  # MAT-0200, PRJ-1000, CTR-PRJ-1000, STORE-A, ev_0001-style refs
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
# a date as people write it: "22 Oct", "22nd October 2026", "November 24, 2026"
_WRITTEN = re.compile(rf"\b(?:(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}\b(?:,?\s+\d{{4}})?|{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?)", re.I)


def _numbers_in(value: Any) -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, str):
        for m in _NUMBER.finditer(_DATE.sub(" ", value)):
            yield float(m.group().replace(",", ""))
    elif isinstance(value, dict):
        for v in value.values():
            yield from _numbers_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _numbers_in(v)


def _dates_in(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield from _DATE.findall(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _dates_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _dates_in(v)


def allowed(comp: Computation, evidence: list[EvidenceItem], calcs: list[CalcResult]) -> tuple[set[float], set[str]]:
    """The numbers and dates the wording may use."""
    sources: list[Any] = [[(k.value, k.text, k.label) for k in comp.key_numbers], comp.facts]
    sources += [c.result for c in calcs]
    sources += [(e.value, e.as_of, e.detail) for e in evidence if e.attribute != "contract_clause"]
    nums = {n for s in sources for n in _numbers_in(s)}
    dates = {d for s in sources for d in _dates_in(s)}
    return nums, dates


def states(text: str, value: Any) -> bool:
    """Whether `text` states `value`: a number within rounding of it, a date written as it is, or the string itself."""
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        stripped = _ID.sub(" ", _DATE.sub(" ", text))
        return any(abs(float(m.group().replace(",", "")) - float(value)) <= TOLERANCE for m in _NUMBER.finditer(stripped))
    if isinstance(value, str) and _DATE.fullmatch(value):  # a date is stated in ISO or the way people write it: 24 Nov, Nov 24th
        d = date.fromisoformat(value)
        month = d.strftime("%b")
        full = d.strftime("%B")
        written = (rf"\b(?:{d.day}(?:st|nd|rd|th)?\s+(?:{month}|{full})|(?:{month}|{full})\s+{d.day}(?:st|nd|rd|th)?)\b")
        return value in text or re.search(written, text, re.I) is not None
    return str(value).lower() in text.lower()


# Words that may start or sit in a name phrase without being part of the name. All-capital tokens (ERP, NO, INR, SQL) are skipped too.
_NOT_NAME = {"project", "supplier", "contract", "material", "store", "order", "purchase", "the", "a", "an", "our", "this", "that", "these",
             "those", "if", "use", "do", "not", "and", "or", "for", "with", "in", "on", "at", "by", "to", "of", "verdict", "excel", "erp",
             "assumption", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march",
             "april", "may", "june", "july", "august", "september", "october", "november", "december"}
_NAME = re.compile(r"\b[A-Z][A-Za-z&]*(?:\s+[A-Z][A-Za-z&]*)+\b")


def ungrounded_names(text: str, corpus: str) -> list[str]:
    """Names (two or more capitalised words in a row) that no result, the question or the card's own labels contains. An invented
    supplier ('Apex Components' for 'Apex Cables' and 'Precision Components') is caught because the phrase as a whole must appear;
    a title-case label is only allowed when it is in `corpus`. Words in _NOT_NAME and all-capital tokens do not count as part of a name."""
    haystack, bad = corpus.lower(), []
    for m in _NAME.finditer(text):
        words = [w for w in m.group().split() if w.lower() not in _NOT_NAME and not w.isupper()]
        if words and " ".join(words).lower() not in haystack:
            bad.append(" ".join(words))
    return list(dict.fromkeys(bad))


def unsupported(text: str, nums: set[float], dates: set[str]) -> list[str]:
    """Numbers and dates in `text` that no result supports."""
    bad = [d for d in _DATE.findall(text) if d not in dates]
    known_days = {(int(d[5:7]), int(d[8:10])) for d in dates}

    def supported_written_date(m: re.Match) -> str:  # "22 Oct" is fine when a result holds 2026-10-22; otherwise it stays and is checked
        day = int(m.group(1) or m.group(4))
        month = _MONTHS[(m.group(2) or m.group(3))[:3].lower()]
        return " " if (month, day) in known_days else m.group(0)

    stripped = _ID.sub(" ", _DATE.sub(" ", _WRITTEN.sub(supported_written_date, text)))
    for m in _NUMBER.finditer(stripped):
        n = float(m.group().replace(",", ""))
        if not any(abs(n - a) <= TOLERANCE for a in nums):
            bad.append(m.group())
    return list(dict.fromkeys(bad))
