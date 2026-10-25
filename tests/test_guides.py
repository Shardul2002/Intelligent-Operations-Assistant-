"""Each MCP server publishes a short data guide (guide://<server>): what the source holds, as facts.
Guides are context, not instructions or plans, so they stay short and never name a specific record."""

import asyncio
import re
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVERS = ("erp_sql", "excel_files", "doc_store", "supply_calc")
MAX_WORDS = 200
ROOT = Path(__file__).resolve().parents[1] / "src/mrc/mcp_servers"
RECORD_IDS = re.compile(r"(PRJ|MAT|SUP|CTR|STORE|PO|BOM)-[A-Za-z0-9]")  # a specific project, material, store, ...
ORDER_WORDS = re.compile(r"(first|then call|next call|step \d)", re.I)  # a plan in disguise


async def _served(name):
    params = StdioServerParameters(command=sys.executable, args=["-m", f"mrc.mcp_servers.{name}.server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            resources = (await s.list_resources()).resources
            return [str(x.uri) for x in resources], (await s.read_resource(resources[0].uri)).contents[0].text


@pytest.mark.parametrize("name", SERVERS)
def test_server_serves_its_guide_as_a_resource(name):
    uris, text = asyncio.run(_served(name))
    assert uris == [f"guide://{name}"]
    assert text == (ROOT / name / "guide.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", SERVERS)
def test_guide_is_short_factual_and_names_no_record(name):
    text = (ROOT / name / "guide.md").read_text(encoding="utf-8")
    assert len(text.split()) <= MAX_WORDS
    assert not RECORD_IDS.search(text), "a guide describes the source; it must not name a specific record"
    assert not ORDER_WORDS.search(text), "a guide is context, not a plan: no 'first call X, then Y'"


def test_pool_loads_every_guide():
    from mrc.agent.mcp_pool import McpPool

    async def load():
        async with McpPool(max_tool_calls=1) as pool:
            return pool.guides()

    guides = asyncio.run(load())
    assert set(guides) == set(SERVERS) and all(g.startswith("# ") for g in guides.values())
