"""The rulebook is company policy only: versioned, short, no tools, no sources, no specific records."""

import re

from mrc.agent.config import load_config, load_rulebook

MAX_WORDS = 600
SECTIONS = ("Definitions", "When sources disagree", "Freshness", "Numbers", "Verdicts and confidence",
            "Asking and abstaining", "The answer")
PROCEDURE_OR_DATA = re.compile(r"(get_\w+|find_\w+|read_table|supply_calc|erp_sql|excel_files|doc_store|SQL|MCP)")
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
