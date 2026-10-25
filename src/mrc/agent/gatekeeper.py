"""Gatekeeper: classify the question, resolve its entities against master data, clarify or abstain (FR-Q1, FR-Q2)."""

from __future__ import annotations

import asyncio
import json
import re

from pydantic import BaseModel, Field

from mrc.agent import prompts
from mrc.agent.llm_json import ask_json
from mrc.agent.mcp_pool import McpPool
from mrc.agent.models import Intent, Understanding
from mrc.tracing.tracer import Tracer


class _Raw(BaseModel):
    intent: Intent
    project: str | None = None
    project_type: str | None = None
    material: str | None = None
    weeks_late: int | None = None
    assumptions: list[str] = Field(default_factory=list)


async def _rows(pool: McpPool, tracer: Tracer, tool: str, args: dict) -> list[dict]:
    payload, _ = await pool.call(tracer, "erp_sql", tool, args)
    return json.loads(payload).get("rows", [])


NOISE_WORDS = {"project", "the", "a", "an", "of", "for", "phase"}


async def _find_project(pool: McpPool, tracer: Tracer, text: str) -> list[dict]:
    """The text as written ('Project Alpha'), then its meaningful words ('Alpha'): the model quotes names loosely."""
    words = [w for w in re.findall(r"[\w-]+", text) if w.lower() not in NOISE_WORDS and w != text]
    for query in [text, *words]:
        if found := await _rows(pool, tracer, "find_projects", {"query": query}):
            return found
    return []


async def run(tracer: Tracer, pool: McpPool, question: str) -> Understanding:
    with tracer.stage("gatekeeper", input={"question": question}) as stage:
        raw = await asyncio.to_thread(ask_json, tracer, _Raw, system=prompts.GATEKEEPER, user=question)
        u = Understanding(intent=raw.intent, project=raw.project, project_type=(raw.project_type or "").upper() or None,
                          material=raw.material, weeks_late=raw.weeks_late, assumptions=raw.assumptions)

        def finish(summary: str, decision: str = "continue", message: str | None = None, options: list[str] | None = None):
            u.decision, u.message, u.options = decision, message, options or []
            stage.done(summary, decision=decision, reason=message, detail=u.model_dump())
            return u

        if u.intent == "other":
            return finish("Out of scope", "abstain", "I can only answer questions about project dispatch readiness, "
                          "material runway, and contract late-delivery penalties.")

        if u.intent in ("dispatch_readiness", "penalty_exposure"):
            if not u.project:
                return finish("No project named", "clarify", "Which project do you mean?")
            found = await _find_project(pool, tracer, u.project)
            if not found:
                return finish(f"No project matches '{u.project}'", "abstain", f"I couldn't find a project matching '{u.project}'.")
            if len(found) > 1:
                options = [f"{r['name']} ({r['project_id']}, Type {r['project_type']})" for r in found]
                return finish(f"{len(found)} projects match '{u.project}'", "clarify",
                              f"Several projects match '{u.project}'. Which one do you mean?", options)
            u.project_id = found[0]["project_id"]
            header = await _rows(pool, tracer, "get_project", {"project_id": u.project_id})
            u.contract_id = header[0].get("contract_id") if header else None
            if u.intent == "penalty_exposure" and u.weeks_late is None:
                return finish("Weeks late not given", "clarify", "How many weeks late should I assume?")
        else:  # runway
            if not u.project_type:
                return finish("No project type named", "clarify", "Which project type (A, B or C) do you mean?")
            if not u.material:
                return finish("No material named", "clarify", "Which material do you mean?")
        subject = u.project_id or f"Type {u.project_type} projects"
        return finish(f"{u.intent} for {subject}")
