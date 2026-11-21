"""Contract tests for the doc_store query functions against the generated documents.

Needs data/docs/* (python tasks.py data). Covers amendment supersession (DOC-001, CH8), the
conditional clause (DOC-002) and table-in-PDF text (DOC-003).
"""

import pytest

from mrc.mcp_servers.doc_store import queries

ALPHA, BETA = "CTR-PRJ-1000", "CTR-PRJ-1001"


def _by(result, clause, version):
    return next(r for r in result["rows"] if r["clause"] == clause and r["version"] == version)


def test_list_versions_links_amendment_to_original():
    rows = queries.list_versions(ALPHA)["rows"]
    assert [(r["version"], r["format"], r["status"]) for r in rows] == [(1, "docx", "in_force"), (2, "pdf", "in_force")]
    assert rows[1]["supersedes_version"] == 1 and rows[1]["supersedes_clauses"] == ["2.1", "4.1", "4.2"]
    assert rows[1]["pages"] == 2 and rows[0]["pages"] is None


def test_project_id_is_accepted_for_contract_id():
    assert queries.list_versions("PRJ-1000")["rows"][0]["contract_id"] == ALPHA


def test_unamended_contract_has_one_version():
    assert len(queries.list_versions(BETA)["rows"]) == 1


def test_unknown_contract_is_not_found():
    for res in (queries.list_versions("CTR-NOPE"), queries.get_clauses("CTR-NOPE"), queries.get_page("CTR-NOPE", 1, 1)):
        assert res["error"]["code"] == "not_found"


def test_doc001_amendment_supersedes_dispatch_date_with_both_texts_returned():
    res = queries.get_clauses(ALPHA, "2.1")
    new, old = _by(res, "2.1", 2), _by(res, "2.1", 1)
    assert new["status"] == "governing" and "22 November 2026" in new["text"]
    assert old["status"] == "superseded_by_v2" and "15 November 2026" in old["text"]


def test_doc001_governing_cap_and_rate_come_from_amendment():
    res = queries.get_clauses(ALPHA, "4.2")
    assert "5%" in _by(res, "4.2", 2)["text"] and _by(res, "4.2", 2)["status"] == "governing"
    assert "10%" in _by(res, "4.2", 1)["text"] and _by(res, "4.2", 1)["status"] == "superseded_by_v2"


def test_governing_only_drops_superseded_and_keeps_untouched_original_clauses():
    rows = queries.get_clauses(ALPHA, governing_only=True)["rows"]
    assert all(r["status"] == "governing" for r in rows)
    assert {(r["clause"], r["version"]) for r in rows} >= {("2.1", 2), ("4.3", 1), ("3.1", 1)}
    assert ("2.1", 1) not in {(r["clause"], r["version"]) for r in rows}


def test_each_clause_number_appears_once_per_version():  # regression: PDF line wrap faked a second 4.1
    rows = queries.get_clauses(ALPHA)["rows"]
    keys = [(r["clause"], r["version"]) for r in rows]
    assert len(keys) == len(set(keys))


def test_version_filter():
    assert {r["version"] for r in queries.get_clauses(ALPHA, version=2)["rows"]} == {2}
    assert queries.get_clauses(ALPHA, "9.9")["error"]["code"] == "not_found"


def test_doc002_conditional_force_majeure_clause_in_every_contract():
    for cid in ("CTR-PRJ-1000", "CTR-PRJ-1001", "CTR-PRJ-1002", "CTR-PRJ-1003"):
        text = queries.get_clauses(cid, "4.3", governing_only=True)["rows"][0]["text"]
        assert "within 5 working days" in text and "otherwise" in text


def test_doc003_penalty_table_text_and_page_citation():
    res = queries.get_clauses(ALPHA, "4.1", governing_only=True)
    row = res["rows"][0]
    assert row["page"] == 2 and row["contains_table_text"] is True
    assert "3.5%" in row["text"] and "5 or more" in row["text"]
    assert any("table content" in w for w in res["warnings"])


def test_prose_clause_not_flagged_as_table():
    assert _by(queries.get_clauses(ALPHA, "4.2"), "4.2", 2)["contains_table_text"] is False
    assert _by(queries.get_clauses(ALPHA, "4.3"), "4.3", 1)["contains_table_text"] is False


def test_docx_milestone_table_is_attached_to_clause_2_1():
    row = _by(queries.get_clauses(BETA, "2.1"), "2.1", 1)
    assert row["contains_table_text"] is True and "Dispatch | 1 December 2026" in row["text"]


def test_dispatch_dates_agree_with_erp_where_not_planted():
    # Beta's contract date equals its ERP dispatch milestone (2026-12-01); only Alpha's original differs.
    assert "1 December 2026" in queries.get_clauses(BETA, "2.1", governing_only=True)["rows"][0]["text"]
    assert "3 November 2026" in queries.get_clauses("CTR-PRJ-1002", "2.1", governing_only=True)["rows"][0]["text"]


def test_amendment_not_yet_effective_is_pending_and_original_governs(monkeypatch):
    monkeypatch.setattr(queries, "_as_of", lambda: "2026-09-01")  # amendment is effective 2026-09-20
    versions = queries.list_versions(ALPHA)["rows"]
    assert [r["status"] for r in versions] == ["in_force", "pending"]
    res = queries.get_clauses(ALPHA, "2.1")
    assert _by(res, "2.1", 1)["status"] == "governing" and _by(res, "2.1", 2)["status"] == "pending"


def test_search_ranks_by_matching_words_and_prefers_newer_version():
    res = queries.search_docs("damages cap contract value", ALPHA)
    assert res["rows"][0]["score"] >= res["rows"][-1]["score"]
    top = [r for r in res["rows"] if r["clause"] == "4.2"]
    assert [r["version"] for r in top] == [2, 1]
    assert "snippet" in res["rows"][0] and "text" not in res["rows"][0]


def test_search_across_contracts_and_misses():
    res = queries.search_docs("force majeure")
    best = {r["contract_id"] for r in res["rows"] if r["score"] == res["rows"][0]["score"]}  # "force" alone also matches "in force"
    assert best == {"CTR-PRJ-1000", "CTR-PRJ-1001", "CTR-PRJ-1002", "CTR-PRJ-1003"}
    assert queries.search_docs("zzzzqqq")["error"]["code"] == "empty"
    assert queries.search_docs("a !")["error"]["code"] == "empty"


def test_get_page_pdf_docx_and_out_of_range():
    page = queries.get_page(ALPHA, 2, 2)["rows"][0]
    assert "Revised Late Delivery Schedule" in page["text"] and page["effective_date"] == "2026-09-20"
    assert "no fixed pages" in queries.get_page(ALPHA, 1, 1)["error"]["message"]
    assert queries.get_page(ALPHA, 2, 3)["error"]["code"] == "not_found"
    assert queries.get_page(ALPHA, 7, 1)["error"]["code"] == "not_found"


@pytest.mark.parametrize("fn,args", [(queries.get_clauses, (ALPHA,)), (queries.list_versions, (ALPHA,))])
def test_envelope_has_source_as_of_and_warnings(fn, args):
    res = fn(*args)
    assert res["source_id"] == "doc_store" and res["as_of"] == "2026-10-19" and "warnings" in res
