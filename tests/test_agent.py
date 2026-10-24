"""B4 pipeline: deterministic stages on real data, and full runs with a scripted LLM against the real MCP servers.

No network and no real LLM. The scripted LLM replies per stage (matched by the '[stage: ...]' tag in each system
prompt); everything else - MCP servers, mappers, reconciler, calculator, verifier, tracing - is the real thing.
Needs the generated data (python tasks.py data).
"""

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from mrc.agent import calculator, orchestrator, verifier
from mrc.agent.config import load_config
from mrc.agent.mappers import EvidenceFactory, map_result
from mrc.agent.models import Computation, KeyNumber, Plan, PlanStep, Understanding
from mrc.agent.planner import validate
from mrc.agent.reconciler import Reconciled, missing, reconcile
from mrc.baselines import llm_client
from mrc.mcp_servers.doc_store import queries as dq
from mrc.mcp_servers.erp_sql import queries as eq
from mrc.mcp_servers.excel_files import queries as xq
from mrc.tracing import metrics
from mrc.tracing.tracer import Tracer

CFG, AS_OF = load_config(), "2026-10-19"
STORES = ("stores_stock_STORE-A", "stores_stock_STORE-B", "stores_stock_STORE-C")


# ---- helpers: evidence from real tool output, as a worker would have gathered it ------------------------------

def _evidence(calls):
    f, out = EvidenceFactory(), []
    for server, tool, args, env in calls:
        out += map_result(f, server, tool, args, json.dumps(env), "span")
    return out


def _excel(mats):
    return [("excel_files", "read_table", {"workbook": w}, xq.read_table(w, material_ids=mats)) for w in STORES]


def _runway_calls():
    m = ["MAT-0211"]
    return ([("erp_sql", "list_projects", {}, eq.list_projects("B")), ("erp_sql", "find_material", {}, eq.find_material("MS Plate")),
             ("erp_sql", "get_bom", {"project_id": "PRJ-1001"}, eq.get_bom("PRJ-1001")),
             ("erp_sql", "get_stock_bulk", {}, eq.get_stock_bulk(m)), ("erp_sql", "get_reservations_bulk", {}, eq.get_reservations_bulk(m)),
             ("erp_sql", "get_open_pos_bulk", {}, eq.get_open_pos_bulk(m))] + _excel(m))


def _dispatch_calls():
    bom = eq.get_bom("PRJ-1000")
    ids = [r["material_id"] for r in bom["rows"]]
    return ([("erp_sql", "get_project", {}, eq.get_project("PRJ-1000")), ("erp_sql", "get_bom", {"project_id": "PRJ-1000"}, bom),
             ("erp_sql", "get_stock_bulk", {}, eq.get_stock_bulk(ids)), ("erp_sql", "get_reservations_bulk", {}, eq.get_reservations_bulk(ids)),
             ("erp_sql", "get_open_pos_bulk", {}, eq.get_open_pos_bulk(ids))] + _excel(ids))


def _penalty_calls():
    return [("erp_sql", "get_project", {}, eq.get_project("PRJ-1000")),
            ("doc_store", "list_versions", {}, dq.list_versions("CTR-PRJ-1000")),
            ("doc_store", "get_clauses", {}, dq.get_clauses("CTR-PRJ-1000"))]


RUNWAY_U = Understanding(intent="runway", project_type="B", material="25mm MS plate")
DISPATCH_U = Understanding(intent="dispatch_readiness", project_id="PRJ-1000", project="Alpha")
PENALTY_U = Understanding(intent="penalty_exposure", project_id="PRJ-1000", contract_id="CTR-PRJ-1000", weeks_late=3)


def _compute(tmp_path, u, calls):
    rec = reconcile(_evidence(calls), AS_OF, CFG)
    with Tracer(tmp_path, question="q", system="t") as tracer:
        return rec, calculator.run(tracer, u, rec)


def _num(comp, label):
    return next(k.value for k in comp.key_numbers if k.label == label)


# ---- plan validator -------------------------------------------------------------------------------------------

CATALOG = {"erp_sql": [], "excel_files": [], "doc_store": [], "supply_calc": []}


def _plan(*sources):
    return Plan(steps=[PlanStep(id=f"s{i}", source=s, goal="g") for i, s in enumerate(sources, 1)])


def test_validator_rejects_a_stock_plan_that_skips_excel():
    problems = validate(_plan("erp_sql"), CATALOG, CFG.required_sources["runway"])
    assert problems == ["required source 'excel_files' is not in the plan"]
    assert validate(_plan("erp_sql", "excel_files"), CATALOG, CFG.required_sources["runway"]) == []


def test_validator_rejects_unknown_source_empty_plan_duplicate_ids_and_bad_dependency():
    assert any("unknown source 'emails'" in p for p in validate(_plan("emails"), CATALOG, []))
    assert validate(Plan(steps=[]), CATALOG, []) == ["the plan has no steps"]
    twice = Plan(steps=[PlanStep(id="s1", source="erp_sql", goal="g"), PlanStep(id="s1", source="erp_sql", goal="g")])
    assert "step ids are not unique" in validate(twice, CATALOG, [])
    dep = Plan(steps=[PlanStep(id="s1", source="erp_sql", goal="g", depends_on=["s9"])])
    assert any("unknown step 's9'" in p for p in validate(dep, CATALOG, []))


# ---- verifier ---------------------------------------------------------------------------------------------------

def test_verifier_catches_made_up_numbers_and_dates_but_allows_ids_names_and_rounding():
    comp = Computation(verdict="YES", calc_results=[], key_numbers=[
        KeyNumber(label="MAT-0211 MS Plate 25mm required", value=473.7, unit="kg", text="473.7 kg"),
        KeyNumber(label="days of cover", value=113.15, text="113.2 days"),
        KeyNumber(label="Dispatch", value="2026-12-01", text="2026-12-01")])
    nums, dates = verifier.allowed(comp, [], [])
    assert verifier.unsupported("MAT-0211 needs 473.7 kg of 25mm plate by 2026-12-01; cover is 113.2 days.", nums, dates) == []
    assert verifier.unsupported("About 120 days of cover.", nums, dates) == ["120"]
    assert verifier.unsupported("Dispatch by 2026-11-30.", nums, dates) == ["2026-11-30"]
    assert verifier.unsupported("Needs 474 kg.", nums, dates) == ["474"]  # misquoted beyond rounding


# ---- mappers / reconciler ---------------------------------------------------------------------------------------

def test_reconciler_lists_the_stores_sheet_conflict_with_the_rule_and_conservative_value():
    rec = reconcile(_evidence(_runway_calls()), AS_OF, CFG)
    (conflict,) = rec.conflicts
    assert (conflict.attribute, conflict.entity) == ("on_hand_qty", {"material_id": "MAT-0211", "store_id": "STORE-A"})
    assert conflict.value_used == 310.0 and conflict.range == [310.0, 358.9]
    assert {v["source"] for v in conflict.values} == {"erp_sql", "excel_files"} and "lower on-hand" in conflict.rule_applied
    assert any("STORE-B, STORE-C state no unit" in c for c in rec.caveats)


def test_reconciler_leaves_the_duplicate_po_line_out_and_lists_it():
    rec = reconcile(_evidence(_dispatch_calls()), AS_OF, CFG)
    lines = {ln["po_line_id"]: ln for ln in rec.inbound["MAT-0200"]}
    assert lines["PO-4000-1"]["duplicate_of"] is None and lines["PO-4000-1-DUP"]["duplicate_of"] == "PO-4000-1"
    dup = next(c for c in rec.conflicts if c.attribute == "open_po_line")
    assert dup.value_used == 224.9 and dup.range == [224.9, 905.9]
    assert any(c.startswith("Stale record: ERP stock for MAT-0200 in STORE-A") for c in rec.caveats)


def test_reconciler_uses_only_governing_contract_terms():
    rec = reconcile(_evidence(_penalty_calls()), AS_OF, CFG)
    assert rec.contract["contract_dispatch_date"]["value"] == "2026-11-22" and rec.contract["contract_dispatch_date"]["version"] == 2
    assert rec.contract["penalty_cap_pct"]["value"] == 5.0 and "penalty_rate_pct_per_week" not in rec.contract  # v1's rate is superseded
    assert rec.contract["contract_value"]["value"] == 24_000_000.0 and rec.contract["contract_value"]["version"] == 1
    assert any("supersedes clause(s) 2.1, 4.1, 4.2" in n for n in rec.notes) and rec.caveats == []


def test_missing_names_what_the_next_stage_needs():
    empty = Reconciled(as_of=AS_OF)
    assert "no evidence from excel_files" in missing(RUNWAY_U, empty, CFG)
    erp_only = reconcile(_evidence([c for c in _dispatch_calls() if c[0] == "erp_sql"]), AS_OF, CFG)
    assert missing(DISPATCH_U, erp_only, CFG) == ["no evidence from excel_files"]
    assert missing(DISPATCH_U, reconcile(_evidence(_dispatch_calls()), AS_OF, CFG), CFG) == []
    assert any("governing contract value" in g for g in missing(PENALTY_U, empty, CFG))


# ---- calculator recipes reproduce the scenario cards -----------------------------------------------------------------

def test_runway_matches_the_qf2_sql_excel_card(tmp_path):
    rec, comp = _compute(tmp_path, RUNWAY_U, _runway_calls())
    assert comp.verdict == "YES" and comp.complete
    assert _num(comp, "MAT-0211 usable now (lower)") == pytest.approx(1197.6) and _num(comp, "MAT-0211 usable now (higher)") == pytest.approx(1246.5)
    assert _num(comp, "MAT-0211 days of cover (low)") == pytest.approx(108.7, abs=0.05)
    assert _num(comp, "MAT-0211 days of cover (high)") == pytest.approx(113.2, abs=0.06)
    assert _num(comp, "Days to the milestone") == 43
    assert any("assumed rate, not historical consumption" in n for n in comp.notes)
    assert {c.tool for c in comp.calc_results} >= {"explode_requirements", "availability_waterfall", "days_between", "days_of_cover"}


def test_dispatch_readiness_matches_the_corrected_qf1_card(tmp_path):
    rec, comp = _compute(tmp_path, DISPATCH_U, _dispatch_calls())
    assert comp.verdict == "YES" and _num(comp, "Materials checked") == 13 and _num(comp, "Materials with a shortfall") == 0
    waterfalls = [c for c in comp.calc_results if c.tool == "availability_waterfall"]
    by_inbound = {(c.result["usable_now"], c.result["inbound_by_needed_by"]) for c in waterfalls}
    assert (1363.7, 224.9) in by_inbound  # MAT-0200: Alpha's own reservation not deducted; duplicate line left out
    assert (342.9, 80.1) in by_inbound  # MAT-0202: Gamma's reservation deducted; only the unreceived remainder counts
    with_dup = [c for c in waterfalls if any(ln["po_line_id"] == "PO-4000-1-DUP" for ln in c.args["inbound"])]
    assert len(with_dup) == 1 and with_dup[0].result["inbound_by_needed_by"] == 905.9  # only the best-case recalculation


def test_penalty_matches_the_qf1_penalty_card(tmp_path):
    rec, comp = _compute(tmp_path, PENALTY_U, _penalty_calls())
    assert comp.verdict == "N/A"
    assert _num(comp, "Penalty") == 480_000 and _num(comp, "Penalty rate") == 2.0 and _num(comp, "Cap amount") == 1_200_000
    assert _num(comp, "Contract dispatch date") == "2026-11-22"
    (calc_call,) = comp.calc_results
    assert calc_call.tool == "contract_penalty" and calc_call.args["schedule"][2] == {"min_weeks": 3, "pct": 2.0}


def test_calculator_without_evidence_cannot_determine_and_invents_nothing(tmp_path):
    for u in (RUNWAY_U, DISPATCH_U, PENALTY_U):
        comp = calculator.run(Tracer(tmp_path, question="q", system="t"), u, Reconciled(as_of=AS_OF))
        assert comp.verdict == "CANNOT DETERMINE" and not comp.complete and comp.key_numbers == [] and comp.notes


def test_confidence_rubric():
    clean = Reconciled(as_of=AS_OF)
    ok = Computation(verdict="YES", key_numbers=[], calc_results=[])
    assert orchestrator.confidence_level(clean, ok, [], False) == "HIGH"
    assert orchestrator.confidence_level(clean, ok, ["no evidence from excel_files"], False) == "LOW"
    assert orchestrator.confidence_level(clean, ok, [], True) == "LOW"
    assert orchestrator.confidence_level(clean, Computation(verdict="CANNOT DETERMINE", key_numbers=[], calc_results=[]), [], False) == "LOW"
    with_conflict = Reconciled(as_of=AS_OF, caveats=["Stale record"])
    assert orchestrator.confidence_level(with_conflict, ok, [], False) == "MEDIUM"
    assert orchestrator.confidence_level(Reconciled(as_of=AS_OF, notes=["an amendment applies"]), ok, [], False) == "HIGH"


# ---- full pipeline, scripted LLM, real MCP servers ---------------------------------------------------------------------

class ScriptedLLM:
    """Stands in for the OpenAI client. script: stage tag -> list of replies (consumed in order; the last one repeats).
    A reply is a JSON string / text, a list of (tool, args) for a worker's tool round, or a function(request)->str."""

    def __init__(self, script):
        self.script, self.tags = {k: list(v) if isinstance(v, list) else [v] for k, v in script.items()}, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def with_options(self, **kw):
        return self

    def _create(self, **kw):
        tag = re.match(r"\[stage: ([\w ]+)\]", kw["messages"][0]["content"]).group(1)
        self.tags.append(tag)
        replies = self.script[tag]
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if callable(reply):
            reply = reply(kw)
        calls = None
        if isinstance(reply, list):
            calls = [SimpleNamespace(id=f"call_{i}", function=SimpleNamespace(name=n, arguments=json.dumps(a)),
                                     model_dump=(lambda i=i, n=n, a=a: {"id": f"call_{i}", "type": "function",
                                                                         "function": {"name": n, "arguments": json.dumps(a)}}))
                     for i, (n, a) in enumerate(reply)]
        message = SimpleNamespace(content=None if calls else reply, tool_calls=calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if calls else "stop")],
                               usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10))


def _json(**kw):
    return json.dumps(kw)


def _plan_json(*sources):
    return _json(assumptions=[], steps=[{"id": f"s{i}", "source": s, "goal": f"get {s} data", "depends_on": [],
                                          "evidence_needed": []} for i, s in enumerate(sources, 1)])


def _compose(request):
    """A faithful Composer: quotes only the numbers it is given."""
    payload = json.loads(request["messages"][1]["content"])
    nums = payload["key_numbers"][:3]
    prefix = f"Verdict {payload['verdict']}: " if "verdict" in payload else ""
    return _json(headline=prefix + "; ".join(k["text"] for k in nums), why=[k["label"] + " " + k["text"] for k in nums[:2]])


def _tools(*pairs):
    return list(pairs)


def run_agent(tmp_path, monkeypatch, script, question="q"):
    llm = ScriptedLLM({"composer": _compose, **script})
    monkeypatch.setattr(llm_client, "client", lambda: llm)
    with Tracer(tmp_path, question=question, system="b4", as_of=AS_OF) as tracer:
        outcome = asyncio.run(orchestrator.run(question, tracer, AS_OF, CFG))
    return outcome, metrics.load_events(tracer.path), llm


def _xl_reads(ids):
    return [("read_table", {"workbook": w, "material_ids": ids}) for w in STORES]


def test_runway_end_to_end_surfaces_the_excel_conflict(tmp_path, monkeypatch):
    ids = ["MAT-0211"]
    outcome, events, llm = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="runway", project=None, project_type="b", material="25mm MS plate", weeks_late=None, assumptions=[]),
        "planner": _plan_json("erp_sql", "excel_files"),
        "worker erp_sql": [_tools(("list_projects", {"project_type": "B"}), ("find_material", {"query": "MS Plate"}),
                                  ("get_bom", {"project_id": "PRJ-1001"}), ("get_stock_bulk", {"material_ids": ids}),
                                  ("get_reservations_bulk", {"material_ids": ids}), ("get_open_pos_bulk", {"material_ids": ids})), "DONE"],
        "worker excel_files": [_tools(("list_workbooks", {}), *_xl_reads(ids)), "DONE"],
    })
    card = outcome.card
    assert outcome.kind == "card" and card.verdict == "YES" and card.confidence == "MEDIUM"
    assert any("on_hand_qty MAT-0211 STORE-A: erp_sql 358.9 vs excel_files 310" in c and "Used 310" in c for c in card.conflicts_and_caveats)
    assert next(k.value for k in card.key_numbers if k.label == "MAT-0211 usable now (lower)") == pytest.approx(1197.6)
    stages = [e["span"] for e in events if e["event"] == "stage_start"]
    assert stages == ["setup.1", "gatekeeper.1", "planner.1", "worker_erp_sql.1", "worker_excel_files.1", "reconciler.1",
                      "calculator.1", "composer.1", "verifier.1"]
    m = metrics.compute(events)
    assert m["status"] == "ok" and m["totals"]["repairs"] == 0 and m["totals"]["replans"] == 0 and m["totals"]["tool_errors"] == 0
    assert all(e.tool_call_span for e in outcome.evidence)  # every evidence item points back at a traced call


def test_dispatch_end_to_end_leaves_out_the_duplicate_po_line(tmp_path, monkeypatch):
    ids = [r["material_id"] for r in eq.get_bom("PRJ-1000")["rows"]]
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="dispatch_readiness", project="Alpha", project_type=None, material=None, weeks_late=None, assumptions=[]),
        "planner": _plan_json("erp_sql", "excel_files"),
        "worker erp_sql": [_tools(("get_project", {"project_id": "PRJ-1000"}), ("get_bom", {"project_id": "PRJ-1000"}),
                                  ("get_stock_bulk", {"material_ids": ids}), ("get_reservations_bulk", {"material_ids": ids}),
                                  ("get_open_pos_bulk", {"material_ids": ids})), "DONE"],
        "worker excel_files": [_tools(*_xl_reads(ids)), "DONE"],
    })
    card = outcome.card
    assert card.verdict == "YES" and card.confidence == "MEDIUM"
    assert [c.attribute for c in outcome.conflicts] == ["open_po_line"]
    assert any("PO-4000-1" in c and "possible duplicate" in c for c in card.conflicts_and_caveats)
    assert any(k.label == "Materials checked" and k.value == 13 for k in card.key_numbers)


def test_penalty_end_to_end_uses_the_governing_amendment(tmp_path, monkeypatch):
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="penalty_exposure", project="Alpha", project_type=None, material=None, weeks_late=3, assumptions=[]),
        "planner": _plan_json("erp_sql", "doc_store"),
        "worker erp_sql": [_tools(("get_project", {"project_id": "PRJ-1000"})), "DONE"],
        "worker doc_store": [_tools(("list_versions", {"contract_id": "CTR-PRJ-1000"}), ("get_clauses", {"contract_id": "CTR-PRJ-1000"})), "DONE"],
    })
    card = outcome.card
    assert card.verdict == "N/A" and card.confidence == "HIGH"
    assert next(k.value for k in card.key_numbers if k.label == "Penalty") == 480_000
    assert any("Amendment No. 1" in c for c in card.conflicts_and_caveats)
    (calc_call,) = outcome.calc_results
    assert calc_call.tool == "contract_penalty" and calc_call.result["penalty_amount"] == 480_000


def test_a_plan_without_excel_is_rejected_and_repaired(tmp_path, monkeypatch):
    ids = ["MAT-0211"]
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="runway", project=None, project_type="B", material="MS plate", weeks_late=None, assumptions=[]),
        "planner": [_plan_json("erp_sql"), _plan_json("erp_sql", "excel_files")],
        "worker erp_sql": [_tools(("list_projects", {"project_type": "B"}), ("find_material", {"query": "MS Plate"}),
                                  ("get_bom", {"project_id": "PRJ-1001"}), ("get_stock_bulk", {"material_ids": ids}),
                                  ("get_reservations_bulk", {"material_ids": ids}), ("get_open_pos_bulk", {"material_ids": ids})), "DONE"],
        "worker excel_files": [_tools(*_xl_reads(ids)), "DONE"],
    })
    repairs = [e for e in events if e["event"] == "repair"]
    assert len(repairs) == 1 and "required source 'excel_files' is not in the plan" in repairs[0]["reason"]
    plan_end = next(e for e in events if e["event"] == "stage_end" and e["stage"] == "planner")
    assert {s["source"] for s in plan_end["detail"]["plan"]["steps"]} == {"erp_sql", "excel_files"}
    assert outcome.card.verdict == "YES"


def test_missing_evidence_triggers_a_replan_and_then_succeeds(tmp_path, monkeypatch):
    ids = ["MAT-0211"]
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="runway", project=None, project_type="B", material="MS plate", weeks_late=None, assumptions=[]),
        "planner": _plan_json("erp_sql", "excel_files"),
        "worker erp_sql": [_tools(("list_projects", {"project_type": "B"}), ("find_material", {"query": "MS Plate"}),
                                  ("get_bom", {"project_id": "PRJ-1001"})), "DONE",  # attempt 1: forgets the stock calls
                           _tools(("get_stock_bulk", {"material_ids": ids}), ("get_reservations_bulk", {"material_ids": ids}),
                                  ("get_open_pos_bulk", {"material_ids": ids})), "DONE"],
        "worker excel_files": [_tools(*_xl_reads(ids)), "DONE", "DONE"],
    })
    (replan,) = [e for e in events if e["event"] == "replan"]
    assert "stock rows for MAT-0211" in replan["reason"]
    reconciles = [e for e in events if e["event"] == "stage_end" and e["stage"] == "reconciler"]
    assert [r["decision"] for r in reconciles] == ["replan", "continue"]
    assert outcome.card.verdict == "YES" and outcome.card.not_verified == []


def test_evidence_that_never_arrives_gives_a_low_confidence_answer_not_a_guess(tmp_path, monkeypatch):
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="runway", project=None, project_type="B", material="MS plate", weeks_late=None, assumptions=[]),
        "planner": _plan_json("erp_sql", "excel_files"),
        "worker erp_sql": "DONE", "worker excel_files": "DONE",  # workers never call a tool
    })
    card = outcome.card
    assert card.verdict == "CANNOT DETERMINE" and card.confidence == "LOW" and card.key_numbers == []
    assert card.not_verified and len([e for e in events if e["event"] == "replan"]) == CFG.budget.max_replans


def test_out_of_scope_question_abstains_without_retrieving(tmp_path, monkeypatch):
    outcome, events, llm = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="other", project=None, project_type=None, material=None, weeks_late=None, assumptions=[])})
    assert outcome.kind == "abstain" and "dispatch readiness" in outcome.message
    assert "planner" not in llm.tags and not any(e["event"] == "tool_call" for e in events)
    assert next(e for e in events if e["event"] == "stage_end" and e["stage"] == "gatekeeper")["decision"] == "abstain"


def test_missing_project_and_missing_weeks_ask_a_clarifying_question(tmp_path, monkeypatch):
    outcome, _, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="dispatch_readiness", project=None, project_type=None, material=None, weeks_late=None, assumptions=[])})
    assert outcome.kind == "clarify" and outcome.message == "Which project do you mean?"
    outcome, _, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="penalty_exposure", project="Alpha", project_type=None, material=None, weeks_late=None, assumptions=[])})
    assert outcome.kind == "clarify" and "how many weeks late" in outcome.message.lower()
    outcome, _, _ = run_agent(tmp_path, monkeypatch, {
        "gatekeeper": _json(intent="dispatch_readiness", project="Zulu", project_type=None, material=None, weeks_late=None, assumptions=[])})
    assert outcome.kind == "abstain" and "Zulu" in outcome.message


def _penalty_script(composer):
    return {"gatekeeper": _json(intent="penalty_exposure", project="Alpha", project_type=None, material=None, weeks_late=3, assumptions=[]),
            "planner": _plan_json("erp_sql", "doc_store"),
            "worker erp_sql": [_tools(("get_project", {"project_id": "PRJ-1000"})), "DONE"],
            "worker doc_store": [_tools(("list_versions", {"contract_id": "CTR-PRJ-1000"}), ("get_clauses", {"contract_id": "CTR-PRJ-1000"})), "DONE"],
            "composer": composer}


def test_unsupported_number_in_the_wording_is_repaired_once(tmp_path, monkeypatch):
    bad = _json(headline="The penalty is INR 500000 for three weeks.", why=[])
    outcome, events, _ = run_agent(tmp_path, monkeypatch, _penalty_script([bad, _compose]))
    repairs = [e for e in events if e["event"] == "repair"]
    assert len(repairs) == 1 and "500000" in repairs[0]["reason"]
    assert [e["decision"] for e in events if e["event"] == "stage_end" and e["stage"] == "verifier"] == ["repair", "continue"]
    assert "500000" not in outcome.card.headline and "480,000" in outcome.card.headline


def test_wording_that_stays_unsupported_is_replaced_by_a_template(tmp_path, monkeypatch):
    bad = _json(headline="The penalty is INR 500000.", why=["Roughly 7 weeks."])
    outcome, events, _ = run_agent(tmp_path, monkeypatch, _penalty_script([bad]))
    assert outcome.card.headline.startswith("Verdict: N/A") and "480,000" in outcome.card.headline and outcome.card.why == []
    assert any("replaced by a template" in c for c in outcome.card.conflicts_and_caveats)
    assert outcome.card.verdict == "N/A"  # the verdict and numbers never depended on the model's text


def test_invalid_json_from_a_stage_is_repaired_once(tmp_path, monkeypatch):
    good = _json(intent="other", project=None, project_type=None, material=None, weeks_late=None, assumptions=[])
    outcome, events, _ = run_agent(tmp_path, monkeypatch, {"gatekeeper": ["I think this is about stock", good]})
    assert outcome.kind == "abstain"
    (repair,) = [e for e in events if e["event"] == "repair"]
    assert "_Raw reply was invalid" in repair["reason"]


def test_tool_call_budget_is_enforced(tmp_path, monkeypatch):
    ids = ["MAT-0211"]
    tight = CFG.model_copy(update={"budget": CFG.budget.model_copy(update={"max_tool_calls": 3})})
    llm = ScriptedLLM({"composer": _compose,
                       "gatekeeper": _json(intent="runway", project=None, project_type="B", material="MS plate", weeks_late=None, assumptions=[]),
                       "planner": _plan_json("erp_sql", "excel_files"),
                       "worker erp_sql": [_tools(("list_projects", {"project_type": "B"}), ("find_material", {"query": "MS Plate"}),
                                                 ("get_bom", {"project_id": "PRJ-1001"}), ("get_stock_bulk", {"material_ids": ids}),
                                                 ("get_reservations_bulk", {"material_ids": ids})), "DONE"],
                       "worker excel_files": "DONE"})
    monkeypatch.setattr(llm_client, "client", lambda: llm)
    with Tracer(tmp_path, question="q", system="b4", as_of=AS_OF) as tracer:
        outcome = asyncio.run(orchestrator.run("q", tracer, AS_OF, tight))
    events = metrics.load_events(tracer.path)
    worker_end = next(e for e in events if e["event"] == "stage_end" and e["stage"] == "worker_erp_sql")
    assert worker_end["decision"] == "budget_exceeded" and outcome.card.confidence == "LOW"
    assert any("Partial answer" in c for c in outcome.card.conflicts_and_caveats)
    assert metrics.compute(events)["totals"]["tool_calls"] <= 3 + len([c for c in outcome.calc_results])  # + traced supply_calc calls


def test_gatekeeper_finds_a_project_the_model_quoted_loosely(tmp_path, monkeypatch):
    # the model returned "Project Alpha"; the ERP calls it "Alpha"
    outcome, events, _ = run_agent(tmp_path, monkeypatch, _penalty_script(_compose) | {
        "gatekeeper": _json(intent="penalty_exposure", project="Project Alpha", project_type=None, material=None, weeks_late=3, assumptions=[])})
    assert outcome.kind == "card" and outcome.card.verdict == "N/A"
    queries = [e["args"]["query"] for e in events if e["event"] == "tool_call" and e["tool"] == "find_project"]
    assert queries == ["Project Alpha", "Alpha"]


def test_headline_must_state_the_answer_figure(tmp_path, monkeypatch):
    vague = _json(headline="A penalty applies under the amended terms.", why=[])
    outcome, events, _ = run_agent(tmp_path, monkeypatch, _penalty_script([vague, _compose]))
    (repair,) = [e for e in events if e["event"] == "repair"]
    assert "the headline must state 480,000 INR" in repair["reason"]
    assert "480,000 INR" in outcome.card.headline


def test_composer_is_not_shown_n_a_as_a_verdict_but_is_told_the_figure(tmp_path, monkeypatch):
    seen = []

    def spy(request):
        seen.append(json.loads(request["messages"][1]["content"]))
        return _compose(request)

    run_agent(tmp_path, monkeypatch, _penalty_script(spy))
    assert "verdict" not in seen[0] and seen[0]["answer_type"] == "a quantity, not a yes/no"
    assert seen[0]["must_state_in_headline"] == "480,000 INR"
