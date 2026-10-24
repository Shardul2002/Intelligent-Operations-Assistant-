"""Run-record helpers (mrc.baselines.trace) and the committed B2 baseline record. No LLM or network."""

import json

from mrc.baselines import trace

OK = json.dumps({"source_id": "erp_sql", "rows": []})
ERR = json.dumps({"source_id": "erp_sql", "error": {"code": "not_found", "message": "x"}})


def _call(server, tool, args, result=OK):
    return {"server": server, "tool": tool, "args": args, "result": result}


def test_metrics_count_servers_errors_and_repeats():
    calls = [
        _call("erp_sql", "list_tables", {}),
        _call("erp_sql", "list_tables", {}),                       # identical repeat
        _call("erp_sql", "find_material", {"query": "x"}, ERR),    # error envelope
        _call("supply_calc", "days_between", {"start": "a", "end": "b"}),
        _call("erp_sql", "find_material", {"query": "y"}),         # same tool, different args: not a repeat
    ]
    m = trace.compute_metrics(calls, 12.5, 6, 100, 50, "stop")
    assert m["tool_calls"] == 5 and m["repeated_calls"] == 1 and m["errors_returned"] == 1
    assert m["servers_used"] == {"erp_sql": 4, "supply_calc": 1}
    assert (m["latency_s"], m["llm_calls"], m["prompt_tokens"], m["stop_reason"]) == (12.5, 6, 100, "stop")


def test_metrics_tolerate_non_json_result_and_no_calls():
    assert trace.compute_metrics([_call("s", "t", {}, "not json")], None, None, None, None, "stop")["errors_returned"] == 0
    m = trace.compute_metrics([], 1.0, 1, 0, 0, "stop")
    assert m["tool_calls"] == 0 and m["servers_used"] == {} and m["repeated_calls"] == 0


def test_write_record_never_overwrites(tmp_path):
    rec = trace.build_record(baseline="b2", scenario="card_1", question_index=0, question="q?", as_of="2026-10-19",
                             answer="a", stop_reason="stop", tool_calls=[], latency_s=1.0, servers=["erp_sql"])
    first, second = trace.write_record(rec, tmp_path), trace.write_record(rec, tmp_path)
    assert first != second and first.exists() and second.exists()
    assert json.loads(first.read_text(encoding="utf-8"))["scenario"] == "card_1"
    assert first.name.endswith("_b2_groq_card_1_q0.json") or "_b2_" in first.name


def test_committed_baseline_record_is_consistent():
    path = next(trace.RESULTS_DIR.glob("2026-10-24_b2_*qf2_ms_plate_type_b_sql_excel_01_q0.json"))
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert rec["metrics"] == trace.compute_metrics(
        rec["tool_calls"], rec["metrics"]["latency_s"], None, None, None, rec["metrics"]["stop_reason"])
    scores = rec["manual_scores"]
    tally = {r: sum(1 for c in scores["checks"] if c["result"] == r) for r in ("pass", "partial", "fail")}
    assert tally == scores["summary"] and rec["reconstructed"]
    assert "excel_files" not in rec["metrics"]["servers_used"]  # the recorded failure: Excel never consulted
