"""Verifier number check: every number and date in the card's wording must trace to a result."""

from _evidence import evidence_from, runway_calls

from mrc.agent import verifier
from mrc.agent.models import Computation, KeyNumber


def _comp():
    return Computation(verdict="YES", calc_results=[], key_numbers=[
        KeyNumber(label="MAT-0211 MS Plate 25mm required", value=473.7, unit="kg", text="473.7 kg"),
        KeyNumber(label="days of cover", value=113.15, text="113.2 days"),
        KeyNumber(label="Dispatch", value="2026-12-01", text="2026-12-01")])


def test_catches_made_up_numbers_and_dates_but_allows_ids_names_and_rounding():
    nums, dates = verifier.allowed(_comp(), [], [])
    assert verifier.unsupported("MAT-0211 needs 473.7 kg of 25mm plate by 2026-12-01; cover is 113.2 days.", nums, dates) == []
    assert verifier.unsupported("About 120 days of cover.", nums, dates) == ["120"]
    assert verifier.unsupported("Dispatch by 2026-11-30.", nums, dates) == ["2026-11-30"]
    assert verifier.unsupported("Needs 474 kg.", nums, dates) == ["474"]  # misquoted beyond rounding


def test_numbers_from_evidence_are_allowed_too():
    nums, dates = verifier.allowed(Computation(verdict="YES", key_numbers=[], calc_results=[]), evidence_from(runway_calls()), [])
    assert verifier.unsupported("STORE-A holds 358.9 kg in the ERP and 310 kg on the sheet.", nums, dates) == []


def test_a_headline_states_a_figure_when_it_carries_that_number_in_any_formatting():
    from mrc.agent.verifier import states

    assert states("The penalty owed is INR 480,000.", 480000.0)
    assert states("Penalty: 480000 rupees", 480000)
    assert states("Available is 1588.6 kg", 1588.64)  # within rounding
    assert not states("The penalty owed is INR 24,000,000.", 480000.0)  # a neighbouring figure is not the answer
    assert not states("MAT-0200 is covered.", 200.0)  # an id is not a quantity
    assert states("Dispatch is due 2026-11-22.", "2026-11-22") and not states("Dispatch is due soon.", "2026-11-22")


def test_a_date_is_stated_in_iso_or_the_way_people_write_it():
    from mrc.agent.verifier import states

    for text in ("Arrives 2026-11-24.", "Arrives 24 Nov.", "Arrives Nov 24th.", "Arrives 24 November 2026", "Arrives 24th Nov"):
        assert states(text, "2026-11-24"), text
    assert not states("Arrives 14 Nov.", "2026-11-24") and not states("Arrives 24 Dec.", "2026-11-24")
    assert not states("Arrives 124 Nov.", "2026-11-24")  # a day number inside a larger number is not the day


def test_a_date_written_as_people_write_it_is_supported_when_a_result_holds_that_date():
    from mrc.agent.verifier import unsupported

    dates = {"2026-10-22", "2026-11-24"}
    assert unsupported("The offer lapses 22 Oct.", set(), dates) == []
    assert unsupported("Dispatch on November 24, 2026.", set(), dates) == [] and unsupported("Oct 22nd works", set(), dates) == []
    assert unsupported("Pulled in to 2 Nov.", set(), dates) == ["2"]  # no result holds 2 Nov
    assert unsupported("It lapses 24 Dec.", set(), dates) == ["24"]    # the day matches but the month does not


def test_a_name_that_no_result_contains_is_caught_even_when_each_of_its_words_appears_somewhere():
    from mrc.agent.verifier import ungrounded_names

    corpus = "Precision Components Pvt Ltd; Apex Cables; Siddharth Fasteners; Gamma; Operations Head approves the fee"
    assert ungrounded_names("Apex Components is the worst.", corpus) == ["Apex Components"]  # 'Apex' and 'Components' are both there, apart
    assert ungrounded_names("Siddharth Fasteners slips. The Operations Head approves. Project Gamma is at risk.", corpus) == []
    assert ungrounded_names("Verdict NO. AT RISK. ERP and Excel agree on 22 November.", corpus) == []  # capitals that are not names
    assert ungrounded_names("Bharat Alloys quoted it.", corpus) == ["Bharat Alloys"]
