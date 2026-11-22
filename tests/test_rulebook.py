"""The rulebook is company policy only: versioned, short, no tools, no sources, no specific records."""

import re

from mrc.agent.config import load_config, load_rulebook

MAX_WORDS = 1100  # was 600 until the source-priority order and stale-data actions were added (r-v2), 650 until key-number guidance (r-v3), 670 until the checking-sources rule (r-v4, D27)
SECTIONS = ("Definitions", "Which source to trust", "Reading messages and documents", "Checking sources", "Actions", "When a source is stale", "When sources still disagree", "Numbers",
            "Verdicts and confidence", "Asking and abstaining", "The answer")
PROCEDURE_OR_DATA = re.compile(r"(get_\w+|find_\w+|read_table|supply_calc|erp_sql|excel_files|doc_store|chat_notes|SQL|MCP)")
RECORD_IDS = re.compile(r"(PRJ|MAT|SUP|CTR|STORE|PO|BOM)-[A-Za-z0-9]")
ORDER_WORDS = re.compile(r"(first call|then call|next call|step \d)", re.I)


def test_rulebook_version_matches_the_config():
    first = load_rulebook().splitlines()[0]
    assert f"version {load_config().prompt_versions['rulebook']}" in first


def test_rulebook_has_its_sections_and_stays_short():
    text = load_rulebook()
    assert len(text.split()) <= MAX_WORDS
    for title in SECTIONS:
        assert f"## {title}" in text


def test_rulebook_is_policy_not_procedure_or_data():
    text = load_rulebook()
    assert not PROCEDURE_OR_DATA.search(text), "policy must not name tools or sources; the agent decides how to look things up"
    assert not RECORD_IDS.search(text), "policy must not name a specific record"
    assert not ORDER_WORDS.search(text), "policy must not script an order of calls"


def test_rulebook_thresholds_agree_with_the_config():
    cfg, text = load_config(), load_rulebook()
    assert f"within {cfg.stale_record_after_days} days" in text and f"older than {cfg.stale_count_after_days} days" in text


def test_rulebook_gives_a_source_priority_and_says_what_to_do_when_stale():
    text = load_rulebook()
    for attribute in ("Stock on hand", "Quality hold", "Inbound date", "Inbound quantity", "Contract terms"):
        assert f"**{attribute}:**" in text, f"no priority order for {attribute}"
    stale = text.split("## When a source is stale")[1].split("##")[0]
    assert "use it" in stale and "use the stale value" in stale  # an action for each case, not just a definition
