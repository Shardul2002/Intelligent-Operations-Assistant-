"""What code can find with certainty in informal text: dates written the way people write them, vague time phrases, quantities
with their written unit, and cue words. Shared by the emails and chat_notes servers (project.md D33, D34).

These locate and flag; they do not judge. Whether a date is a promise, a hope, an offer or history, and whether a quantity is
a count, a hold or a delivery, is the reader's call (the rulebook ranks firm over hedged, latest over earlier).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_WEEK = r"(?:(w/c|w/e|week of|week ending|week commencing)\s+)?"
_PATTERNS = [  # (kind of writing, regex): the order matters only for overlapping spans, handled by `taken`
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("day_month", re.compile(rf"{_WEEK}\b{_DAY}\s+{_MONTH}\b", re.I)),
    ("month_day", re.compile(rf"{_WEEK}\b{_MONTH}\s+{_DAY}\b", re.I)),
    ("slash", re.compile(r"\b(\d{1,2})/(\d{1,2})\b")),
]
_WEEKDAYS = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat|sun)(?:day)?"
_VAGUE = re.compile(
    rf"\b(?:by|on|until|before|next|this)\s+{_WEEKDAYS}\b|\b(?:next|this)\s+(?:week|month)\b|\bend of (?:the )?(?:week|month)\b|"
    rf"\bmid[- ]\w+\b|\basap\b|\bsoon\b|\btomorrow\b|\bshortly\b|\bin a few days\b|\bwill revert\b", re.I)
_CUES = {
    "hedging": re.compile(r"\b(should|hopefully|tentative(?:ly)?|approx(?:imately)?|about|expect(?:ed)?|likely|probably|"
                          r"may|might|aim(?:ing)?|try(?:ing)?|will confirm|will advise|pending)\b", re.I),
    "correction": re.compile(r"\b(disregard|correction|corrected|revised|apolog\w+|ignore our earlier|ignore my earlier|"
                             r"no longer|instead|cancel(?:led)?|supersede\w*)\b", re.I),
    "condition": re.compile(r"\b(if|only if|unless|subject to|provided|once|otherwise|conditional)\b", re.I),
}


# ---- what code can find in a message -------------------------------------------------------------

def _year_for(month: int, day: int, sent: date) -> date | None:
    """The date written, with the year inferred from the day it was sent: this year, or the nearest year if that is far off."""
    try:
        d = date(sent.year, month, day)
    except ValueError:
        return None
    if d < sent - timedelta(days=180):
        d = date(sent.year + 1, month, day)
    elif d > sent + timedelta(days=185):
        d = date(sent.year - 1, month, day)
    return d


def _sentence(text: str, start: int, end: int) -> str:
    left = max(text.rfind(".", 0, start), text.rfind("\n", 0, start), text.rfind("!", 0, start), text.rfind("?", 0, start))
    right_candidates = [i for i in (text.find(c, end) for c in ".\n!?") if i != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return " ".join(text[left + 1:right + 1].split())


_PO_RE = re.compile(r"\bP\.?O\.?[\s\-]*(\d{4})\b", re.I)


def po_numbers(text: str) -> set[str]:
    """Purchase order numbers written in a text as PO 4001, PO-4001, P.O. 4001 or PO4001: {'4001'}."""
    return set(_PO_RE.findall(text))


def mentioned_dates(text: str, sent: date) -> list[dict[str, Any]]:
    """Dates written in `text`, as ISO, in the order they appear. Lines starting with '>' are quoted earlier mail."""
    found, offset = [], 0
    for line in text.splitlines(keepends=True):
        quoted = line.lstrip().startswith(">")
        body = line.lstrip().lstrip(">").strip() if quoted else line
        taken: list[tuple[int, int]] = []
        for kind, rx in _PATTERNS:
            for m in rx.finditer(body):
                if any(m.start() < e and s < m.end() for s, e in taken):
                    continue
                g, assumption, marker = m.groups(), [], None
                if kind == "iso":
                    d = date(int(g[0]), int(g[1]), int(g[2]))
                elif kind == "slash":
                    a, b = int(g[0]), int(g[1])
                    d = _year_for(b, a, sent)
                    if a <= 12 and b <= 12 and a != b:
                        assumption.append(f"{m.group(0)} read as day/month")
                elif kind == "day_month":
                    marker, day, mon = g[0], int(g[1]), _MONTHS[g[2][:3].lower()]
                    d = _year_for(mon, day, sent)
                else:
                    marker, mon, day = g[0], _MONTHS[g[1][:3].lower()], int(g[2])
                    d = _year_for(mon, day, sent)
                if d is None:
                    continue
                if kind != "iso":
                    assumption.append(f"year taken as {d.year} from the send date")
                taken.append((m.start(), m.end()))
                found.append((offset + m.start(), {
                    "date": d.isoformat(), "text": m.group(0), "kind": (marker or "date").replace(" ", "_").lower() if marker else "date",
                    "in_quote": quoted, "sentence": _sentence(body, m.start(), m.end()), "assumed": assumption}))
        offset += len(line)
    return [item for _, item in sorted(found, key=lambda p: p[0])]


def vague_phrases(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        quoted = line.lstrip().startswith(">")
        body = line.lstrip().lstrip(">").strip() if quoted else line
        out += [{"text": m.group(0), "in_quote": quoted, "sentence": _sentence(body, m.start(), m.end())} for m in _VAGUE.finditer(body)]
    return out


def cue_words(text: str) -> dict[str, list[str]]:
    own = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    return {k: sorted({m.group(0).lower() for m in rx.finditer(own)}) for k, rx in _CUES.items() if rx.search(own)}


_UNITS = r"(kgs?|mt|tonnes?|tons?|pcs?|nos\.?|units?|sheets?|sht|mtrs?|meters?|metres?|km|boxes|box|m)"
_QTY = re.compile(rf"(?<![\w.\-/])(~|approx\.?\s*|about\s*)?(\d[\d,]*(?:\.\d+)?)\s*{_UNITS}(?![\w])", re.I)


def mentioned_quantities(text: str) -> list[dict[str, Any]]:
    """Numbers written with a unit ("250 pcs", "1.2 MT", "~40 nos"), as written: the unit is NOT converted or normalised
    (that is the calculator's job) and nothing says what the quantity is (a count, a hold, a delivery)."""
    out = []
    for line in text.splitlines():
        quoted = line.lstrip().startswith(">")
        body = line.lstrip().lstrip(">").strip() if quoted else line
        for m in _QTY.finditer(body):
            out.append({"value": float(m.group(2).replace(",", "")), "unit_written": m.group(3), "text": m.group(0).strip(),
                        "approximate": bool(m.group(1)), "in_quote": quoted, "sentence": _sentence(body, m.start(), m.end())})
    return out
