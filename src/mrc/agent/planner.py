"""Planner: decide which sources to consult. Then a code validator checks the plan before anything runs (design 5.1)."""

from __future__ import annotations

import asyncio
import json

from mrc.agent import prompts
from mrc.agent.config import AgentConfig
from mrc.agent.llm_json import ask_json
from mrc.agent.models import Plan, Understanding
from mrc.tracing.tracer import Tracer


def validate(plan: Plan, catalog: dict[str, list[str]], required: list[str]) -> list[str]:
    """Reasons the plan is unusable (empty = fine): unknown sources, duplicate ids, missing required sources."""
    problems = []
    if not plan.steps:
        problems.append("the plan has no steps")
    ids = [s.id for s in plan.steps]
    if len(ids) != len(set(ids)):
        problems.append("step ids are not unique")
    for s in plan.steps:
        if s.source not in catalog:
            problems.append(f"step {s.id} uses unknown source '{s.source}' (known: {', '.join(sorted(catalog))})")
        for d in s.depends_on:
            if d not in ids:
                problems.append(f"step {s.id} depends on unknown step '{d}'")
    used = {s.source for s in plan.steps}
    problems += [f"required source '{src}' is not in the plan" for src in required if src not in used]
    return problems


async def run(tracer: Tracer, u: Understanding, catalog: dict[str, list[str]], cfg: AgentConfig, attempt: int,
              feedback: str | None = None) -> Plan:
    required = cfg.required_sources.get(u.intent, [])
    user = json.dumps({
        "intent": u.intent, "project_id": u.project_id, "contract_id": u.contract_id, "project_type": u.project_type,
        "material": u.material, "weeks_late": u.weeks_late,
        "sources": {s: tools for s, tools in catalog.items() if s != "supply_calc"},
        **({"previous_attempt_missing": feedback} if feedback else {})}, indent=1)
    with tracer.stage("planner", attempt=attempt, input={"understanding": u.model_dump(), "feedback": feedback}) as stage:
        plan = await asyncio.to_thread(ask_json, tracer, Plan, system=prompts.PLANNER, user=user)
        problems = validate(plan, catalog, required)
        if problems:  # one repair, with the validator's reasons
            tracer.repair("plan rejected: " + "; ".join(problems), detail={"plan": plan.model_dump()})
            retry_user = user + "\n\nYour previous plan was rejected: " + "; ".join(problems) + ". Fix these and reply with the JSON again."
            plan = await asyncio.to_thread(ask_json, tracer, Plan, system=prompts.PLANNER, user=retry_user)
            problems = validate(plan, catalog, required)
        if problems:
            raise ValueError("planner could not produce a valid plan: " + "; ".join(problems))
        sources = {}
        for s in plan.steps:
            sources[s.source] = sources.get(s.source, 0) + 1
        stage.done("Planned " + str(len(plan.steps)) + " steps: " + ", ".join(f"{k} x{v}" for k, v in sources.items()),
                   detail={"plan": plan.model_dump()})
    return plan
