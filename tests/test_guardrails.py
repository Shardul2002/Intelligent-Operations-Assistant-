"""Guardrails: what the agent hands in must trace to results it was shown. Pure code, no LLM."""

from mrc.agent.guardrails import Provenance, SignalBook, check_answer, check_calc_args
from mrc.agent.models import Disclosure, KeyNumber, Signal, Submission

CONTEXT = "Can we dispatch by 22 Nov? 2026-10-19"


def _seen():
    seen = Provenance()
    seen.add("call_1", '{"rows": [{"material_id": "MAT-0200", "qty": 1363.7, "due": "2026-11-22"}]}')
    seen.add("calc_1", '{"result": {"total": 1588.6}}')
    return seen


def _sub(**kw):
    base = dict(verdict="YES", confidence="HIGH",
                key_numbers=[KeyNumber(label="usable", value=1588.6, text="1,588.6 kg", refs=["calc_1"])])
    return Submission(**{**base, **kw})


def test_calc_inputs_copied_from_results_pass():
    assert check_calc_args({"qty": 1363.7, "end": "2026-11-22"}, _seen(), CONTEXT) == []


def test_calc_input_typed_in_by_the_model_is_refused():
    assert check_calc_args({"qty": 999}, _seen(), CONTEXT) == ["number 999 (in `qty`) appears in no tool result"]
    assert check_calc_args({"end": "2026-12-01"}, _seen(), CONTEXT) == ["date 2026-12-01 (in `end`) appears in no tool result"]


def test_numbers_and_the_as_of_date_in_the_question_need_no_tool_result():
    assert check_calc_args({"days": 22, "as_of": "2026-10-19"}, _seen(), CONTEXT) == []


def test_answer_whose_number_is_in_the_cited_calculation_is_accepted():
    assert check_answer(_sub(), _seen(), {}) == []


def test_key_number_that_is_not_in_its_citation_is_refused_as_mental_arithmetic():
    sub = _sub(key_numbers=[KeyNumber(label="gap", value=42.0, text="42 kg", refs=["calc_1"])])
    (problem,) = check_answer(sub, _seen(), {})
    assert "'gap' = 42" in problem and "supply_calc" in problem


def test_key_number_without_or_with_unknown_refs_is_refused():
    no_refs = _sub(key_numbers=[KeyNumber(label="x", value=1.0, text="1", refs=[])])
    unknown = _sub(key_numbers=[KeyNumber(label="x", value=1.0, text="1", refs=["calc_9"])])
    assert "cites nothing" in check_answer(no_refs, _seen(), {})[0]
    assert "calc_9, which do not exist; the results so far are: calc_1, call_1" in check_answer(unknown, _seen(), {})[0]


def test_a_ref_written_as_the_tag_is_shown_is_accepted():
    sub = _sub(key_numbers=[KeyNumber(label="usable", value=1588.6, text="1,588.6 kg", refs=["[calc_1]", " call_1 "])])
    assert sub.key_numbers[0].refs == ["calc_1", "call_1"] and check_answer(sub, _seen(), {}) == []


def test_a_date_key_number_is_not_checked_as_arithmetic():
    sub = _sub(key_numbers=[KeyNumber(label="dispatch", value="2026-11-22", text="22 Nov", refs=["call_1"])])
    assert check_answer(sub, _seen(), {}) == []


SIGNAL = Signal(kind="stale_record", key="erp_sql", summary="1 erp_sql record(s) not updated within 7 days.")


def test_every_detected_signal_must_be_disclosed_by_id_with_a_handling():
    assert "sig_1 [stale_record] is not disclosed" in check_answer(_sub(confidence="MEDIUM"), _seen(), {"sig_1": SIGNAL})[0]
    ok = _sub(confidence="MEDIUM", disclosed=[Disclosure(signal_id="sig_1", handling="used the system value, stated its date")])
    assert check_answer(ok, _seen(), {"sig_1": SIGNAL}) == []
    blank = _sub(confidence="MEDIUM", disclosed=[Disclosure(signal_id="sig_1", handling=" ")])
    assert "says nothing" in check_answer(blank, _seen(), {"sig_1": SIGNAL})[0]
    invented = _sub(disclosed=[Disclosure(signal_id="sig_7", handling="x")])
    assert "sig_7, which is not a detected signal" in check_answer(invented, _seen(), {})[0]


def test_a_signal_keeps_its_id_as_it_grows_and_is_shown_to_the_agent_once():
    book = SignalBook()
    grown = SIGNAL.model_copy(update={"summary": "2 erp_sql record(s) not updated within 7 days."})
    other = Signal(kind="unit_missing", key="excel_files", summary="no unit")
    assert [i for i, _ in book.update([SIGNAL])] == ["sig_1"]
    assert [i for i, _ in book.update([grown, other])] == ["sig_2"]  # sig_1 was shown already
    assert book.current["sig_1"].summary.startswith("2 erp_sql")


def _quantity(*marks):
    numbers = [KeyNumber(label=f"n{i}", value=1588.6, text="1,588.6 kg", refs=["calc_1"], headline=m) for i, m in enumerate(marks)]
    return _sub(verdict="N/A", key_numbers=numbers)


def test_a_quantity_answer_must_mark_exactly_the_figure_that_answers_the_question():
    assert check_answer(_quantity(True, False), _seen(), {}) == []
    assert "must mark the key number that IS the answer" in check_answer(_quantity(False, False), _seen(), {})[0]
    assert "2 key numbers are marked headline" in check_answer(_quantity(True, True), _seen(), {})[0]


def test_a_yes_no_answer_may_mark_none_but_not_two():
    assert check_answer(_sub(), _seen(), {}) == []  # the default answer marks nothing
    two = [KeyNumber(label=x, value=1588.6, text="1,588.6", refs=["calc_1"], headline=True) for x in "ab"]
    assert "2 key numbers are marked headline" in check_answer(_sub(key_numbers=two), _seen(), {})[0]


def test_a_key_numbers_text_must_be_a_readable_figure_not_a_result_object():
    blob = KeyNumber(label="cover", value=113.15, text='{"days_low": 113.15, "days_high": 175.2}', refs=["calc_1"])
    sentence = KeyNumber(label="cover", value=1588.6, text="about 1,588.6 kg of usable stock across the three stores", refs=["calc_1"])
    assert "text must be the figure as a person would say it" in check_answer(_sub(key_numbers=[blob]), _seen(), {})[0]
    assert "text must be the figure" in check_answer(_sub(key_numbers=[sentence]), _seen(), {})[0]
    assert check_answer(_sub(), _seen(), {}) == []  # "1,588.6 kg" is fine


def test_high_confidence_is_refused_while_a_stale_or_disagreeing_signal_is_detected():
    disclosed = [Disclosure(signal_id="sig_1", handling="used the system value")]
    problems = check_answer(_sub(confidence="HIGH", disclosed=disclosed), _seen(), {"sig_1": SIGNAL})
    assert len(problems) == 1 and "stale_record" in problems[0] and "MEDIUM at most" in problems[0]
    assert check_answer(_sub(confidence="MEDIUM", disclosed=disclosed), _seen(), {"sig_1": SIGNAL}) == []
    dup = Signal(kind="possible_duplicate", key="PO-1", summary="two lines")  # a duplicate does not cap confidence
    assert check_answer(_sub(confidence="HIGH", disclosed=[Disclosure(signal_id="sig_1", handling="counted once")]), _seen(), {"sig_1": dup}) == []


# ---- actions (FR-A) ----

def _option(kind="substitute", feasible=True):
    from mrc.agent.models import CalcResult

    return CalcResult(id="calc_2", tool="evaluate_option", args={}, result={
        "kind": kind, "feasible": feasible, "violations": [] if feasible else ["arrives late"], "gap_closed": 95.6, "arrives_on": "2026-10-19"})


def _with_option(**kw):
    seen = _seen()
    seen.add("calc_2", '{"result": {"kind": "substitute", "feasible": true, "gap_closed": 95.6, "arrives_on": "2026-10-19", "act_by": "2026-10-22"}}')
    seen.add("calc_3", '{"result": {"exposure": 300000.0}}')
    return seen


def _action(**kw):
    from mrc.agent.models import Action

    base = dict(kind="substitute", target="MAT-0204", via="MAT-0214", summary="Use the approved substitute: it closes 95.6.", refs=["calc_2"])
    return Action(**{**base, **kw})


def _plan(**kw):
    from mrc.agent.models import DoNothing

    base = dict(verdict="NO", actions=[_action()], do_nothing=DoNothing(summary="Doing nothing costs 300000.", refs=["calc_3"]))
    return _sub(**{**base, **kw})


def test_a_feasible_cited_action_with_do_nothing_is_accepted():
    assert check_answer(_plan(), _with_option(), {}, [_option()]) == []


def test_an_action_the_evaluation_says_is_infeasible_is_refused():
    problems = check_answer(_plan(), _with_option(), {}, [_option(feasible=False)])
    assert len(problems) == 1 and "never recommend an action the evaluation says is infeasible" in problems[0]
    assert "another kind of action" in check_answer(_plan(actions=[_action(kind="expedite")]), _with_option(), {}, [_option("substitute")])[0]


def test_an_action_must_cite_an_evaluation_that_exists():
    assert "must cite the evaluate_option result" in check_answer(_plan(actions=[_action(refs=[])]), _with_option(), {}, [_option()])[0]
    assert "calc_9 do not exist" in check_answer(_plan(actions=[_action(refs=["calc_9"])]), _with_option(), {}, [_option()])[0]
    assert "cites no evaluate_option result" in check_answer(_plan(actions=[_action(refs=["call_1"])]), _with_option(), {}, [_option()])[0]


def test_figures_and_the_act_by_date_in_an_action_must_come_from_what_it_cites():
    bad = check_answer(_plan(actions=[_action(summary="Closes 100 pcs.")]), _with_option(), {}, [_option()])
    assert "states 100" in bad[0]
    assert check_answer(_plan(actions=[_action(act_by="2026-10-22")]), _with_option(), {}, [_option()]) == []
    assert "act_by" not in " ".join(check_answer(_plan(actions=[_action(act_by="2026-10-22")]), _with_option(), {}, [_option()]))
    assert "gives the date to act by as 2026-11-30" in check_answer(_plan(actions=[_action(act_by="2026-11-30")]), _with_option(), {}, [_option()])[0]


def test_actions_need_the_cost_of_doing_nothing_and_a_no_or_at_risk_needs_actions_or_an_escalation():
    assert "also say what doing nothing costs" in check_answer(_plan(do_nothing=None), _with_option(), {}, [_option()])[0]
    bare = check_answer(_sub(verdict="NO", actions=[]), _seen(), {}, [])
    assert "list the feasible actions, or say in escalation, in a sentence, why none is feasible" in bare[0]
    assert check_answer(_sub(verdict="NO", actions=[], escalation="Operations Head to decide"), _seen(), {}, []) == []
    assert check_answer(_sub(verdict="YES"), _seen(), {}, []) == []  # a covered project needs no action
    wrong_do_nothing = _plan(do_nothing=__import__("mrc.agent.models", fromlist=["DoNothing"]).DoNothing(summary="Costs 999999.", refs=["calc_3"]))
    assert "do_nothing must cite the result its exposure comes from; 999999 is not in it" in check_answer(wrong_do_nothing, _with_option(), {}, [_option()])[0]


def test_a_name_in_the_assumptions_or_an_action_that_no_result_contains_is_refused():
    seen = _with_option()
    seen.add("call_2", '{"rows": [{"supplier": "Apex Cables"}]}')
    seen.add_text("question", "Which supplier is worst?")
    bad = check_answer(_sub(assumptions=["Apex Components is the supplier meant."]), seen, {})
    assert len(bad) == 1 and "Apex Components appear in no result" in bad[0]
    assert check_answer(_sub(assumptions=["Apex Cables is the supplier meant."]), seen, {}) == []
    assert "Bharat Alloys" in check_answer(_plan(actions=[_action(summary="Ask Bharat Alloys to pull in. It closes 95.6.")]), seen, {}, [_option()])[0]


def test_an_escalation_is_not_a_way_out_while_gathering_is_allowed_and_nothing_was_evaluated():
    bare = _sub(verdict="NO", actions=[], escalation="Finance")
    early = check_answer(bare, _seen(), {}, [], can_gather=True)
    assert len(early) == 1 and "no option was evaluated" in early[0] and "insufficient" in early[0]
    assert "in a sentence" in check_answer(bare, _seen(), {}, [], can_gather=False)[0]  # too short to say why or who
    ok = _sub(verdict="NO", actions=[], escalation="No option is feasible; the Operations Head should decide on a partial dispatch.")
    assert check_answer(ok, _seen(), {}, [], can_gather=False) == []
    assert check_answer(ok, _seen(), {}, [_option(feasible=False)], can_gather=True) == []  # something was evaluated and found infeasible


# ---- what-ifs ----

def _what_if(**kw):
    from mrc.agent.models import WhatIf

    base = dict(hypothesis="Assume the PO arrives 7 days early.", changed_inputs=["promised date minus 7 days"],
                delta="The gap closes by 2026-10-28.", refs=["calc_2"])
    return WhatIf(**{**base, **kw})


def _hypothetical_seen():
    seen = _with_option()
    seen.add("calc_4", '{"result": {"date": "2026-10-28"}}')
    seen.add_text("user_1", "What if the PO comes 7 days early?")
    return seen


def test_a_what_if_with_its_inputs_listed_and_its_figures_traced_is_accepted():
    ok = _what_if(refs=["calc_4"])
    assert check_answer(_sub(what_if=ok), _hypothetical_seen(), {}) == []


def test_a_what_if_must_list_the_inputs_it_changed_and_cite_its_results():
    seen = _hypothetical_seen()
    assert "must list the inputs it changed" in check_answer(_sub(what_if=_what_if(refs=["calc_4"], changed_inputs=[])), seen, {})[0]
    assert "must cite the calculation results" in check_answer(_sub(what_if=_what_if(refs=[])), seen, {})[0]
    assert "calc_9 do not exist" in check_answer(_sub(what_if=_what_if(refs=["calc_9"])), seen, {})[0]


def test_a_figure_in_a_what_if_must_come_from_the_user_or_the_results_it_cites():
    seen = _hypothetical_seen()
    bad = check_answer(_sub(what_if=_what_if(refs=["calc_4"], delta="The gap closes by 2026-10-30, 500 pcs earlier.")), seen, {})
    assert len(bad) == 1 and "neither in the user's message nor in the results it cites" in bad[0]
    assert check_answer(_sub(what_if=_what_if(refs=["calc_4"], hypothesis="Assume it arrives 7 days early.")), seen, {}) == []  # the 7 is the user's


def test_a_negative_calculation_input_is_checked_by_its_magnitude():
    assert check_calc_args({"days": -7}, _seen(), "What if the PO comes 7 days early?") == []
    assert check_calc_args({"days": -9}, _seen(), "What if the PO comes 7 days early?") == ["number -9 (in `days`) appears in no tool result"]
