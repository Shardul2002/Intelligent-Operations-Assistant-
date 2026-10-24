"""Metrics computed from a trace's events - never stored in the trace, so the numbers cannot disagree with it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_events(path: Path | str) -> list[dict[str, Any]]:
    """Read a trace file. A half-written last line (process killed mid-write) is skipped, not fatal."""
    events = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def compute(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-stage and total counts. status is 'incomplete' if the file has no trace_end (crash or still running)."""
    stages: dict[str, dict[str, Any]] = {}
    totals = dict(llm_calls=0, llm_retries=0, tool_calls=0, tool_errors=0, repeated_tool_calls=0, replans=0,
                  repairs=0, errors=0, prompt_tokens=0, completion_tokens=0)
    seen_calls: set[tuple[str, str, str]] = set()
    status, duration, last_t = "incomplete", None, 0.0

    def stage_row(e: dict[str, Any]) -> dict[str, Any] | None:
        if e.get("stage") is None:
            return None
        key = f"{e['stage']}.{e['attempt']}"
        return stages.setdefault(key, dict(
            span=key, name=e["stage"], attempt=e["attempt"], summary=None, decision=None, reason=None,
            duration_s=None, complete=False, llm_calls=0, llm_retries=0, tool_calls=0, tool_errors=0, errors=0,
            prompt_tokens=0, completion_tokens=0, started_at_s=e["t_s"]))

    for e in events:
        last_t = e.get("t_s", last_t)
        row, kind = stage_row(e), e["event"]
        if kind == "trace_end":
            status, duration = e["status"], e["duration_s"]
        elif kind == "stage_end" and row:
            row.update(summary=e["summary"], decision=e["decision"], reason=e.get("reason"),
                       duration_s=e["duration_s"], complete=True)
        elif kind == "llm_call":
            totals["llm_calls"] += 1
            totals["prompt_tokens"] += e["prompt_tokens"]
            totals["completion_tokens"] += e["completion_tokens"]
            if row:
                row["llm_calls"] += 1
                row["prompt_tokens"] += e["prompt_tokens"]
                row["completion_tokens"] += e["completion_tokens"]
        elif kind == "llm_retry":
            totals["llm_retries"] += 1
            if row:
                row["llm_retries"] += 1
        elif kind == "tool_call":
            totals["tool_calls"] += 1
            key3 = (e["server"], e["tool"], json.dumps(e["args"], sort_keys=True))
            totals["repeated_tool_calls"] += key3 in seen_calls
            seen_calls.add(key3)
            if not e["ok"]:
                totals["tool_errors"] += 1
            if row:
                row["tool_calls"] += 1
                row["tool_errors"] += not e["ok"]
        elif kind == "replan":
            totals["replans"] += 1
        elif kind == "repair":
            totals["repairs"] += 1
        elif kind == "error":
            totals["errors"] += 1
            if row:
                row["errors"] += 1

    start = next((e for e in events if e["event"] == "trace_start"), {})
    return {
        "trace_id": start.get("trace_id") or (events[0].get("trace_id") if events else None),
        "question": start.get("question"), "system": start.get("system"), "scenario": start.get("scenario"),
        "model": start.get("model"), "status": status,
        "duration_s": duration if duration is not None else last_t,
        "stages": list(stages.values()), "totals": totals,
    }
