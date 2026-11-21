"""Tests the MCP tool-discovery wiring only - no OpenRouter API key needed/used,
so this runs free and deterministic in CI. The LLM loop itself (run/run_sync) is
exercised manually via `python -m mrc.baselines.run_scenario`, not in CI, since it
costs money and is non-deterministic without a cached-tool-response replay mode
(TR-7, not built yet).
"""

import asyncio
from contextlib import AsyncExitStack

from mrc.baselines.b2_single_agent import _discover_tools


async def _discover():
    async with AsyncExitStack() as stack:
        return await _discover_tools(stack)


def test_discovers_tools_with_qualified_names_and_schemas():
    sessions, oa_tools, tool_index = asyncio.run(_discover())

    assert set(sessions) == {"erp_sql", "excel_files", "supply_calc", "doc_store", "emails", "chat_notes"}

    names = {t["function"]["name"] for t in oa_tools}
    assert "doc_store__get_clauses" in names
    assert "emails__get_thread" in names and "chat_notes__get_chat_thread" in names
    assert "excel_files__read_table" in names
    assert "supply_calc__availability_waterfall" in names
    assert "erp_sql__get_bom" in names
    assert "erp_sql__find_projects" in names
    assert "erp_sql__get_stock" in names
    assert "erp_sql__get_reservations" in names
    assert "erp_sql__list_tables" not in names  # schema browsing is not agent-facing (D18)

    for tool in oa_tools:
        assert tool["type"] == "function"
        fn = tool["function"]
        assert fn["description"], f"{fn['name']} has no description"
        assert "properties" in fn["parameters"]

    assert tool_index["erp_sql__get_bom"] == ("erp_sql", "get_bom")
