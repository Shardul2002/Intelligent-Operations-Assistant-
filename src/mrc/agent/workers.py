"""Source workers: an LLM tool loop per source, limited to that source's tools, that only decides WHAT to retrieve.
The Evidence Items are then built by code from the tool results (mappers.py)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from mrc.agent import prompts
from mrc.agent.config import AgentConfig
from mrc.agent.mappers import EvidenceFactory, map_result
from mrc.agent.mcp_pool import BudgetExceeded, McpPool
from mrc.agent.models import EvidenceItem, Plan, Understanding
from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer


def context_for(u: Understanding, evidence: list[EvidenceItem], as_of: str) -> dict[str, Any]:
    """What a worker may need from earlier ones: resolved ids and the material ids found so far."""
    mats = sorted({e.entity["material_id"] for e in evidence if e.attribute == "bom_requirement"})
    return {"as_of": as_of, "project_id": u.project_id, "contract_id": u.contract_id, "project_type": u.project_type,
            "material_description": u.material, "material_ids_from_the_BOMs": mats}


async def run_worker(tracer: Tracer, pool: McpPool, factory: EvidenceFactory, source: str, goals: list[str],
                     context: dict[str, Any], cfg: AgentConfig, attempt: int) -> list[EvidenceItem]:
    system = prompts.WORKER.format(source=source, hints=prompts.WORKER_HINTS.get(source, ""))
    user = json.dumps({"goals": goals, "context": context}, indent=1)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    client, tools = llm_client.client(), pool.openai_tools(source)
    calls: list[tuple[str, dict[str, Any], str, str]] = []
    decision, reason = "continue", None
    with tracer.stage(f"worker_{source}", attempt=attempt, input={"goals": goals, "context": context}) as stage:
        try:
            for _ in range(cfg.budget.max_worker_rounds):
                response = await asyncio.to_thread(
                    traced_llm.chat, tracer, client, model=llm_client.model(), max_tokens=llm_client.max_tokens(),
                    messages=messages, tools=tools, extra_body=llm_client.extra_body())
                message = response.choices[0].message
                if not message.tool_calls:
                    break
                messages.append({"role": "assistant", "content": message.content,
                                 "tool_calls": [tc.model_dump() for tc in message.tool_calls]})
                for tc in message.tool_calls:
                    args = json.loads(tc.function.arguments or "{}")
                    if tc.function.name not in pool.tool_names(source):
                        payload, span = json.dumps({"error": {"code": "not_found", "message": "no such tool"}}), None
                    else:
                        payload, span = await pool.call(tracer, source, tc.function.name, args)
                        calls.append((tc.function.name, args, payload, span))
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": payload})
            else:
                decision, reason = "round_limit", f"stopped after {cfg.budget.max_worker_rounds} LLM rounds"
        except BudgetExceeded as exc:
            decision, reason = "budget_exceeded", str(exc)
        evidence = [e for tool, args, payload, span in calls for e in map_result(factory, source, tool, args, payload, span)]
        errors = sum(1 for _, _, payload, _ in calls if '"error"' in payload[:200])
        stage.done(f"{len(calls)} tool calls ({errors} errors) -> {len(evidence)} evidence items",
                   decision=decision, reason=reason, detail={"evidence": [e.model_dump() for e in evidence]})
    return evidence


async def run_all(tracer: Tracer, pool: McpPool, factory: EvidenceFactory, plan: Plan, u: Understanding,
                  evidence: list[EvidenceItem], as_of: str, cfg: AgentConfig, attempt: int) -> list[EvidenceItem]:
    """erp_sql first (the others need its material ids and contract id), then the remaining sources in parallel."""
    goals: dict[str, list[str]] = {}
    for step in plan.steps:
        goals.setdefault(step.source, []).append(step.goal)
    new: list[EvidenceItem] = []
    if "erp_sql" in goals:
        new += await run_worker(tracer, pool, factory, "erp_sql", goals.pop("erp_sql"),
                                context_for(u, evidence, as_of), cfg, attempt)
    context = context_for(u, evidence + new, as_of)
    results = await asyncio.gather(*(run_worker(tracer, pool, factory, s, g, context, cfg, attempt)
                                     for s, g in goals.items() if s != "supply_calc"))
    for r in results:
        new += r
    return new
