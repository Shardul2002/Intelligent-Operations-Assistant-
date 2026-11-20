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
    assert "sig_1 [stale_record] is not disclosed" in check_answer(_sub(), _seen(), {"sig_1": SIGNAL})[0]
    ok = _sub(disclosed=[Disclosure(signal_id="sig_1", handling="used the system value, stated its date")])
    assert check_answer(ok, _seen(), {"sig_1": SIGNAL}) == []
    blank = _sub(disclosed=[Disclosure(signal_id="sig_1", handling=" ")])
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
