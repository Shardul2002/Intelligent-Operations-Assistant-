"""The API the React app calls (TR-8; project.md D45). A thin layer: every answer, session and trace comes from the code that already
exists (agent.turn, Session, the tracer); this file only starts turns, streams their progress, and serves what they produced.

    POST /api/sessions                      start a conversation
    GET  /api/sessions/{id}                 its turns (cards, questions) and any unanswered clarifying question
    POST /api/sessions/{id}/turns           send a message (question, answer, follow-up, what-if); returns a turn id
    GET  /api/turns/{turn_id}/events        server-sent events: the run's progress, then `done` with the result
    GET  /api/turns/{turn_id}               the same state without streaming
    GET  /api/sessions/{id}/evidence/{ref}  the raw result behind a figure (call_N: a source's rows or text; calc_N: a calculation)
    GET  /api/traces/{trace_id}             a turn's trace: events and totals
    GET  /api/drafts, /api/demos, /api/config

One turn runs at a time (each starts the MCP servers, which is heavy on a small machine); a second one gets 409.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from mrc.agent import agent, chat
from mrc.agent.config import REPO_ROOT, load_config, world_as_of
from mrc.agent.session import Session
from mrc.baselines import llm_client
from mrc.mcp_servers.drafts import queries as drafts
from mrc.tracing.metrics import compute, load_events
from mrc.tracing.tracer import DEFAULT_OUT_DIR

load_dotenv()
app = FastAPI(title="Provenance Operations Assistant")
TURN_LOCK = threading.Lock()
SESSIONS: dict[str, Session] = {}
SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]+$")
SHOWN = ("seq", "t_s", "event", "stage", "attempt", "summary", "server", "tool", "decision", "reason", "duration_s", "prompt_tokens",
         "completion_tokens", "status")  # the fields of a trace event the UI needs


@dataclass
class TurnState:
    turn_id: str
    session_id: str
    text: str
    status: str = "running"  # running | done | error
    trace_path: Path | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    started: float = field(default_factory=time.time)


TURNS: dict[str, TurnState] = {}


class NewTurn(BaseModel):
    text: str


def _session(session_id: str) -> Session:
    if not SAFE_ID.match(session_id):
        raise HTTPException(404, "no such session")
    if session_id not in SESSIONS:
        try:
            SESSIONS[session_id] = Session.load(session_id)
        except FileNotFoundError:
            raise HTTPException(404, "no such session") from None
    return SESSIONS[session_id]


def _session_view(s: Session) -> dict[str, Any]:
    return {"session_id": s.session_id, "as_of": s.as_of, "pending": s.pending, "turns": s.turns}


def _result_view(result, trace_path: Path | None) -> dict[str, Any]:
    totals = compute(load_events(trace_path))["totals"] if trace_path and trace_path.exists() else {}
    return {"outcome": result.outcome, "card": result.card.model_dump() if result.card else None, "question_for_user": result.question_for_user,
            "plan": result.plan, "sources": result.sources, "gap_rounds": result.gap_rounds, "violations": result.violations,
            "signals": {sid: {"kind": s.kind, "summary": s.summary} for sid, s in result.signals.items()},
            "trace_id": trace_path.stem if trace_path else None, "metrics": totals}


def _run_turn(state: TurnState, session: Session) -> None:
    with TURN_LOCK:
        try:
            with chat.open_tracer(session, state.text) as tracer:
                state.trace_path = tracer.path
                result = agent.turn_sync(session, state.text, tracer)
            session.save()
            state.result = _result_view(result, state.trace_path)
            state.status = "done"
        except Exception as exc:  # the UI shows the message; the trace holds the rest
            state.error, state.status = f"{type(exc).__name__}: {exc}"[:400], "error"


@app.post("/api/sessions")
def new_session() -> dict[str, Any]:
    s = Session.new(world_as_of())
    SESSIONS[s.session_id] = s
    s.save()
    return _session_view(s)


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    return _session_view(_session(session_id))


@app.post("/api/sessions/{session_id}/turns")
def start_turn(session_id: str, body: NewTurn) -> dict[str, Any]:
    session = _session(session_id)
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "the message is empty")
    if TURN_LOCK.locked():
        raise HTTPException(409, "a turn is already running; wait for it to finish")
    state = TurnState(turn_id=uuid.uuid4().hex[:12], session_id=session_id, text=text)
    TURNS[state.turn_id] = state
    threading.Thread(target=_run_turn, args=(state, session), daemon=True).start()
    return {"turn_id": state.turn_id}


def _turn(turn_id: str) -> TurnState:
    if turn_id not in TURNS:
        raise HTTPException(404, "no such turn")
    return TURNS[turn_id]


def _public(event: dict[str, Any]) -> dict[str, Any]:
    return {k: event[k] for k in SHOWN if k in event}


@app.get("/api/turns/{turn_id}")
def get_turn(turn_id: str) -> dict[str, Any]:
    t = _turn(turn_id)
    return {"turn_id": t.turn_id, "status": t.status, "result": t.result, "error": t.error}


@app.get("/api/turns/{turn_id}/events")
async def turn_events(turn_id: str) -> StreamingResponse:
    t = _turn(turn_id)

    async def stream():
        sent = 0
        while True:
            finished = t.status != "running"  # read the status first: events written before it flipped are all in the file
            if t.trace_path and t.trace_path.exists():
                lines = t.trace_path.read_text(encoding="utf-8").split("\n")
                for line in lines[sent:]:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        break  # a line still being written
                    sent += 1
                    yield f"data: {json.dumps(_public(event))}\n\n"
            if finished:
                yield f"event: done\ndata: {json.dumps({'status': t.status, 'result': t.result, 'error': t.error})}\n\n"
                return
            await asyncio.sleep(0.4)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/sessions/{session_id}/evidence/{ref}")
def evidence(session_id: str, ref: str) -> dict[str, Any]:
    state = _session(session_id).state
    for data_ref, label, args, payload in state.get("data", []):
        if data_ref == ref:
            server, _, tool = label.partition(".")
            try:
                body: Any = json.loads(payload)
            except ValueError:
                body = payload
            return {"ref": ref, "kind": "data", "server": server, "tool": tool, "args": args, "payload": body}
    for calc in state.get("calcs", []):
        if calc["id"] == ref:
            return {"ref": ref, "kind": "calc", "tool": calc["tool"], "args": calc["args"], "result": calc["result"],
                    "assumptions": calc.get("assumptions", []), "warnings": calc.get("warnings", [])}
    raise HTTPException(404, "no such result in this session")


@app.get("/api/traces/{trace_id}")
def get_trace(trace_id: str) -> dict[str, Any]:
    path = DEFAULT_OUT_DIR / f"{trace_id}.jsonl"
    if not SAFE_ID.match(trace_id) or not path.exists():
        raise HTTPException(404, "no such trace")
    events = load_events(path)
    return {"trace_id": trace_id, "metrics": compute(events), "events": [_public(e) for e in events]}


@app.get("/api/drafts")
def list_drafts() -> list[dict[str, Any]]:
    folder = drafts.drafts_dir()
    out = []
    for path in sorted(folder.glob("DRAFT-*.txt"), reverse=True) if folder.exists() else []:
        head, _, body = path.read_text(encoding="utf-8").partition("----\n")
        fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
        out.append({"draft_id": path.stem, "kind": fields.get("Kind"), "to": fields.get("To"), "subject": fields.get("Subject"),
                    "as_of": fields.get("As of"), "label": head.splitlines()[0] if head else drafts.LABEL, "body": body.strip()})
    return out


@app.get("/api/demos")
def demos() -> list[dict[str, Any]]:
    return yaml.safe_load((REPO_ROOT / "configs/demos.yaml").read_text(encoding="utf-8"))["demos"]


@app.get("/api/config")
def config() -> dict[str, Any]:
    return {"as_of": world_as_of(), "model": llm_client.model(), "planner_model": llm_client.planner_model(),
            "provider": os.environ.get("LLM_PROVIDER", "groq"), "prompt_versions": load_config().prompt_versions}


DIST = REPO_ROOT / "frontend" / "dist"
if DIST.exists():  # the built React app, served last so it never shadows /api
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
