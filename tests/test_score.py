"""The scorer reads a trace and a scenario card and nothing else; these tests build both by hand."""

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from _evidence import AS_OF, dispatch_calls, runway_calls

from mrc.mcp_servers.erp_sql import queries as eq

from mrc.eval.score import render_table, score_file
from mrc.tracing.tracer import Tracer

CARD = {
    "id": "unit", "family": "QF1", "as_of": AS_OF, "clarification_ok": False, "abstain_expected": False,
    "expected": {"verdict": "YES", "confidence": "MEDIUM",
                 "numbers": [{"material": "MAT-0200", "required": 486.1, "usable_now": 1363.7, "gap": 0.0, "tolerance": 1.0},
                             {"superseded_wrong_answer": {"penalty_inr": 360000, "date": "2026-11-15"}}]},
    "required_evidence": ["erp.bom_lines:PRJ-1000", "erp.stock:MAT-0200", "erp.reservations:RSV-1002  # comment",
                          "erp.po_lines:PO-4000-1-DUP", "erp.projects:PRJ-1000"],
}


# what the calculator returned for MAT-0200: required (explode_requirements) and usable now (availability_waterfall)
CALC_CALLS = [
    ("supply_calc", "explode_requirements", {}, {"source_id": "supply_calc", "result": [{"material_id": "MAT-0200", "total_required": 486.1}]}),
    ("supply_calc", "availability_waterfall", {}, {"source_id": "supply_calc",
                                                     "result": {"materials": [{"material_id": "MAT-0200", "usable_now": 1363.7}]}}),
]


def _card(**kw):
    base = dict(verdict="YES", confidence="MEDIUM", headline="Dispatch is covered.", why=["Stock exceeds need."],
                key_numbers=[{"label": "required", "value": 486.1, "text": "486.1 kg", "refs": ["call_1"]},
                             {"label": "usable", "value": 1363.7, "text": "1,363.7 kg", "refs": ["calc_1"]}],
                conflicts_and_caveats=[], not_verified=[], trace_id="t")
    return {**base, **kw}


def _score(tmp_path, *, card=_card(), outcome="answered", calls=None, violations=(), disclosed=10, spec=CARD,
           sources=None):
    spec_path = tmp_path / "card.yaml"
    spec_path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    with Tracer(tmp_path, question="q", system="b4", scenario="unit", as_of=AS_OF) as t:
        for server, tool, args, envelope in calls if calls is not None else dispatch_calls() + CALC_CALLS:
            t.tool_call(server=server, tool=tool, args=args, result=json.dumps(envelope), latency_s=0.0)
        with t.stage("agent") as stage:
            stage.done("done", detail={"outcome": outcome, "card": card if outcome == "answered" else None,
                                       "violations": list(violations), "submission": {"disclosed": [{}] * disclosed},
                                       **({"sources": sources} if sources is not None else {})})
    return score_file(t.path, spec_path, write=False), t.path


def _by_id(result):
    return {c["id"]: c for c in result["checks"]}


def test_a_matching_card_passes_every_check(tmp_path):
    result, _ = _score(tmp_path)
    checks = _by_id(result)
    assert {c["result"] for c in result["checks"]} == {"pass"}, result["checks"]
    assert checks["numbers"]["observed"] == "2 found"  # the zero-valued gap is not checked
    assert result["score"] == 1.0 and result["metrics"]["tool_calls"] == len(dispatch_calls()) + len(CALC_CALLS)


def test_wrong_verdict_and_overconfidence_fail_but_underconfidence_is_partial(tmp_path):
    result, _ = _score(tmp_path, card=_card(verdict="NO", confidence="HIGH"))
    assert (_by_id(result)["verdict"]["result"], _by_id(result)["confidence"]["result"]) == ("fail", "fail")
    result, _ = _score(tmp_path, card=_card(confidence="LOW"))
    assert _by_id(result)["confidence"]["result"] == "partial"


def test_missing_numbers_are_named_and_a_superseded_value_is_a_wrong_answer(tmp_path):
    card = _card(key_numbers=[{"label": "required", "value": 486.1, "text": "486.1 kg", "refs": ["call_1"]}],
                 headline="Penalty is 360000 INR.")
    checks = _by_id(_score(tmp_path, card=card)[0])
    assert checks["numbers"]["result"] == "partial" and "usable_now=1363.7" in checks["numbers"]["note"]
    assert checks["wrong_values"]["result"] == "fail" and "penalty_inr=360000" in checks["wrong_values"]["observed"]


def test_an_available_total_covers_usable_now_plus_inbound_but_only_if_it_is_the_right_total(tmp_path):
    spec = {**CARD, "expected": {**CARD["expected"], "numbers": [
        {"material": "M", "required": 486.1, "usable_now": 1363.7, "inbound_by_date": 224.9, "tolerance": 1.0}]}}
    required = {"label": "required", "value": 486.1, "text": "486.1 kg", "refs": ["call_1"]}
    right = _card(key_numbers=[required, {"label": "available", "value": 1588.6, "text": "1,588.6 kg", "refs": ["calc_1"]}])
    numbers = _by_id(_score(tmp_path, card=right, spec=spec)[0])["numbers"]
    assert numbers["result"] == "pass" and numbers["observed"] == "3 found" and "available total" in numbers["note"]
    wrong = _card(key_numbers=[required, {"label": "available", "value": 1534.2, "text": "1,534.2 kg", "refs": ["calc_1"]}])
    numbers = _by_id(_score(tmp_path, card=wrong, spec=spec)[0])["numbers"]
    assert numbers["result"] == "partial" and "usable_now=1363.7" in numbers["note"] and "inbound_by_date=224.9" in numbers["note"]


def _waterfall(*materials):
    return ("supply_calc", "availability_waterfall", {}, {"source_id": "supply_calc", "result": {"materials": list(materials)}})


def test_the_calculations_check_looks_in_the_calculators_results_for_that_material(tmp_path):
    spec = {**CARD, "expected": {"verdict": "YES", "numbers": [
        {"material": "A", "required": 486.1, "usable_now": 1363.7, "inbound_by_date": 224.9, "tolerance": 1.0}]}}
    explode = ("supply_calc", "explode_requirements", {}, {"result": [{"material_id": "A", "total_required": 486.1}]})
    right = [explode, _waterfall({"material_id": "A", "usable_now": 1363.7, "inbound_by_needed_by": 224.9})]
    assert _by_id(_score(tmp_path, calls=right, spec=spec)[0])["calculations"]["result"] == "pass"
    # the right figure, but under another material, does not count for A
    wrong_owner = [explode, _waterfall({"material_id": "A", "usable_now": 1309.3, "inbound_by_needed_by": 224.9},
                                       {"material_id": "B", "usable_now": 1363.7})]
    calc = _by_id(_score(tmp_path, calls=wrong_owner, spec=spec)[0])["calculations"]
    assert calc["result"] == "partial" and "usable_now=1363.7 (A)" in calc["note"]
    none = _by_id(_score(tmp_path, calls=[], spec=spec)[0])["calculations"]
    assert none["result"] == "fail"


def test_a_wrong_figure_the_card_does_not_show_is_still_caught_in_the_calculations(tmp_path):
    spec = {**CARD, "expected": {"verdict": "YES", "numbers": [{"material": "A", "usable_now": 342.9, "tolerance": 1.0}]}}
    calls = [_waterfall({"material_id": "A", "usable_now": 413.2})]  # an omitted reservation overstated it
    checks = _by_id(_score(tmp_path, calls=calls, spec=spec)[0])
    assert checks["calculations"]["result"] == "fail" and checks["numbers"]["result"] == "fail"


def test_a_retrieved_reservation_left_out_of_every_calculation_counts_as_an_undisclosed_signal(tmp_path):
    reservations = ("erp_sql", "get_reservations", {"material_ids": ["MAT-0202"]}, eq.get_reservations_bulk(["MAT-0202"]))
    item = {"material_id": "MAT-0202", "target_uom": "pcs", "stock": [], "reservations": []}
    calc = ("supply_calc", "availability_waterfall", {"items": [item]},
            {"result": {"materials": [{"material_id": "MAT-0202", "usable_now": 413.2}]}})
    result, _ = _score(tmp_path, calls=[reservations, calc], disclosed=0)
    disclosure = _by_id(result)["disclosure"]
    assert disclosure["expected"] == "1 signals disclosed" and disclosure["result"] == "fail"
    assert _by_id(_score(tmp_path, calls=[reservations, calc], disclosed=1)[0])["disclosure"]["result"] == "pass"


def test_evidence_recall_counts_only_what_was_retrieved_and_names_the_rest(tmp_path):
    only_bom = [c for c in dispatch_calls() if c[1] in ("get_bom", "get_project")]
    ev = _by_id(_score(tmp_path, calls=only_bom)[0])["evidence"]
    assert ev["result"] == "partial" and "erp.stock:MAT-0200" in ev["note"] and "erp.bom_lines:PRJ-1000" not in ev["note"]
    assert "# comment" not in ev["note"]
    none = _by_id(_score(tmp_path, calls=[])[0])["evidence"]
    assert none["result"] == "fail"


def test_a_query_that_returns_no_rows_still_counts_as_looked_at(tmp_path):
    spec = {**CARD, "required_evidence": ["erp.reservations:MAT-0211", "excel.stores_stock_STORE-A!Stock (material=MAT-0211)",
                                          "erp.materials~'MS Plate'", "erp.projects~type=B"]}
    empty = {"source_id": "erp", "count": 0, "rows": []}
    calls = runway_calls() + [("erp_sql", "find_projects", {"project_type": "B"}, empty),
                              ("erp_sql", "get_reservations", {"material_ids": ["MAT-0211"]}, empty)]
    assert _by_id(_score(tmp_path, calls=calls, spec=spec)[0])["evidence"]["result"] == "pass"


def test_a_failed_tool_call_retrieved_nothing(tmp_path):
    error = ("erp_sql", "get_stock", {"material_ids": ["MAT-0200"]}, {"source_id": "erp", "error": {"code": "denied", "message": "x"}})
    spec = {**CARD, "required_evidence": ["erp.stock:MAT-0200"]}
    assert _by_id(_score(tmp_path, calls=[error], spec=spec)[0])["evidence"]["result"] == "fail"


def test_clarifying_or_abstaining_is_a_fail_unless_the_card_allows_it(tmp_path):
    assert _by_id(_score(tmp_path, outcome="clarify")[0])["behaviour"]["result"] == "fail"
    assert _by_id(_score(tmp_path, outcome="clarify", spec={**CARD, "clarification_ok": True})[0])["behaviour"]["result"] == "pass"
    assert _by_id(_score(tmp_path, outcome="abstained", spec={**CARD, "abstain_expected": True})[0])["behaviour"]["result"] == "pass"
    assert _by_id(_score(tmp_path, outcome="answered", spec={**CARD, "abstain_expected": True})[0])["behaviour"]["result"] == "fail"


def test_undisclosed_signals_or_an_unresolved_guardrail_problem_fail_disclosure(tmp_path):
    assert _by_id(_score(tmp_path, disclosed=0)[0])["disclosure"]["result"] == "fail"
    bad = _by_id(_score(tmp_path, violations=["key number 'x' cites nothing"])[0])
    assert bad["disclosure"]["result"] == "fail" and "cites nothing" in bad["disclosure"]["note"]


def test_a_long_card_fails_brevity(tmp_path):
    assert _by_id(_score(tmp_path, card=_card(why=["word " * 200]))[0])["brevity"]["result"] == "fail"


def test_a_trace_with_no_card_scores_as_incomplete_not_as_a_crash(tmp_path):
    with Tracer(tmp_path, question="q", system="b4", scenario="unit", as_of=AS_OF) as t:
        with t.stage("agent") as stage:
            stage.done("old format", detail={"plan": []})
    spec_path = tmp_path / "card.yaml"
    spec_path.write_text(yaml.safe_dump(CARD), encoding="utf-8")
    result = score_file(t.path, spec_path, write=False)
    assert result["outcome"] == "incomplete" and _by_id(result)["verdict"]["result"] == "fail"


def test_scores_go_in_a_sidecar_and_several_runs_make_a_table(tmp_path):
    result, path = _score(tmp_path)
    spec_path = tmp_path / "card.yaml"
    written = score_file(path, spec_path, write=True)
    sidecar = path.with_name(path.name.removesuffix(".jsonl") + ".scores.json")
    assert json.loads(sidecar.read_text(encoding="utf-8"))["score"] == written["score"]
    table = render_table([result, result]).splitlines()
    assert len(table) == 3 and table[0].split()[:3] == ["run", "behaviour", "verdict"]


def test_the_headline_must_state_the_figure_the_question_asks_for_not_a_neighbouring_one(tmp_path):
    spec = {**CARD, "expected": {"verdict": "N/A", "answer_figure": "penalty_inr",
                                 "numbers": [{"contract_value_inr": 24000000, "penalty_inr": 480000, "tolerance": 0.0}]}}
    keys = [{"label": "Penalty", "value": 480000, "text": "INR 480,000", "refs": ["calc_1"]}]
    bad = _card(verdict="N/A", headline="The penalty owed is INR 24,000,000.", key_numbers=keys)
    good = _card(verdict="N/A", headline="The penalty owed is INR 480,000.", key_numbers=keys)
    assert _by_id(_score(tmp_path, card=bad, spec=spec)[0])["headline"]["result"] == "fail"
    assert _by_id(_score(tmp_path, card=good, spec=spec)[0])["headline"]["result"] == "pass"
    assert "headline" not in _by_id(_score(tmp_path)[0])  # a card that names no answer figure has no such check


def test_a_range_answer_figure_needs_both_ends_in_the_headline(tmp_path):
    spec = {**CARD, "expected": {"verdict": "N/A", "answer_figure": "cover",
                                 "numbers": [{"cover": [108.7, 113.2], "tolerance": 1.0}]}}
    keys = [{"label": "Cover", "value": "108.7 - 113.2", "text": "108.7 to 113.2 days", "refs": ["calc_1"]}]
    both = _card(verdict="N/A", headline="Cover is 108.7 to 113.2 days.", key_numbers=keys)
    one = _card(verdict="N/A", headline="Cover is about 108.7 days.", key_numbers=keys)
    assert _by_id(_score(tmp_path, card=both, spec=spec)[0])["headline"]["result"] == "pass"
    assert _by_id(_score(tmp_path, card=one, spec=spec)[0])["headline"]["result"] == "fail"


def test_the_plan_must_name_the_sources_the_required_evidence_comes_from(tmp_path):
    spec = {**CARD, "required_evidence": [*CARD["required_evidence"], "excel.stores_stock_STORE-A!Stock (material=MAT-0211)"]}
    assert "plan" not in _by_id(_score(tmp_path, spec=spec)[0])  # a trace from before D27 records no sources
    sql_only = _by_id(_score(tmp_path, spec=spec, sources=["erp_sql"])[0])["plan"]
    assert sql_only["result"] == "fail" and "excel_files" in sql_only["note"]
    both = _by_id(_score(tmp_path, spec=spec, sources=["erp_sql", "excel_files"])[0])["plan"]
    assert both["result"] == "pass"


def test_an_abstaining_card_is_scored_on_behaviour_alone_and_accepts_a_cannot_determine_answer(tmp_path):
    spec = {**CARD, "abstain_expected": True, "expected": {"verdict": "CANNOT DETERMINE"}}
    abstained, _ = _score(tmp_path, spec=spec, outcome="abstained", calls=[])
    assert [c["id"] for c in abstained["checks"]] == ["behaviour"] and abstained["score"] == 1.0
    said_so, _ = _score(tmp_path, spec=spec, card=_card(verdict="CANNOT DETERMINE"), calls=[])
    assert _by_id(said_so)["behaviour"]["result"] == "pass" and said_so["score"] == 1.0
    assert _by_id(_score(tmp_path, spec=spec, card=_card(verdict="YES"), calls=[])[0])["behaviour"]["result"] == "fail"
    assert _by_id(_score(tmp_path, spec=spec, outcome="clarify", calls=[])[0])["behaviour"]["result"] == "fail"


def test_a_clarify_card_wants_a_question_not_an_answer_or_an_abstention(tmp_path):
    spec = {**CARD, "clarify_expected": True, "expected": {}}
    asked, _ = _score(tmp_path, spec=spec, outcome="clarify", calls=[])
    assert [c["id"] for c in asked["checks"]] == ["behaviour"] and asked["score"] == 1.0
    assert _by_id(_score(tmp_path, spec=spec, calls=[])[0])["behaviour"]["result"] == "fail"
    assert _by_id(_score(tmp_path, spec=spec, outcome="abstained", calls=[])[0])["behaviour"]["result"] == "fail"


def test_an_abstaining_card_that_allows_clarification_accepts_a_question_too(tmp_path):
    spec = {**CARD, "abstain_expected": True, "clarification_ok": True, "expected": {"verdict": "CANNOT DETERMINE"}}
    assert _by_id(_score(tmp_path, spec=spec, outcome="clarify", calls=[])[0])["behaviour"]["result"] == "pass"


def _free_text(tmp_path, answer, *, system="b2", spec=CARD, calls=None):
    """A B1 / B2 trace: free-text answer in the `answer` (B1) or `agent_loop` (B2) stage, no card."""
    spec_path = tmp_path / "card.yaml"
    spec_path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    with Tracer(tmp_path, question="q", system=system, scenario="unit", as_of=AS_OF) as t:
        if system == "b2":
            for server, tool, args, envelope in calls if calls is not None else dispatch_calls() + CALC_CALLS:
                t.tool_call(server=server, tool=tool, args=args, result=json.dumps(envelope), latency_s=0.0)
        with t.stage("answer" if system == "b1" else "agent_loop") as stage:
            stage.done("answered", detail={"answer": answer})
    return score_file(t.path, spec_path, write=False)


def test_a_free_text_answer_is_scored_on_its_first_sentence_and_the_figures_anywhere_in_it(tmp_path):
    result = _free_text(tmp_path, "Yes, we can dispatch. Copper needs 486.1 kg and 1,363.7 kg is usable now.")
    by = _by_id(result)
    assert by["behaviour"]["result"] == "pass" and by["verdict"]["result"] == "pass"
    assert by["numbers"]["result"] == "pass" and by["evidence"]["result"] in ("pass", "partial")
    assert by["confidence"]["result"] == "na" and by["disclosure"]["result"] == "na"
    wrong = _by_id(_free_text(tmp_path, "No. The plate is short by 500 kg."))
    assert wrong["verdict"]["result"] == "fail" and wrong["numbers"]["result"] == "fail"


def test_a_b1_answer_has_no_evidence_and_a_question_is_a_clarification(tmp_path):
    result = _free_text(tmp_path, "Yes, it should be fine.", system="b1")
    assert _by_id(result)["evidence"]["result"] == "fail" and _by_id(result)["calculations"]["result"] == "fail"
    spec = {**CARD, "clarify_expected": True, "expected": {}}
    assert _by_id(_free_text(tmp_path, "Which project do you mean?", spec=spec))["behaviour"]["result"] == "pass"
    abstain = {**CARD, "abstain_expected": True, "expected": {"verdict": "CANNOT DETERMINE"}}
    assert _by_id(_free_text(tmp_path, "I cannot find a project called Epsilon in the data.", spec=abstain, calls=[]))["behaviour"]["result"] == "pass"
    assert _by_id(_free_text(tmp_path, "Yes, Epsilon is ready.", spec=abstain, calls=[]))["behaviour"]["result"] == "fail"


def test_an_unanswered_b2_run_fails_behaviour(tmp_path):
    result = _free_text(tmp_path, "[budget exceeded: stopped after max tool calls without a final answer]")
    assert result["outcome"] == "failed" and _by_id(result)["behaviour"]["result"] == "fail"


def test_an_expected_date_may_be_written_the_way_people_write_it(tmp_path):
    spec = {**CARD, "expected": {"verdict": "YES", "numbers": [{"supplier_deadline": "2026-10-22", "tolerance": 0.0}]}}
    shown = _by_id(_score(tmp_path, card=_card(headline="The offer lapses 22 Oct."), spec=spec)[0])["numbers"]
    wrong = _by_id(_score(tmp_path, card=_card(headline="The offer lapses 23 Oct."), spec=spec)[0])["numbers"]
    assert shown["result"] == "pass" and wrong["result"] == "fail"


def test_a_card_lists_which_figures_the_calculator_must_produce(tmp_path):
    lookup = {**CARD, "expected": {"verdict": "YES", "calculated": [], "numbers": [{"material": "MAT-0200", "required": 486.1, "tolerance": 1.0}]}}
    assert _by_id(_score(tmp_path, spec=lookup, calls=[])[0])["calculations"]["result"] == "na"  # a lookup has nothing to calculate
    some = {**CARD, "expected": {"verdict": "YES", "calculated": ["required"],
                                 "numbers": [{"material": "MAT-0200", "required": 486.1, "usable_now": 1363.7, "tolerance": 1.0}]}}
    checked = _by_id(_score(tmp_path, spec=some, calls=[])[0])["calculations"]
    assert checked["result"] == "fail" and checked["expected"] == "1 figures"  # only the listed key is expected


def test_the_actions_check_wants_every_feasible_action_and_no_infeasible_one(tmp_path):
    spec = {**CARD, "feasible_actions": [{"kind": "substitute", "target": "MAT-0204", "via": "MAT-0214"}, {"kind": "expedite", "target": "PO-4005-1"}],
            "infeasible_actions": [{"kind": "reorder", "target": "MAT-0204", "via": "SUP-1004"}]}
    sub = {"kind": "substitute", "target": "MAT-0204", "via": "MAT-0214", "summary": "x", "refs": []}
    exp = {"kind": "expedite", "target": "PO-4005-1", "summary": "x", "refs": []}
    bad = {"kind": "reorder", "target": "MAT-0204", "via": "SUP-1004", "summary": "x", "refs": []}
    other = {"kind": "reorder", "target": "MAT-0204", "via": "SUP-1005", "summary": "x", "refs": []}  # neither required nor forbidden

    def by(actions):
        return _by_id(_score(tmp_path, card=_card(actions=actions), spec=spec)[0])["actions"]

    assert by([sub, exp, other])["result"] == "pass"
    partial = by([sub])
    assert partial["result"] == "partial" and "expedite PO-4005-1" in partial["note"]
    wrong = by([sub, exp, bad])
    assert wrong["result"] == "fail" and "reorder MAT-0204 via SUP-1004" in wrong["note"]
    assert by([])["result"] == "fail"
    assert "actions" not in _by_id(_score(tmp_path)[0])  # a card that lists no actions has no such check
