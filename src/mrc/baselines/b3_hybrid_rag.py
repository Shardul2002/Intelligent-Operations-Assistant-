"""B3 baseline (project.md D32): B2 - one agent, every MCP tool, no data guides, rulebook or guardrails - where the
text search (contract clauses, emails, chat and minutes) is hybrid retrieval (BM25 plus vector search) instead of keyword search.

SQL and Excel stay typed tools; only the text source is retrieved. That is the whole difference from B2, so B3 against B2
isolates what better text retrieval buys on its own, and B3 against B4 what the rest of the structure buys on top of it.
It deliberately keeps B2's gaps (it may do its own arithmetic, resolves conflicts silently, verifies nothing).
"""

from __future__ import annotations

import asyncio

from mrc.baselines import b2_single_agent
from mrc.baselines.b2_single_agent import B2Result, PROMPT_VERSION  # the same system prompt as B2
from mrc.mcp_servers.registry import with_env
from mrc.tracing.tracer import Tracer

SERVERS = with_env(("doc_store", "emails", "chat_notes"), MRC_DOC_SEARCH="hybrid")

__all__ = ["PROMPT_VERSION", "SERVERS", "run", "run_sync"]


async def run(question: str, tracer: Tracer) -> B2Result:
    return await b2_single_agent.run(question, tracer, SERVERS)


def run_sync(question: str, tracer: Tracer) -> B2Result:
    return asyncio.run(run(question, tracer))
