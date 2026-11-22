"""Read-only query functions for internal chat and meeting minutes (requirements.md section 8.2; CH2, CH3, CH7; project.md D34).

Plain Python, no MCP dependency, so they can be unit tested directly. server.py wraps each function as an MCP tool.

Same envelope as the other sources:
    {"source_id", "location", "as_of", "count", "truncated", "rows", "warnings"}  on success
    {"source_id", "error": {"code", "message"}}                                   on failure

A separate server from `emails` so internal talk and supplier-facing mail stay distinguishable. Chat threads and minutes are JSON
files in data/chat/. As with the emails, the server returns the raw text and adds only what code can find with certainty: the
dates written in it (ISO, with the sentence and what was assumed), quantities with the unit as written (never converted), vague
time phrases, cue words (hedging, correction, condition, hold status), and, for minutes, the action items and whether each has
an owner. These locate and flag; whether a quantity is a count, a hold or a delivery, and whether a request was ever agreed, is
the reader's call.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from mrc.mcp_servers.textmeta import cue_words, mentioned_dates, mentioned_quantities, vague_phrases

REPO_ROOT = Path(__file__).resolve().parents[4]
CHAT_DIR = Path(os.environ.get("MRC_CHAT_DIR", REPO_ROOT / "data/chat"))
CONFIG_PATH = REPO_ROOT / "configs/world.yaml"

SOURCE_ID = "chat_notes"
MAX_ROWS = 100
SNIPPET_CHARS = 240
SEARCH_MODE_ENV = "MRC_DOC_SEARCH"  # the same switch as doc_store and emails: "keyword" (default) or "hybrid"

_HOLD = re.compile(r"\b(hold|on hold|held|quarantine\w*|rejected|blocked|cleared|released|release|retest\w*|re-test\w*)\b", re.I)
_ACTION = re.compile(r"^\s*-\s*Action:\s*(.*?)\s*(?:\(owner:\s*(.*?)\))?\s*$", re.I)


def _as_of() -> str:
    return str(yaml.safe_load(CONFIG_PATH.read_text())["as_of"])


def _error(code: str, message: str) -> dict[str, Any]:
    return {"source_id": SOURCE_ID, "error": {"code": code, "message": message}}


def _ok(location: str, rows: list[dict[str, Any]], warnings: list[str], truncated: bool = False) -> dict[str, Any]:
    if not rows:
        return _error("empty", f"no rows for {location}")
    return {"source_id": SOURCE_ID, "location": location, "as_of": _as_of(), "count": len(rows),
            "truncated": truncated, "rows": rows, "warnings": warnings}


def _threads() -> list[dict[str, Any]]:
    out = []
    for path in sorted(CHAT_DIR.glob("CHT-T*.json")):
        t = json.loads(path.read_text(encoding="utf-8"))
        t["messages"].sort(key=lambda m: m["sent_at"])
        out.append(t)
    return out


def _minutes() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(CHAT_DIR.glob("MIN-*.json"))]


def _cues(text: str) -> dict[str, list[str]]:
    cues = cue_words(text)
    hold = sorted({m.group(0).lower() for m in _HOLD.finditer(text)})
    return {**cues, **({"hold_status": hold} if hold else {})}


def _message_row(t: dict[str, Any], m: dict[str, Any]) -> dict[str, Any]:
    sent = datetime.fromisoformat(m["sent_at"]).date()
    return {"message_id": m["message_id"], "thread_id": t["thread_id"], "channel": t["channel"], "sent_at": m["sent_at"],
            "author": m["author"], "role": m["role"], "text": m["text"], "mentioned_dates": mentioned_dates(m["text"], sent),
            "mentioned_quantities": mentioned_quantities(m["text"]), "vague_time_phrases": vague_phrases(m["text"]),
            "cues": _cues(m["text"])}


def _action_items(body: str) -> list[dict[str, Any]]:
    items = []
    for line in body.splitlines():
        m = _ACTION.match(line)
        if m:
            items.append({"text": m.group(1), "owner": m.group(2), "has_owner": bool(m.group(2))})
    return items


def _minutes_row(m: dict[str, Any]) -> dict[str, Any]:
    held = date.fromisoformat(m["meeting_date"])
    return {"minutes_id": m["minutes_id"], "title": m["title"], "meeting_date": m["meeting_date"], "attendees": m["attendees"],
            "body": m["body"], "mentioned_dates": mentioned_dates(m["body"], held),
            "mentioned_quantities": mentioned_quantities(m["body"]), "cues": _cues(m["body"]), "action_items": _action_items(m["body"])}


# ---- tools --------------------------------------------------------------------------------------

def get_chat_thread(thread_id: str) -> dict[str, Any]:
    for t in _threads():
        if t["thread_id"].lower() == thread_id.strip().lower():
            rows = [_message_row(t, m) for m in t["messages"]]
            warnings = ["messages are in send order; a conversation may stop without a decision, read to the end",
                        "quantities are returned with the unit as written, not converted"]
            if any(a for r in rows for d in r["mentioned_dates"] for a in d["assumed"]):
                warnings.append("dates written without a year, or as day/month, were read with the assumptions listed per date")
            return _ok(f"thread:{t['thread_id']}", rows, warnings)
    return _error("not_found", f"no chat thread '{thread_id}'")


def get_meeting_minutes(minutes_id: str | None = None) -> dict[str, Any]:
    if minutes_id is None:
        rows = [{"minutes_id": m["minutes_id"], "title": m["title"], "meeting_date": m["meeting_date"],
                 "attendees": len(m["attendees"])} for m in sorted(_minutes(), key=lambda m: m["meeting_date"], reverse=True)]
        return _ok("minutes:all", rows, ["pass a minutes_id to read one set in full"])
    for m in _minutes():
        if m["minutes_id"].lower() == minutes_id.strip().lower():
            row = _minutes_row(m)
            warnings = ["an action item with no owner is flagged has_owner=false; nobody is recorded as responsible"] \
                if any(not a["has_owner"] for a in row["action_items"]) else []
            return _ok(f"minutes:{m['minutes_id']}", [row], warnings)
    return _error("not_found", f"no minutes '{minutes_id}'")


def _index_entries(chan: str | None = None) -> tuple[list[tuple[str, dict[str, Any], dict[str, Any] | None]], list[str]]:
    """The chat messages (of one channel, or all, plus the minutes when all) and the text each is indexed by."""
    entries: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
    for t in _threads():
        if chan is None or t["channel"].lower().lstrip("#") == chan:
            entries += [("chat", t, m) for m in t["messages"]]
    if chan is None:
        entries += [("minutes", m, None) for m in _minutes()]
    texts = [f"{t['channel']} {m['author']}: {m['text']}" if kind == "chat" else f"{t['title']} {t['meeting_date']}: {t['body']}"
             for kind, t, m in entries]
    return entries, texts


def index_texts() -> list[str]:
    """Every text the hybrid search indexes, for warming the embedding cache."""
    return _index_entries()[1]


def search_mode() -> str:
    return "hybrid" if os.environ.get(SEARCH_MODE_ENV, "keyword").lower() == "hybrid" else "keyword"


def search_chat(query: str, channel: str | None = None) -> dict[str, Any]:
    """Search chat messages and meeting minutes: keyword (ranked by how many query words an item holds) or, with
    MRC_DOC_SEARCH=hybrid, BM25 plus vector search. Optionally only one channel (minutes are then left out)."""
    terms = [x for x in re.findall(r"\w+", query.lower()) if len(x) > 1]
    if not terms:
        return _error("empty", "query has no searchable words")
    chan = channel.lower().lstrip("#") if channel else None
    entries, texts = _index_entries(chan)
    if not entries:
        return _error("not_found", f"no channel '{channel}'")
    scored: list[tuple[float, int, dict[str, Any]]] = []
    if search_mode() == "hybrid":
        from mrc.retrieval.hybrid import HybridIndex

        for hit in HybridIndex(texts).search(query, k=10):
            scored.append((hit.score, hit.index, {"ranked_by": {"bm25": hit.bm25_rank, "vector": hit.vector_rank}}))
    else:
        for i, text in enumerate(texts):
            n = sum(1 for x in terms if x in text.lower())
            if n:
                scored.append((n, i, {}))
        scored.sort(key=lambda s: (-s[0], s[1]))
    rows = []
    for score, i, extra in scored[:MAX_ROWS]:
        kind, t, m = entries[i]
        base = ({"kind": "chat", "id": m["message_id"], "thread_id": t["thread_id"], "channel": t["channel"], "at": m["sent_at"],
                 "author": m["author"], "message_number": next(n for n, x in enumerate(t["messages"], start=1) if x["message_id"] == m["message_id"]),
                 "thread_message_count": len(t["messages"]), "snippet": " ".join(m["text"].split())[:SNIPPET_CHARS]} if kind == "chat" else
                {"kind": "minutes", "id": t["minutes_id"], "title": t["title"], "at": t["meeting_date"],
                 "snippet": " ".join(t["body"].split())[:SNIPPET_CHARS]})
        rows.append({**base, "score": round(score, 4) if isinstance(score, float) else score, **extra})
    return _ok(f"search~'{query}'", rows, ["snippets only; use get_chat_thread or get_meeting_minutes for the full text; a chat message may be followed by later ones "
                                  "in its thread (message_number of thread_message_count) that change its meaning"], len(scored) > MAX_ROWS)
