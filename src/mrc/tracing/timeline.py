"""Human-readable timeline of a trace: one line per stage and per call, indented to show nesting.

Plain ASCII markers ([retry], [error]) so the Windows console cannot garble them. render() is a pure
function of the events, so it also works on a trace from a crashed run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mrc.tracing.metrics import compute, load_events

WIDTH = 118
MARKERS = {"llm_retry": "[retry] ", "error": "[error] ", "replan": "[replan] ", "repair": "[repair] "}


def _cut(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _detail(event: dict[str, Any], indent: str) -> list[str]:
    if "detail" not in event:
        return []
    body = json.dumps(event["detail"], indent=2, ensure_ascii=False, default=str)
    return [f"{indent}| {ln}" for ln in body.splitlines()]


def render(events: list[dict[str, Any]], *, full: bool = False, width: int = WIDTH) -> str:
    """full=True also prints each event's 'detail' (messages, tool results, stage outputs) under its line."""
    m = compute(events)
    out = [f"trace {m['trace_id']}   [{m['status']}]",
           f"question: {_cut(m['question'] or '', width - 10)}",
           f"system: {m['system']}   scenario: {m['scenario']}   model: {m['model']}", ""]

    by_stage: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for e in events:
        if e.get("stage") is None:
            continue
        key = f"{e['stage']}.{e['attempt']}"
        if key not in by_stage:
            by_stage[key] = []
            order.append(key)
        by_stage[key].append(e)

    rows = {r["span"]: r for r in m["stages"]}
    for key in order:
        r = rows[key]
        evs = by_stage[key]
        start = next(e for e in evs if e["event"] == "stage_start")
        if r["complete"]:
            text = f"{r['summary']}  ({r['duration_s']:.1f}s)  decision: {r['decision']}"
            if r["reason"]:
                text += f" - {r['reason']}"
        else:
            text = "[incomplete] no stage_end: the run crashed or is still going"
        out.append(f"{start['t_s']:>6.1f}s  {key:<20} {_cut(text, width - 30)}")
        for e in evs:
            if e["event"] in ("stage_start", "stage_end"):
                if full:
                    out += _detail(e, " " * 10)
                continue
            label = (e["span"] or e["event"]).removeprefix(key + ".")
            line = f"{MARKERS.get(e['event'], '')}{e['summary']}"
            out.append(f"{e['t_s']:>6.1f}s    {label:<18} {_cut(line, width - 32)}")
            if full:
                out += _detail(e, " " * 12)

    loose = [e for e in events if e.get("stage") is None and e["event"] not in ("trace_start", "trace_end")]
    if loose:
        out += ["", "outside any stage:"]
        for e in loose:
            out.append(f"{e['t_s']:>6.1f}s    {MARKERS.get(e['event'], '')}{_cut(e['summary'], width - 20)}")
            if full:
                out += _detail(e, " " * 12)

    t = m["totals"]
    out += ["", f"TOTAL {m['duration_s']:.1f}s | stages {len(m['stages'])} | llm calls {t['llm_calls']} | "
                f"llm retries {t['llm_retries']} | tool calls {t['tool_calls']} ({t['tool_errors']} errors, "
                f"{t['repeated_tool_calls']} repeated) | replans {t['replans']} | repairs {t['repairs']} | "
                f"tokens {t['prompt_tokens']:,} in / {t['completion_tokens']:,} out"]
    return "\n".join(out) + "\n"


def render_stage(events: list[dict[str, Any]], name: str) -> str:
    """What a stage received and produced, in full: its input, output, decision and reason, per attempt."""
    out = []
    for e in events:
        if e.get("stage") != name or e["event"] not in ("stage_start", "stage_end"):
            continue
        span = f"{e['stage']}.{e['attempt']}"
        if e["event"] == "stage_start":
            out.append(f"== {span} input ==")
        else:
            out.append(f"== {span} output ==  decision: {e['decision']}" + (f" - {e['reason']}" if e.get("reason") else ""))
            out.append(f"summary: {e['summary']}")
        if "detail" in e:
            out.append(json.dumps(e["detail"], indent=2, ensure_ascii=False, default=str))
        else:
            out.append("(nothing recorded)")
    return "\n".join(out) + "\n" if out else f"no stage named {name!r} in this trace\n"


def write_timeline(trace_path: Path) -> Path:
    """Save the default timeline next to the trace, so a run can be read in any editor."""
    out = trace_path.with_name(trace_path.stem + ".timeline.txt")
    out.write_text(render(load_events(trace_path)), encoding="utf-8")
    return out
