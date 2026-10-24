"""Append-only trace writer. One Tracer per query; pass it into every stage.

    with Tracer(out_dir, question=q, system="b4", scenario=card_id, as_of="2026-10-19") as tracer:
        with tracer.stage("planner", attempt=1) as stage:
            ...                                           # llm_call / llm_retry / tool_call events land here
            stage.done("Planned 5 steps", detail={"plan": plan})

Every event is written and flushed as it happens, so a crash or timeout still leaves a readable file.
Events are tagged with the current stage and attempt automatically (contextvars), including inside
parallel asyncio workers.

Span names are human-readable: a stage is "planner.1" (name.attempt); its children are
"planner.1.llm_2" and "planner.1.tool_3". 'parent' names the enclosing stage span.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from mrc.tracing.events import EVENTS, SCHEMA_VERSION

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT_DIR = REPO_ROOT / "results/traces"
SUMMARY_WIDTH = 100  # long summaries are cut; the full text stays in 'detail'


def _short(text: Any, width: int = SUMMARY_WIDTH) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= width else s[: width - 3] + "..."


def _git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                             text=True, timeout=10, check=True)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def describe_result(result: str) -> tuple[str, bool]:
    """One-line description of a tool result, and whether it was a success."""
    try:
        data = json.loads(result)
    except (ValueError, TypeError):
        return f"{len(str(result))} chars", True
    if isinstance(data, dict) and "error" in data:
        err = data["error"]
        code = err.get("code", "error") if isinstance(err, dict) else "error"
        if code == "empty":  # a valid query with no rows (e.g. no reservations) is an answer, not a failure
            return "empty (no rows)", True
        return f"ERROR {code}", False
    if isinstance(data, dict) and "count" in data:
        return f"{data['count']} rows", True
    if isinstance(data, dict) and "result" in data:
        return "result ok", True
    return f"{len(result)} chars", True


@dataclass
class _Stage:
    tracer: "Tracer"
    name: str
    attempt: int
    started: float = field(default_factory=time.perf_counter)
    llm_n: int = 0
    tool_n: int = 0
    messages_seen: int = 0
    summary: str | None = None
    decision: str = "continue"
    reason: str | None = None
    detail: Any = None

    @property
    def span(self) -> str:
        return f"{self.name}.{self.attempt}"


class StageHandle:
    """Returned by Tracer.stage(); call done() to record the stage's outcome."""

    def __init__(self, state: _Stage) -> None:
        self._state = state

    def done(self, summary: str, *, decision: str = "continue", reason: str | None = None,
             detail: Any = None) -> None:
        """summary: one plain sentence. decision: continue | replan | clarify | abstain | ... (free words).
        detail: the stage's full output (e.g. the whole plan)."""
        s = self._state
        s.summary, s.decision, s.reason, s.detail = summary, decision, reason, detail


_CURRENT: ContextVar[_Stage | None] = ContextVar("mrc_trace_stage", default=None)


class Tracer:
    def __init__(
        self, out_dir: Path | str = DEFAULT_OUT_DIR, *, question: str, system: str, scenario: str | None = None,
        as_of: str | None = None, model: str | None = None, prompt_versions: dict[str, str] | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self._start_wall = datetime.now().astimezone()
        self._start = time.perf_counter()
        self._lock = threading.Lock()
        self._seq = 0
        self._loose_llm_n = 0  # llm/tool counters for events emitted outside any stage
        self._loose_tool_n = 0
        self._loose_messages_seen = 0
        self._ended = False
        self._meta = dict(question=question, system=system, scenario=scenario, as_of=as_of, model=model,
                          prompt_versions=prompt_versions or {}, config=config or {})

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        base = f"{self._start_wall:%Y-%m-%d_%H%M}_{scenario or 'adhoc'}_{system}"
        self.trace_id, n = base, 2
        while (out_dir / f"{self.trace_id}.jsonl").exists():  # never overwrite an earlier run
            self.trace_id, n = f"{base}_{n}", n + 1
        self.path = out_dir / f"{self.trace_id}.jsonl"
        self._fh = self.path.open("a", encoding="utf-8")

    # ---- run lifecycle ------------------------------------------------------

    def __enter__(self) -> "Tracer":
        m = self._meta
        self._emit("trace_start", f"{m['system']} run: {_short(m['question'], 80)}", question=m["question"],
                   system=m["system"], scenario=m["scenario"], as_of=m["as_of"], model=m["model"],
                   git_commit=_git_commit(), schema=SCHEMA_VERSION, prompt_versions=m["prompt_versions"],
                   config=m["config"])
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self._ended:
            self._ended = True
            status = "error" if exc is not None else "ok"
            reason = f"{type(exc).__name__}: {exc}" if exc is not None else None
            dur = round(time.perf_counter() - self._start, 2)
            self._emit("trace_end", f"finished {status} in {dur:.1f}s" + (f" ({_short(reason, 60)})" if reason else ""),
                       status=status, reason=reason, duration_s=dur)
            self._fh.close()
            from mrc.tracing.timeline import write_timeline  # late import: timeline reads what we wrote
            write_timeline(self.path)

    # ---- stages ---------------------------------------------------------------

    @contextmanager
    def stage(self, name: str, attempt: int = 1, *, summary: str | None = None,
              input: Any = None) -> Iterator[StageHandle]:
        state = _Stage(self, name, attempt)
        token = _CURRENT.set(state)
        self._emit("stage_start", summary or f"{name} attempt {attempt} started", stage=state, span=state.span,
                   **({"detail": {"input": input}} if input is not None else {}))
        try:
            yield StageHandle(state)
        except GeneratorExit:
            raise  # an abandoned stage being garbage-collected is not a failure to log (the file may be closed)
        except BaseException as exc:
            self._emit("error", f"{type(exc).__name__}: {_short(exc, 80)}", stage=state, span=state.span,
                       error_type=type(exc).__name__, message=str(exc), recovered=False)
            state.summary = f"{name} failed: {_short(exc, 80)}"
            state.decision, state.reason = "failed", f"{type(exc).__name__}: {exc}"
            self._end_stage(state)
            raise
        else:
            self._end_stage(state)
        finally:
            try:
                _CURRENT.reset(token)
            except ValueError:  # token from another context (abandoned stage collected elsewhere)
                pass

    def _end_stage(self, s: _Stage) -> None:
        self._emit("stage_end", s.summary or f"{s.name} finished", stage=s, span=s.span, decision=s.decision,
                   reason=s.reason, duration_s=round(time.perf_counter() - s.started, 2),
                   **({"detail": s.detail} if s.detail is not None else {}))

    # ---- events inside a stage -----------------------------------------------

    def llm_call(self, *, model: str, messages: list[dict[str, Any]], response: dict[str, Any],
                 prompt_tokens: int, completion_tokens: int, latency_s: float, finish_reason: str | None,
                 n_tools: int = 0) -> None:
        """Messages are logged incrementally: the first call of a stage logs the whole conversation,
        later calls only what was added since the previous call (messages_before says where it starts)."""
        s = self._stage()
        n = self._bump("llm")
        seen = s.messages_seen if s else self._loose_messages_seen
        if s:
            s.messages_seen = len(messages)
        else:
            self._loose_messages_seen = len(messages)
        self._emit(
            "llm_call",
            f"LLM call {n}: {finish_reason}, {prompt_tokens} in / {completion_tokens} out tokens, {latency_s:.1f}s",
            span=self._child_span(s, "llm", n), parent=s.span if s else None,
            model=model, finish_reason=finish_reason, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, latency_s=round(latency_s, 2), n_tools=n_tools,
            messages_before=seen, messages_total=len(messages),
            detail={"messages": messages[seen:], "response": response},
        )

    def llm_retry(self, *, reason: str, wait_s: float, attempt: int) -> None:
        s = self._stage()
        upcoming = (s.llm_n if s else self._loose_llm_n) + 1  # the call this retry belongs to
        self._emit("llm_retry", f"retry {attempt}: {reason}, waiting {wait_s:.1f}s",
                   span=self._child_span(s, "llm", upcoming), parent=s.span if s else None,
                   reason=reason, wait_s=round(wait_s, 2), retry=attempt)

    def tool_call(self, *, server: str, tool: str, args: dict[str, Any], result: str, latency_s: float) -> str:
        """Log one tool call; returns its span name, so evidence can point back at it."""
        s = self._stage()
        n = self._bump("tool")
        span = self._child_span(s, "tool", n)
        outcome, ok = describe_result(result)
        arg_text = ", ".join(f"{k}={v!r}" for k, v in args.items())
        self._emit("tool_call", f"{server}.{tool}({_short(arg_text, 60)}) -> {outcome}",
                   span=span, parent=s.span if s else None,
                   server=server, tool=tool, args=args, ok=ok, size=len(result), latency_s=round(latency_s, 3),
                   detail={"result": result})
        return span

    def replan(self, reason: str, *, detail: Any = None) -> None:
        self._emit("replan", f"replan: {reason}", reason=reason, **({"detail": detail} if detail is not None else {}))

    def repair(self, reason: str, *, detail: Any = None) -> None:
        self._emit("repair", f"repair: {reason}", reason=reason, **({"detail": detail} if detail is not None else {}))

    def error(self, error_type: str, message: str, *, recovered: bool = False) -> None:
        self._emit("error", f"{error_type}: {_short(message, 80)}", error_type=error_type, message=message,
                   recovered=recovered)

    # ---- internals --------------------------------------------------------------

    def _stage(self) -> _Stage | None:
        s = _CURRENT.get()
        return s if s is not None and s.tracer is self else None

    def _bump(self, kind: str) -> int:
        s = self._stage()
        if s:
            setattr(s, f"{kind}_n", getattr(s, f"{kind}_n") + 1)
            return getattr(s, f"{kind}_n")
        attr = f"_loose_{kind}_n"
        setattr(self, attr, getattr(self, attr) + 1)
        return getattr(self, attr)

    @staticmethod
    def _child_span(s: _Stage | None, kind: str, n: int) -> str:
        return f"{s.span}.{kind}_{n}" if s else f"{kind}_{n}"

    def _emit(self, event: str, summary: str, *, stage: _Stage | None = None, span: str | None = None,
              parent: str | None = None, **fields: Any) -> None:
        assert event in EVENTS, f"unknown trace event {event!r}"
        s = stage or self._stage()
        now = datetime.now().astimezone()
        with self._lock:
            self._seq += 1
            record: dict[str, Any] = {
                "seq": self._seq, "ts": now.isoformat(timespec="seconds"),
                "t_s": round(time.perf_counter() - self._start, 2),
                "stage": s.name if s else None, "attempt": s.attempt if s else None,
                "event": event, "span": span, "parent": parent, "summary": summary,
            }
            record.update(fields)
            detail = record.pop("detail", None)  # keep the bulky part last so lines stay scannable
            if detail is not None:
                record["detail"] = detail
            record["trace_id"] = self.trace_id
            self._fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            self._fh.flush()
