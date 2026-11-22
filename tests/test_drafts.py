"""The drafts server: one tool, one sandbox folder, nothing sent. What may go INTO a draft is the agent guardrail's job (test_agent.py)."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mrc.mcp_servers.drafts import queries as q
from mrc.mcp_servers.registry import BASELINE_SERVERS, SERVERS


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("MRC_DRAFTS_DIR", str(tmp_path / "drafts"))
    return tmp_path / "drafts"


def test_a_draft_is_labelled_numbered_and_saved_in_the_sandbox(folder):
    one = q.save_draft("supplier_email", "the supplier", "Expedite PO 4005", "Please confirm the earlier date.")
    two = q.save_draft("internal_escalation", "Operations Head", "Approval needed", "Please approve the fee before 22 Oct.")
    assert [r["rows"][0]["draft_id"] for r in (one, two)] == ["DRAFT-0001", "DRAFT-0002"]
    text = (folder / "DRAFT-0001.txt").read_text(encoding="utf-8")
    assert text.startswith(q.LABEL) and "Kind: supplier_email" in text and "As of: 2026-10-19" in text and text.rstrip().endswith("earlier date.")
    assert "nothing was sent" in one["warnings"][0] and one["rows"][0]["saved"] is True


def test_no_argument_can_make_a_draft_land_anywhere_else(folder):
    q.save_draft("supplier_email", "../../outside", "../../../evil\nSubject: forged", "body")
    assert sorted(p.name for p in folder.iterdir()) == ["DRAFT-0001.txt"]  # the name is generated, and the folder is the only place written
    assert not (folder.parent / "outside").exists() and not list(folder.parent.glob("*evil*"))
    assert "\n" not in (folder / "DRAFT-0001.txt").read_text(encoding="utf-8").split("Subject: ")[1].split("\n")[0]  # a subject stays one line


def test_a_bad_kind_an_empty_body_and_an_oversize_body_are_refused_and_nothing_is_written(folder):
    for kind, body in (("press_release", "x"), ("supplier_email", "   "), ("supplier_email", "x" * (q.MAX_BODY_CHARS + 1))):
        assert q.save_draft(kind, "to", "s", body)["error"]["code"] == "invalid_input"
    assert not folder.exists() or not list(folder.iterdir())


def test_the_baselines_cannot_write_and_the_agent_can():
    assert "drafts" in SERVERS and "drafts" not in BASELINE_SERVERS
    from mrc.baselines import b3_hybrid_rag

    assert "drafts" not in b3_hybrid_rag.SERVERS


async def _tools():
    params = StdioServerParameters(command=sys.executable, args=["-m", "mrc.mcp_servers.drafts.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return {t.name for t in (await s.list_tools()).tools}, [str(x.uri) for x in (await s.list_resources()).resources]


def test_the_server_offers_exactly_one_tool_and_its_guide():
    tools, resources = asyncio.run(_tools())
    assert tools == {"save_draft"} and resources == ["guide://drafts"]


def test_a_line_break_sent_as_backslash_n_becomes_a_real_line_break(folder):
    q.save_draft("supplier_email", "the supplier", "Expedite", "Dear supplier,\n\nPlease confirm.")
    body = (folder / "DRAFT-0001.txt").read_text(encoding="utf-8").split("----\n")[1]
    assert body == "Dear supplier,\n\nPlease confirm.\n"
