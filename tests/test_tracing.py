"""Tracing layer (mrc.tracing): event format, crash safety, retries, metrics, timeline, README. No network, no LLM."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest

from mrc.tracing import llm, metrics, timeline
from mrc.tracing.events import COMMON_FIELDS, EVENTS
from mrc.tracing.tracer import Tracer

OK_ROWS = json.dumps({"source_id": "erp_sql", "count": 3, "rows": []})
ERR = json.dumps({"source_id": "erp_sql", "error": {"code": "not_found", "message": "x"}})


def _tracer(tmp_path, **kw):
    return Tracer(tmp_path, question=kw.pop("question", "How long can we support MS plate?"),
                  system=kw.pop("system", "b4"), scenario=kw.pop("scenario", "card_1"), as_of="2026-10-19", **kw)


def _events(tracer):
    return metrics.load_events(tracer.path)


# ---- format -------------------------------------------------------------------

def test_events_are_ordered_tagged_and_readable(tmp_path):
    with _tracer(tmp_path) as t:
        with t.stage("planner") as s:
            t.tool_call(server="erp_sql", tool="find_project", args={"query": "Alpha"}, result=OK_ROWS, latency_s=0.1)
            s.done("Planned 2 steps", detail={"plan": [1, 2]})
    ev = _events(t)
    assert [e["event"] for e in ev] == ["trace_start", "stage_start", "tool_call", "stage_end", "trace_end"]
    assert [e["seq"] for e in ev] == [1, 2, 3, 4, 5]
    tool = ev[2]
    assert (tool["stage"], tool["attempt"], tool["span"], tool["parent"]) == ("planner", 1, "planner.1.tool_1", "planner.1")
    assert tool["summary"] == "erp_sql.find_project(query='Alpha') -> 3 rows"
    assert ev[3]["summary"] == "Planned 2 steps" and ev[3]["decision"] == "continue"
    assert ev[3]["detail"] == {"plan": [1, 2]}


def test_line_layout_common_fields_first_detail_then_trace_id_last(tmp_path):
    with _tracer(tmp_path) as t:
        with t.stage("planner", input={"q": 1}) as s:
            s.done("ok", detail={"x": 1})
    for line in t.path.read_text(encoding="utf-8").splitlines():
        keys = list(json.loads(line))
        assert tuple(keys[: len(COMMON_FIELDS)]) == COMMON_FIELDS
        assert keys[-1] == "trace_id"
        if "detail" in keys:
            assert keys[-2] == "detail"
    assert all(len(line) > 0 and "\n" not in line for line in t.path.read_text(encoding="utf-8").splitlines())


def test_trace_ids_are_readable_and_never_overwrite(tmp_path):
    a, b = _tracer(tmp_path), _tracer(tmp_path)
    assert a.trace_id.endswith("_card_1_b4") and b.trace_id == a.trace_id + "_2"
    for t in (a, b):
        t._fh.close()


def test_every_event_name_is_documented_in_readme():
    readme = (Path(__file__).resolve().parents[1] / "src/mrc/tracing/README.md").read_text(encoding="utf-8")
    for name in EVENTS:
        assert f"`{name}`" in readme, f"README does not mention event {name}"


def test_unknown_event_name_is_rejected(tmp_path):
    t = _tracer(tmp_path)
    with pytest.raises(AssertionError):
        t._emit("made_up_event", "x")
    t._fh.close()


def test_llm_messages_are_logged_incrementally(tmp_path):
    with _tracer(tmp_path) as t:
        with t.stage("agent_loop"):
            msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]
            kw = dict(model="m", response={"content": "a"}, prompt_tokens=5, completion_tokens=1, latency_s=0.2, finish_reason="stop")
            t.llm_call(messages=msgs, **kw)
            msgs = msgs + [{"role": "assistant", "content": "a"}, {"role": "tool", "content": "r"}]
            t.llm_call(messages=msgs, **kw)
    first, second = [e for e in _events(t) if e["event"] == "llm_call"]
    assert (first["messages_before"], first["messages_total"], len(first["detail"]["messages"])) == (0, 2, 2)
    assert (second["messages_before"], second["messages_total"], len(second["detail"]["messages"])) == (2, 4, 2)
    assert first["span"] == "agent_loop.1.llm_1" and second["span"] == "agent_loop.1.llm_2"


# ---- crash safety ---------------------------------------------------------------

def test_exception_in_stage_leaves_a_readable_trace(tmp_path):
    with pytest.raises(RuntimeError):
        with _tracer(tmp_path) as t:
            with t.stage("planner"):
                raise RuntimeError("boom")
    ev = _events(t)
    assert [e["event"] for e in ev] == ["trace_start", "stage_start", "error", "stage_end", "trace_end"]
    assert ev[2]["error_type"] == "RuntimeError" and ev[2]["recovered"] is False
    assert ev[3]["decision"] == "failed" and "boom" in ev[3]["reason"]
    assert ev[4]["status"] == "error"
    assert t.path.with_name(t.path.stem + ".timeline.txt").exists()
    assert "[error]" in t.path.with_name(t.path.stem + ".timeline.txt").read_text(encoding="utf-8")


def test_events_hit_disk_immediately_and_truncated_last_line_is_tolerated(tmp_path):
    t = _tracer(tmp_path)
    t.__enter__()
    with t.stage("planner"):
        t.tool_call(server="s", tool="t", args={}, result=OK_ROWS, latency_s=0.0)
        on_disk = metrics.load_events(t.path)  # run still in progress: file already has the events
        assert [e["event"] for e in on_disk] == ["trace_start", "stage_start", "tool_call"]
    t._fh.write('{"seq": 99, "event": "tool_ca')  # process killed mid-write
    t._fh.close()
    m = metrics.compute(metrics.load_events(t.path))
    assert m["status"] == "incomplete" and m["totals"]["tool_calls"] == 1


def test_timeline_marks_unfinished_stage_incomplete(tmp_path):
    t = _tracer(tmp_path)
    t.__enter__()
    cm = t.stage("worker_sql")
    cm.__enter__()  # never exited: the process died here
    t._fh.flush()
    text = timeline.render(metrics.load_events(t.path))
    t._fh.close()
    assert "[incomplete]" in text and "[incomplete]" in text.splitlines()[0]


def test_parallel_workers_are_tagged_with_their_own_stage(tmp_path):
    async def worker(t, name):
        with t.stage(name) as s:
            await asyncio.sleep(0)
            t.tool_call(server=name, tool="read", args={}, result=OK_ROWS, latency_s=0.0)
            await asyncio.sleep(0)
            s.done(f"{name} done")

    async def main(t):
        await asyncio.gather(worker(t, "worker_sql"), worker(t, "worker_excel"))

    with _tracer(tmp_path) as t:
        asyncio.run(main(t))
    tools = [e for e in _events(t) if e["event"] == "tool_call"]
    assert {(e["stage"], e["span"]) for e in tools} == {("worker_sql", "worker_sql.1.tool_1"),
                                                         ("worker_excel", "worker_excel.1.tool_1")}
    assert all(e["server"] == e["stage"] for e in tools)


# ---- retries ----------------------------------------------------------------------

def _resp(status, retry_after=None):
    headers = {"retry-after": retry_after} if retry_after else {}
    return httpx.Response(status, headers=headers, request=httpx.Request("POST", "http://llm.test/chat"))


def _completion(content="hi", tool_calls=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=7))


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes, self.calls, self.options = list(outcomes), [], []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def with_options(self, **kw):
        self.options.append(kw)
        return self

    def _create(self, **kw):
        self.calls.append(kw)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _chat(t, client, sleeps, **kw):
    return llm.chat(t, client, model="m", messages=[{"role": "user", "content": "q"}], max_tokens=50,
                    sleep=sleeps.append, **kw)


def test_rate_limit_is_retried_logged_with_server_wait_and_then_succeeds(tmp_path):
    client = FakeClient([openai.RateLimitError("slow down", response=_resp(429, "7"), body=None),
                         openai.RateLimitError("slow down", response=_resp(429, "3.5"), body=None),
                         _completion("answer")])
    sleeps = []
    with _tracer(tmp_path) as t:
        with t.stage("agent_loop"):
            response = _chat(t, client, sleeps)
    assert response.choices[0].message.content == "answer" and sleeps == [7.0, 3.5]
    assert client.options == [{"max_retries": 0}]  # the client's own invisible retries are off
    retries = [e for e in _events(t) if e["event"] == "llm_retry"]
    assert [(e["retry"], e["wait_s"], e["reason"]) for e in retries] == [(1, 7.0, "429 rate limited"), (2, 3.5, "429 rate limited")]
    assert all(e["span"] == "agent_loop.1.llm_1" for e in retries)  # belongs to the call it precedes
    call = next(e for e in _events(t) if e["event"] == "llm_call")
    assert (call["prompt_tokens"], call["completion_tokens"], call["span"]) == (120, 7, "agent_loop.1.llm_1")
    assert metrics.compute(_events(t))["totals"]["llm_retries"] == 2


def test_backoff_when_server_gives_no_retry_after(tmp_path):
    client = FakeClient([openai.InternalServerError("oops", response=_resp(503), body=None)] * 3 + [_completion()])
    sleeps = []
    with _tracer(tmp_path) as t:
        _chat(t, client, sleeps)
    assert sleeps == [2.0, 4.0, 8.0]
    assert [e["reason"] for e in _events(t) if e["event"] == "llm_retry"] == ["503 server error"] * 3


def test_retry_after_is_capped(tmp_path):
    client = FakeClient([openai.RateLimitError("x", response=_resp(429, "9999"), body=None), _completion()])
    sleeps = []
    with _tracer(tmp_path) as t:
        _chat(t, client, sleeps)
    assert sleeps == [llm.MAX_WAIT_S]


def test_gives_up_after_max_retries_and_logs_an_error(tmp_path):
    client = FakeClient([openai.RateLimitError("x", response=_resp(429, "1"), body=None)] * 3)
    sleeps = []
    with pytest.raises(openai.RateLimitError):
        with _tracer(tmp_path) as t:
            _chat(t, client, sleeps, max_retries=2)
    assert len(sleeps) == 2 and len(client.calls) == 3
    ev = _events(t)
    assert sum(e["event"] == "llm_retry" for e in ev) == 2
    err = next(e for e in ev if e["event"] == "error")
    assert "gave up after 2 retries" in err["message"] and ev[-1]["status"] == "error"


def test_non_retryable_error_is_logged_and_raised_without_retry(tmp_path):
    client = FakeClient([openai.BadRequestError("bad", response=_resp(400), body=None)])
    sleeps = []
    with pytest.raises(openai.BadRequestError):
        with _tracer(tmp_path) as t:
            _chat(t, client, sleeps)
    assert sleeps == [] and len(client.calls) == 1
    assert not any(e["event"] == "llm_retry" for e in _events(t))
    assert any(e["event"] == "error" and e["error_type"] == "BadRequestError" for e in _events(t))


def test_tools_and_extra_body_only_sent_when_given(tmp_path):
    client = FakeClient([_completion(), _completion()])
    with _tracer(tmp_path) as t:
        _chat(t, client, [])
        _chat(t, client, [], tools=[{"type": "function"}], extra_body={"reasoning_effort": "low"})
    assert "tools" not in client.calls[0] and "extra_body" not in client.calls[0]
    assert client.calls[1]["tools"] == [{"type": "function"}] and client.calls[1]["extra_body"] == {"reasoning_effort": "low"}


# ---- metrics and timeline -------------------------------------------------------------

def _sample_trace(tmp_path):
    client = FakeClient([openai.RateLimitError("x", response=_resp(429, "2"), body=None), _completion("p")])
    with _tracer(tmp_path, question="Can we dispatch Alpha by 22 Nov?") as t:
        with t.stage("planner") as s:
            _chat(t, client, [])
            s.done("Planned 3 steps: erp_sql x2, excel_files x1", detail={"plan": {"steps": ["a", "b", "c"]}})
        with t.stage("worker_sql") as s:
            t.tool_call(server="erp_sql", tool="get_stock", args={"material_id": "M1"}, result=OK_ROWS, latency_s=0.2)
            t.tool_call(server="erp_sql", tool="get_stock", args={"material_id": "M1"}, result=OK_ROWS, latency_s=0.2)  # repeat
            t.tool_call(server="erp_sql", tool="find_material", args={"query": "zz"}, result=ERR, latency_s=0.1)
            s.done("3 tool calls")
        t.replan("no excel evidence for MAT-0211")
        with t.stage("planner", attempt=2) as s:
            s.done("Added excel_files step", decision="continue")
        t.repair("verifier rejected an unsupported number")
    return t


def test_metrics_per_stage_and_total(tmp_path):
    m = metrics.compute(_events(_sample_trace(tmp_path)))
    totals = m["totals"]
    assert (totals["llm_calls"], totals["llm_retries"], totals["tool_calls"], totals["tool_errors"],
            totals["repeated_tool_calls"], totals["replans"], totals["repairs"]) == (1, 1, 3, 1, 1, 1, 1)
    assert (totals["prompt_tokens"], totals["completion_tokens"]) == (120, 7)
    assert m["status"] == "ok" and [s["span"] for s in m["stages"]] == ["planner.1", "worker_sql.1", "planner.2"]
    planner1, worker = m["stages"][0], m["stages"][1]
    assert (planner1["llm_calls"], planner1["llm_retries"], planner1["complete"]) == (1, 1, True)
    assert (worker["tool_calls"], worker["tool_errors"]) == (3, 1)


def test_timeline_is_readable_ascii_and_shows_retries_replans_and_totals(tmp_path):
    t = _sample_trace(tmp_path)
    text = timeline.render(_events(t))
    lines = text.splitlines()
    assert lines[0].startswith("trace ") and "[ok]" in lines[0]
    assert "question: Can we dispatch Alpha by 22 Nov?" in text
    assert any("planner.1" in ln and "Planned 3 steps" in ln for ln in lines)
    assert any("[retry] retry 1: 429 rate limited, waiting 2.0s" in ln for ln in lines)
    assert any("[replan] replan: no excel evidence for MAT-0211" in ln for ln in lines)
    assert any("[repair]" in ln for ln in lines)
    assert any("erp_sql.find_material(query='zz') -> ERROR not_found" in ln for ln in lines)
    assert lines[-1].startswith("TOTAL ") and "llm retries 1" in lines[-1] and "replans 1" in lines[-1]
    assert text.isascii()
    assert t.path.with_name(t.path.stem + ".timeline.txt").read_text(encoding="utf-8") == text  # saved copy matches


def test_stage_view_shows_what_the_planner_produced_and_full_view_shows_detail(tmp_path):
    t = _sample_trace(tmp_path)
    ev = _events(t)
    stage_text = timeline.render_stage(ev, "planner")
    assert "== planner.1 output ==" in stage_text and '"steps"' in stage_text and "== planner.2 output ==" in stage_text
    assert '"steps"' not in timeline.render(ev) and '"steps"' in timeline.render(ev, full=True)
    assert "no stage named 'nope'" in timeline.render_stage(ev, "nope")


def test_cli_show_and_metrics(tmp_path):
    t = _sample_trace(tmp_path)
    shown = subprocess.run([sys.executable, "-m", "mrc.tracing", "show", str(t.path)], capture_output=True,
                           text=True, encoding="utf-8")
    assert shown.returncode == 0 and "TOTAL" in shown.stdout
    planner = subprocess.run([sys.executable, "-m", "mrc.tracing", "show", str(t.path), "--stage", "planner"],
                             capture_output=True, text=True, encoding="utf-8")
    assert '"steps"' in planner.stdout
    met = subprocess.run([sys.executable, "-m", "mrc.tracing", "metrics", str(t.path)], capture_output=True,
                         text=True, encoding="utf-8")
    assert json.loads(met.stdout)["totals"]["llm_retries"] == 1


# ---- baselines on the tracer -----------------------------------------------------------

def test_b1_run_is_traced(tmp_path, monkeypatch):
    from mrc.baselines import b1_no_tools, llm_client
    monkeypatch.setattr(llm_client, "client", lambda: FakeClient([_completion("I cannot verify this.")]))
    with _tracer(tmp_path, system="b1") as t:
        answer = b1_no_tools.run("Can we dispatch Alpha?", t)
    assert answer == "I cannot verify this."
    m = metrics.compute(_events(t))
    assert [s["span"] for s in m["stages"]] == ["answer.1"] and m["totals"]["llm_calls"] == 1
    assert '"answer": "I cannot verify this."' in t.path.read_text(encoding="utf-8")
