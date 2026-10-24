"""The B4 state machine (design 3): gatekeeper -> planner -> workers -> reconciler -> calculator -> composer -> verifier.

Plain Python, one function. Every stage is a traced stage; every non-'continue' transition is a traced decision with a
reason (replan, repair, clarify, abstain). Budgets come from configs/agent.yaml.
"""

from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Any

from mrc.agent import calculator, composer, gatekeeper, planner, verifier, workers
from mrc.agent.config import AgentConfig, load_config, world_as_of
from mrc.agent.mappers import EvidenceFactory
from mrc.agent.mcp_pool import McpPool
from mrc.agent.models import AnswerCard, Computation, Conflict, Outcome
from mrc.agent.reconciler import Reconciled, missing, reconcile
from mrc.tracing.tracer import Tracer


def conflict_line(c: Conflict) -> str:
    who = " ".join(str(v) for v in c.entity.values() if v)
    seen = " vs ".join(f"{v.get('po_line_id') or v['source']} {v['value']:g}" if isinstance(v["value"], (int, float))
                       else f"{v['source']} {v['value']}" for v in c.values)
    return f"Conflict - {c.attribute} {who}: {seen}. Used {c.value_used:g}. Rule: {c.rule_applied}."


def confidence_level(rec: Reconciled, comp: Computation, gaps: list[str], budget_hit: bool) -> str:
    """LOW: missing data, an incomplete calculation or a spent budget. MEDIUM: a conflict resolved by rule, or stale /
    unit-less data. HIGH: everything fresh and agreeing (requirements.md 9.4)."""
    if gaps or not comp.complete or budget_hit or comp.verdict == "CANNOT DETERMINE":
        return "LOW"
    if rec.conflicts or rec.caveats:
        return "MEDIUM"
    return "HIGH"


async def run(question: str, tracer: Tracer, as_of: str | None = None, cfg: AgentConfig | None = None) -> Outcome:
    cfg, as_of = cfg or load_config(), as_of or world_as_of()
    factory, evidence = EvidenceFactory(), []
    async with AsyncExitStack() as stack:
        with tracer.stage("setup") as stage:
            pool = await stack.enter_async_context(McpPool(cfg.budget.max_tool_calls))
            stage.done(f"Started {len(pool.sources())} MCP servers", detail={"catalog": pool.catalog()})

        u = await gatekeeper.run(tracer, pool, question)
        if u.decision != "continue":
            return Outcome(kind=u.decision, message=u.message, options=u.options)

        # --- plan, retrieve, reconcile; replan (bounded) when evidence is missing ---------------------------------
        rec, gaps, feedback = None, [], None
        for attempt in range(1, cfg.budget.max_replans + 2):
            plan = await planner.run(tracer, u, pool.catalog(), cfg, attempt, feedback)
            evidence += await workers.run_all(tracer, pool, factory, plan, u, evidence, as_of, cfg, attempt)
            with tracer.stage("reconciler", attempt=attempt) as stage:
                rec = reconcile(evidence, as_of, cfg)
                gaps = missing(u, rec, cfg)
                can_replan = attempt <= cfg.budget.max_replans and pool.calls < cfg.budget.max_tool_calls
                stage.done(f"{len(rec.conflicts)} conflicts, {len(rec.caveats)} caveats"
                           + (f"; missing: {'; '.join(gaps)}" if gaps else ""),
                           decision="replan" if gaps and can_replan else "continue", reason="; ".join(gaps) or None,
                           detail={"conflicts": [c.model_dump() for c in rec.conflicts], "caveats": rec.caveats,
                                   "notes": rec.notes, "missing": gaps})
            if not gaps or not can_replan:
                break
            feedback = "; ".join(gaps)
            tracer.replan(feedback)

        # --- calculate ---------------------------------------------------------------------------------------
        with tracer.stage("calculator") as stage:
            comp = calculator.run(tracer, u, rec)
            stage.done(f"Verdict {comp.verdict}; {len(comp.calc_results)} supply_calc calls",
                       detail=comp.model_dump())

        budget_hit = pool.calls >= cfg.budget.max_tool_calls and bool(gaps)
        confidence = confidence_level(rec, comp, gaps, budget_hit)
        caveats = rec.caveats + [conflict_line(c) for c in rec.conflicts] + rec.notes + comp.notes
        if budget_hit:
            caveats.append("Partial answer: the tool-call budget ran out before all evidence was gathered.")
        nums, dates = verifier.allowed(comp, evidence, comp.calc_results)

        # --- word it, verify the wording, repair once --------------------------------------------------------------
        wording, fix = None, None
        for attempt in (1, 2):
            wording = await composer.run(tracer, question, comp, confidence, caveats, attempt, fix)
            with tracer.stage("verifier", attempt=attempt) as stage:
                bad = verifier.unsupported(wording.headline + " " + " ".join(wording.why), nums, dates)
                if comp.must_state and comp.must_state not in wording.headline:
                    bad.append(f"the headline must state {comp.must_state}")
                stage.done("Every number and date in the wording traces to a result" if not bad
                           else f"Unsupported in the wording: {', '.join(bad)}",
                           decision="continue" if not bad else "repair", reason=", ".join(bad) or None)
            if not bad:
                break
            if attempt == 1:
                tracer.repair(f"the wording used numbers or dates no result supports: {', '.join(bad)}")
                fix = bad
        else:
            wording = composer.template_wording(comp.verdict, comp)
            caveats.append("The model's wording was replaced by a template: it kept citing figures the results do not support.")

        card = AnswerCard(verdict=comp.verdict, confidence=confidence, headline=wording.headline, key_numbers=comp.key_numbers,
                          why=wording.why, conflicts_and_caveats=caveats, not_verified=gaps, trace_id=tracer.trace_id)
        return Outcome(kind="card", card=card, evidence=evidence, conflicts=rec.conflicts, calc_results=comp.calc_results)
