"""The emails source: what code finds in a message, the three tools, and that the generated mail agrees with the ERP except
where a defect is planted. Needs `python tasks.py data` to have run for the data-backed tests."""

import asyncio
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mrc.mcp_servers.emails import queries as q

ROOT = Path(__file__).resolve().parents[1]
SENT = date(2026, 10, 18)


def _dates(text, sent=SENT):
    return [(d["date"], d["in_quote"]) for d in q.mentioned_dates(text, sent)]


def test_dates_are_read_in_the_ways_people_write_them():
    assert _dates("dispatch Mon 3 Nov") == [("2026-11-03", False)]
    assert _dates("by the 3rd Nov, or Nov 5") == [("2026-11-03", False), ("2026-11-05", False)]
    assert _dates("delivery 03/11") == [("2026-11-03", False)]
    assert _dates("shipped 2026-10-12") == [("2026-10-12", False)]
    marked = q.mentioned_dates("tentatively w/c 24 Nov", SENT)[0]
    assert marked["date"] == "2026-11-24" and marked["kind"] == "w/c"


def test_the_year_comes_from_the_send_date_and_the_assumptions_are_listed():
    assert _dates("ETA 10 Jan", date(2026, 12, 20)) == [("2027-01-10", False)]  # a January date in a December mail is next year
    item = q.mentioned_dates("ETA 03/11", SENT)[0]
    assert any("day/month" in a for a in item["assumed"]) and any("year taken as 2026" in a for a in item["assumed"])
    assert q.mentioned_dates("ETA 2026-11-03", SENT)[0]["assumed"] == []  # an ISO date needs none
    assert q.mentioned_dates("ETA 31 Feb", SENT) == []  # an impossible date is not invented


def test_quoted_dates_are_marked_not_dropped_and_their_sentence_is_kept():
    text = "No, 24 Nov is final.\n\n> Confirmed: dispatch 10 Nov, delivery the same week.\n> Regards"
    found = q.mentioned_dates(text, SENT)
    assert [(d["date"], d["in_quote"]) for d in found] == [("2026-11-24", False), ("2026-11-10", True)]
    assert "24 Nov is final" in found[0]["sentence"]


def test_vague_phrases_and_cue_words_are_listed_without_being_judged():
    assert [v["text"] for v in q._vague("Will revert by Friday, ASAP. Next week maybe.")] == ["Will revert", "by Friday", "ASAP", "Next week"]
    cues = q._cues("Should reach you hopefully, will confirm. Correction: disregard the earlier mail. Only if you approve.")
    assert {"should", "hopefully"} <= set(cues["hedging"]) and {"correction", "disregard"} <= set(cues["correction"]) and "only if" in cues["condition"]
    assert q._cues("> Should reach you hopefully") == {}  # quoted text is not the writer's own


@pytest.mark.parametrize("written", ["PO-4001", "PO4001", "P.O. 4001", "PO-4001-1", "4001", "po 4001"])
def test_a_po_is_found_however_it_is_written(written):
    assert q._normalise_po(written) == "4001"
    assert q.list_threads_for_po(written)["count"] == 3


@pytest.fixture(scope="module")
def db():
    path = ROOT / "data/erp_database.db"
    if not path.exists() or not (ROOT / "data/emails").exists():
        pytest.skip("run `python tasks.py data` first")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _bodies(po):
    return " ".join(m["body"] for r in q.list_threads_for_po(po)["rows"] for m in q.get_thread(r["thread_id"])["rows"])


def test_the_corpus_has_15_threads_and_every_message_predates_the_world_clock(db):
    threads = q._threads()
    assert len(threads) == 15 and 40 <= sum(len(t["messages"]) for t in threads) <= 50
    assert all(m["sent_at"][:10] <= "2026-10-19" for t in threads for m in t["messages"])
    assert all(m["direction"] in ("inbound", "outbound") for t in threads for m in t["messages"])


def test_a_supplier_that_later_corrects_its_promise_ends_after_the_erp_date(db):
    erp = db.execute("SELECT promised_date FROM po_lines WHERE po_line_id='PO-4001-1'").fetchone()[0]
    t = q.get_thread(next(r["thread_id"] for r in q.list_threads_for_po("PO-4001")["rows"] if "revised dispatch" in r["subject"]))["rows"]
    latest_firm = [d["date"] for d in t[0]["mentioned_dates"] if not d["in_quote"]][-1]
    assert latest_firm > erp and "disregard" in t[0]["cues"]["correction"]
    assert [d["date"] for d in t[2]["mentioned_dates"] if d["in_quote"]] == [erp]  # the reply quotes the old, ERP date


def test_confirmations_agree_with_the_erp_on_the_lines_the_existing_cards_rest_on(db):
    for po, line in (("PO-4000", "PO-4000-1"), ("PO-4002", "PO-4002-1"), ("PO-4004", "PO-4004-1")):
        promised, qty = db.execute("SELECT promised_date, qty_ordered FROM po_lines WHERE po_line_id=?", (line,)).fetchone()
        received = db.execute("SELECT COALESCE(SUM(qty_received),0) FROM goods_receipts WHERE po_line_id=?", (line,)).fetchone()[0]
        text = _bodies(po)
        assert f"{qty - received:.1f}".rstrip("0").rstrip(".") in text or f"{qty}" in text
        d = date.fromisoformat(promised)
        assert f"{d.day} {d.strftime('%b')}" in text, f"{po}: the ERP date should appear in the mail"


def test_the_expedite_offer_is_conditional_and_the_hold_is_later_released(db):
    offer = _bodies("PO-4005")
    assert "if you approve expedite" in offer and "Otherwise" in offer and "stands" in offer
    hold = [m for r in q.list_threads_for_po("PO-4006")["rows"] for m in q.get_thread(r["thread_id"])["rows"]]
    hold.sort(key=lambda m: m["sent_at"])
    assert "Quality hold" in hold[0]["body"] and "Re-test passed" in [m["body"] for m in hold if m["direction"] == "inbound"][-1]


def test_search_and_errors(db):
    rows = q.search_emails("expedite fee")["rows"]
    assert rows and all({"message_id", "thread_id", "snippet", "score"} <= set(r) for r in rows)
    assert {r["thread_id"] for r in q.search_emails("expedite fee", po_id="PO-4005")["rows"]} <= {r["thread_id"] for r in q.list_threads_for_po("PO-4005")["rows"]}
    assert q.search_emails("zzzzqqq")["error"]["code"] == "empty"
    assert q.get_thread("EML-T999")["error"]["code"] == "not_found"
    assert q.list_threads_for_po("no number")["error"]["code"] == "not_found"
    assert q.list_threads_for_po("PO-9999")["error"]["code"] == "empty"


def test_hybrid_search_is_switchable_like_the_doc_store(monkeypatch):
    from mrc.retrieval import hybrid
    from test_retrieval import FakeEmbedder

    monkeypatch.setenv(q.SEARCH_MODE_ENV, "hybrid")
    monkeypatch.setattr(hybrid, "_EMBEDDER", FakeEmbedder())
    rows = q.search_emails("fines for delay")["rows"]
    assert rows and all("ranked_by" in r for r in rows)


async def _over_stdio():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.emails.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool("get_thread", {"thread_id": "EML-T005"})
            return tools, json.loads(res.content[0].text)


def test_server_lists_tools_and_answers(db):
    sys.path.insert(0, str(Path(__file__).parent))
    tools, result = asyncio.run(_over_stdio())
    assert tools == {"list_threads_for_po", "get_thread", "search_emails"}
    assert result["count"] == 3 and result["rows"][0]["mentioned_dates"][1]["date"] == "2026-11-24"


def test_search_rows_say_where_the_message_sits_in_its_thread(db):
    row = next(r for r in q.search_emails("revised dispatch")["rows"] if r["message_id"] == "EML-T005-M1")
    assert (row["message_number"], row["thread_message_count"]) == (1, 3) and "later ones" in q.search_emails("revised dispatch")["warnings"][0]
