"""The HTTP API, with the agent replaced by a fake turn so no model is called: sessions, a streamed turn, evidence, traces, drafts."""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from mrc.agent import agent as agent_module
from mrc.agent.models import AgentResult, AnswerCard, KeyNumber
from mrc.api import app as api


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MRC_SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("MRC_DRAFTS_DIR", str(tmp_path / "drafts"))
    monkeypatch.setattr("mrc.api.app.DEFAULT_OUT_DIR", tmp_path / "traces")
    monkeypatch.setattr("mrc.agent.chat.DEFAULT_OUT_DIR", tmp_path / "traces")
    api.SESSIONS.clear(), api.TURNS.clear()
    return TestClient(api.app)


def _card(headline="Gamma cannot dispatch."):
    return AnswerCard(verdict="NO", confidence="MEDIUM", headline=headline, why=["Two lines are short."], conflicts_and_caveats=[],
                      key_numbers=[KeyNumber(label="Gap", value=95.6, text="95.6 pcs", headline=True, refs=["calc_1"])], trace_id="t")


def _fake(monkeypatch, gate=None, boom=False):
    def turn(session, text, tracer):
        with tracer.stage("agent") as stage:
            stage.done("Finished gathering after 1 tool calls", decision="continue")
        if gate:
            gate.wait(5)
        if boom:
            raise RuntimeError("the model is unavailable")
        session.state = {"data": [["call_1", "erp_sql.get_stock", {"material_ids": ["MAT-0204"]}, json.dumps({"rows": [{"qty_on_hand": 31.9}]})]],
                         "calcs": [{"id": "calc_1", "tool": "availability_waterfall", "args": {"a": 1}, "result": {"gap": 95.6}, "assumptions": ["x"], "warnings": []}]}
        session.turns.append({"user": text, "outcome": "answered", "card": _card().model_dump(), "question_for_user": None, "trace_id": tracer.trace_id})
        return AgentResult(outcome="answered", card=_card(), plan=["step"], sources=["erp_sql"])

    monkeypatch.setattr(agent_module, "turn_sync", turn)


def _events(client, turn_id):
    seen, done = [], None
    with client.stream("GET", f"/api/turns/{turn_id}/events") as r:
        event = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = json.loads(line.split(":", 1)[1])
                if event == "done":
                    done = payload
                else:
                    seen.append(payload)
                event = None
    return seen, done


def test_config_demos_and_a_new_session(client):
    cfg = client.get("/api/config").json()
    assert cfg["as_of"] == "2026-10-19" and "answer" in cfg["prompt_versions"]
    demos = client.get("/api/demos").json()
    assert len(demos) >= 5 and all({"id", "title", "subtitle", "ask", "followups"} <= set(d) for d in demos)
    s = client.post("/api/sessions").json()
    assert s["turns"] == [] and s["pending"] is None
    assert client.get(f"/api/sessions/{s['session_id']}").json()["as_of"] == "2026-10-19"


def test_a_turn_streams_its_progress_then_its_result_and_the_session_keeps_it(client, monkeypatch):
    _fake(monkeypatch)
    sid = client.post("/api/sessions").json()["session_id"]
    turn_id = client.post(f"/api/sessions/{sid}/turns", json={"text": "Can Gamma dispatch?"}).json()["turn_id"]
    events, done = _events(client, turn_id)
    kinds = [e["event"] for e in events]
    assert kinds[0] == "trace_start" and "stage_end" in kinds and kinds[-1] == "trace_end"
    assert done["status"] == "done" and done["result"]["card"]["verdict"] == "NO" and done["result"]["sources"] == ["erp_sql"]
    assert done["result"]["metrics"]["llm_calls"] == 0 and done["result"]["trace_id"]
    assert client.get(f"/api/turns/{turn_id}").json()["status"] == "done"
    assert client.get(f"/api/sessions/{sid}").json()["turns"][0]["user"] == "Can Gamma dispatch?"


def test_a_second_turn_while_one_runs_is_refused_and_bad_input_is_rejected(client, monkeypatch):
    gate = threading.Event()
    _fake(monkeypatch, gate=gate)
    sid = client.post("/api/sessions").json()["session_id"]
    first = client.post(f"/api/sessions/{sid}/turns", json={"text": "one"}).json()["turn_id"]
    deadline = time.time() + 5
    while not api.TURN_LOCK.locked() and time.time() < deadline:
        time.sleep(0.02)
    assert client.post(f"/api/sessions/{sid}/turns", json={"text": "two"}).status_code == 409
    gate.set()
    _events(client, first)
    assert client.post(f"/api/sessions/{sid}/turns", json={"text": "   "}).status_code == 422
    assert client.post("/api/sessions/nope/turns", json={"text": "x"}).status_code == 404
    assert client.get("/api/sessions/../../etc").status_code == 404 and client.get("/api/turns/none").status_code == 404


def test_a_failed_turn_reports_the_error_and_releases_the_lock(client, monkeypatch):
    _fake(monkeypatch, boom=True)
    sid = client.post("/api/sessions").json()["session_id"]
    turn_id = client.post(f"/api/sessions/{sid}/turns", json={"text": "x"}).json()["turn_id"]
    _, done = _events(client, turn_id)
    assert done["status"] == "error" and "the model is unavailable" in done["error"] and done["result"] is None
    assert not api.TURN_LOCK.locked()


def test_the_evidence_behind_a_figure_is_served_by_its_reference(client, monkeypatch):
    _fake(monkeypatch)
    sid = client.post("/api/sessions").json()["session_id"]
    _events(client, client.post(f"/api/sessions/{sid}/turns", json={"text": "x"}).json()["turn_id"])
    data = client.get(f"/api/sessions/{sid}/evidence/call_1").json()
    assert (data["kind"], data["server"], data["tool"]) == ("data", "erp_sql", "get_stock") and data["payload"]["rows"][0]["qty_on_hand"] == 31.9
    calc = client.get(f"/api/sessions/{sid}/evidence/calc_1").json()
    assert calc["kind"] == "calc" and calc["result"] == {"gap": 95.6} and calc["assumptions"] == ["x"]
    assert client.get(f"/api/sessions/{sid}/evidence/call_9").status_code == 404


def test_a_trace_is_served_with_its_totals_and_an_unsafe_id_is_refused(client, monkeypatch):
    _fake(monkeypatch)
    sid = client.post("/api/sessions").json()["session_id"]
    turn_id = client.post(f"/api/sessions/{sid}/turns", json={"text": "x"}).json()["turn_id"]
    _, done = _events(client, turn_id)
    trace = client.get(f"/api/traces/{done['result']['trace_id']}").json()
    assert trace["events"][0]["event"] == "trace_start" and trace["metrics"]["totals"]["llm_calls"] == 0
    assert client.get("/api/traces/..%2f..%2fsecret").status_code == 404 and client.get("/api/traces/nothing").status_code == 404


def test_saved_drafts_are_listed_with_their_label(client):
    from mrc.mcp_servers.drafts import queries as drafts

    assert client.get("/api/drafts").json() == []
    drafts.save_draft("supplier_email", "the supplier", "Expedite PO 4005", "Please confirm the earlier date.")
    listed = client.get("/api/drafts").json()
    assert len(listed) == 1 and listed[0]["draft_id"] == "DRAFT-0001" and listed[0]["label"].startswith("DRAFT - NOT SENT")
    assert listed[0]["subject"] == "Expedite PO 4005" and listed[0]["body"] == "Please confirm the earlier date."
