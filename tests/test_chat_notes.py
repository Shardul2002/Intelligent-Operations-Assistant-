"""The chat_notes source: the three tools, what code finds in a message, and that the generated chat agrees with the ERP except
where a defect is planted. Needs `python tasks.py data` to have run for the data-backed tests."""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mrc.mcp_servers.chat_notes import queries as q
from mrc.mcp_servers.textmeta import mentioned_quantities

ROOT = Path(__file__).resolve().parents[1]


def test_quantities_keep_the_unit_as_written_and_are_not_converted():
    found = mentioned_quantities("got 1.2 MT and ~40 nos, 250 pcs on box 3, 2 m of conduit. Due 24 Nov, PO 4001")
    assert [(f["value"], f["unit_written"], f["approximate"]) for f in found] == [
        (1.2, "MT", False), (40.0, "nos", True), (250.0, "pcs", False), (2.0, "m", False)]
    assert mentioned_quantities("> 250 pcs on hold")[0]["in_quote"] is True
    assert mentioned_quantities("no quantity here, dispatch 24 Nov") == []


def test_action_items_are_parsed_with_and_without_an_owner():
    items = q._action_items("Actions:\n- Action: retest by Sun (owner: Anita)\n- Action: update the ERP hold\n- Discussion item")
    assert items == [{"text": "retest by Sun", "owner": "Anita", "has_owner": True},
                     {"text": "update the ERP hold", "owner": None, "has_owner": False}]


@pytest.fixture(scope="module")
def db():
    path = ROOT / "data/erp_database.db"
    if not path.exists() or not (ROOT / "data/chat").exists():
        pytest.skip("run `python tasks.py data` first")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def test_the_corpus_is_small_and_ordered_and_predates_the_world_clock(db):
    threads, minutes = q._threads(), q._minutes()
    assert len(threads) == 6 and len(minutes) == 4 and 20 <= sum(len(t["messages"]) for t in threads) <= 30
    for t in threads:
        times = [m["sent_at"] for m in t["messages"]]
        assert times == sorted(times) and all(x[:10] <= "2026-10-19" for x in times)
    assert all(m["meeting_date"] <= "2026-10-19" for m in minutes)


def test_the_hold_in_chat_goes_from_250_to_40_and_the_erp_shows_neither(db):
    rows = q.get_chat_thread("CHT-T001")["rows"]
    held = [[x["value"] for x in r["mentioned_quantities"]] for r in rows if r["mentioned_quantities"]]
    assert held[0] == [250.0] and held[-1] == [40.0]
    assert "cleared" in rows[3]["cues"]["hold_status"] and rows[3]["role"] == "qa"
    erp_hold = db.execute("SELECT qty_quality_hold FROM stock WHERE material_id='MAT-0222' AND store_id='STORE-A'").fetchone()[0]
    assert erp_hold == 0.0  # the ERP was never updated


def test_the_requested_reservation_is_never_confirmed_and_not_in_the_erp(db):
    rows = q.get_chat_thread("CHT-T002")["rows"]
    assert rows[0]["mentioned_quantities"][0]["value"] == 50.0 and rows[-1]["author"].startswith("Vikram")  # the last word is a question
    assert db.execute("SELECT COUNT(*) FROM reservations WHERE material_id='MAT-0222'").fetchone()[0] == 0


def test_a_fresh_recount_matches_the_erp_and_the_delta_bom_is_explained(db):
    erp = db.execute("SELECT qty_on_hand FROM stock WHERE material_id='MAT-0206' AND store_id='STORE-B'").fetchone()[0]
    assert q.get_chat_thread("CHT-T003")["rows"][0]["mentioned_quantities"][0]["value"] == erp
    delta = " ".join(r["text"] for r in q.get_chat_thread("CHT-T004")["rows"])
    assert "BOM" in delta and db.execute("SELECT COUNT(*) FROM bom_lines WHERE project_id='PRJ-1003'").fetchone()[0] == 0


def test_the_expedite_approval_is_left_unanswered_and_minutes_carry_unowned_actions():
    rows = q.get_chat_thread("CHT-T005")["rows"]
    assert "approve" in rows[0]["text"] and "no answer" in rows[-1]["text"]
    owners = {a["has_owner"] for mid in ("MIN-003", "MIN-004") for a in q.get_meeting_minutes(mid)["rows"][0]["action_items"]}
    assert owners == {True, False}


def test_minutes_listing_search_and_errors():
    listing = q.get_meeting_minutes()
    assert listing["count"] == 4 and listing["rows"][0]["meeting_date"] >= listing["rows"][-1]["meeting_date"]
    both = q.search_chat("hold")
    assert {r["kind"] for r in both["rows"]} == {"chat", "minutes"}
    assert {r["kind"] for r in q.search_chat("hold", channel="#stores-a")["rows"]} == {"chat"}
    assert q.search_chat("zzzzqqq")["error"]["code"] == "empty"
    assert q.search_chat("hold", channel="#nowhere")["error"]["code"] == "not_found"
    assert q.get_chat_thread("CHT-T999")["error"]["code"] == "not_found"
    assert q.get_meeting_minutes("MIN-999")["error"]["code"] == "not_found"


def test_hybrid_search_is_switchable_like_the_other_text_sources(monkeypatch):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_retrieval import FakeEmbedder

    from mrc.retrieval import hybrid

    monkeypatch.setenv(q.SEARCH_MODE_ENV, "hybrid")
    monkeypatch.setattr(hybrid, "_EMBEDDER", FakeEmbedder())
    rows = q.search_chat("fines for delay")["rows"]
    assert rows and all("ranked_by" in r for r in rows)


async def _over_stdio():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.chat_notes.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool("get_meeting_minutes", {"minutes_id": "MIN-003"})
            return tools, json.loads(res.content[0].text)


def test_server_lists_tools_and_answers(db):
    tools, result = asyncio.run(_over_stdio())
    assert tools == {"get_chat_thread", "get_meeting_minutes", "search_chat"}
    assert result["count"] == 1 and any(not a["has_owner"] for a in result["rows"][0]["action_items"])


def test_chat_search_rows_say_where_the_message_sits_in_its_thread(db):
    row = next(r for r in q.search_chat("hold", channel="#stores-a")["rows"] if r["id"] == "CHT-T001-M1")
    assert (row["message_number"], row["thread_message_count"]) == (1, 6)
    assert all("message_number" not in r for r in q.search_chat("hold")["rows"] if r["kind"] == "minutes")
