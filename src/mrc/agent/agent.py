"""B4: an agent that plans and gathers at runtime, then a separate step that writes the answer
(docs/design/b4-pipeline.md, project.md D19, D22).

Gathering: the agent decides which sources, tools and calculations to use and in what order; nothing here encodes a plan.
This module runs the loop and applies the guardrails (guardrails.py) to what the agent does:
- data tools run through McpPool (shared budget, traced); each result becomes Evidence Items (mappers.py) and is tagged
  [call_N] so it can be cited; supply_calc results are tagged [calc_N];
- signals.py detects data-quality facts in the evidence; each is shown to the agent (sig_N);
- the loop ends on done_gathering, ask_user or abstain.
Answering (answerer.py): a fresh context with the rulebook and everything gathered writes the verdict, confidence and key
numbers, under the same guardrails; then the composer words the card and the verifier checks it.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from mrc.agent import answerer, composer, guardrails, prompts, signals, untrusted, verifier
from mrc.agent.config import load_config, load_rulebook, world_as_of
from mrc.agent.mappers import EvidenceFactory, map_result
from mrc.agent.mcp_pool import BudgetExceeded, McpPool
from mrc.agent.models import (AgentResult, AnswerCard, CalcResult, Computation, EvidenceItem, Gap, Insufficient, Submission)
from mrc.agent.session import Session
from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer

CALC_SERVER = "supply_calc"
DRAFT_SERVER = "drafts"
WORDING_ATTEMPTS = 2  # composer tries before the deterministic template is used

_STEPS = {"type": "array", "items": {"type": "string"}, "description": "Short plain-English steps."}
_TEXT_LIST = {"type": "array", "items": {"type": "string"}}
_SOURCES = {"type": "array", "description": "Every source you will use (the complete list), each with the reason. Only these sources' tools are available.",
            "items": {"type": "object", "properties": {"source": {"type": "string"}, "why": {"type": "string"}},
                      "required": ["source", "why"]}}

LOCAL_TOOLS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "record_plan",
        "description": "Record your plan before using any data tool: the sources you need and why, and your steps. Call once, first.",
        "parameters": {"type": "object", "properties": {"sources": _SOURCES, "steps": _STEPS}, "required": ["sources", "steps"]}}},
    {"type": "function", "function": {
        "name": "update_plan",
        "description": "Replace your plan when what you learned changes it, for example to add a source. Limited number of revisions.",
        "parameters": {"type": "object", "properties": {"sources": _SOURCES, "steps": _STEPS, "reason": {"type": "string"}},
                       "required": ["sources", "steps", "reason"]}}},
    {"type": "function", "function": {
        "name": "ask_user",
        "description": "Ask one clarifying question when an ambiguity would change the answer. Ends the run.",
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}, "options": _TEXT_LIST},
                       "required": ["question"]}}},
    {"type": "function", "function": {
        "name": "abstain",
        "description": "Stop without an answer because the data needed is in no source. Say what is missing.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
    {"type": "function", "function": {
        "name": "done_gathering",
        "description": "Call when you have gathered and calculated what the answer needs. A separate step writes the answer.",
        "parameters": {"type": "object", "properties": {}}}},
]
LOCAL_NAMES = {t["function"]["name"] for t in LOCAL_TOOLS}


class _Run:
    """Everything one run accumulates. The conversation lives in `messages`; this holds what the guardrails check."""

    def __init__(self, question: str, as_of: str) -> None:
        self.as_of = as_of
        self.context = f"{question} {as_of}"  # text the agent was given outright, so numbers in it need no tool result
        self.plan: list[str] = []
        self.sources: dict[str, str] = {}  # the sources the plan names -> why; only their tools (and supply_calc) are exposed
        self.available: list[str] = []  # every data source that exists
        self.replans = 0
        self.gap_rounds = 0
        self.gaps: list[list[Gap]] = []  # what the answer step said was missing, per round
        self.in_gap_round = False  # a plan revision while closing gaps does not use the replan budget
        self.repair_turn = False  # the next agent turn repairs the plan after a gap report
        self.out_of_plan = 0
        self.repairs = 0
        self.budget_out = False
        self.ready = False  # the agent called done_gathering
        self.calls = 0
        self.calc_n = 0
        self.factory = EvidenceFactory()
        self.evidence: list[EvidenceItem] = []
        self.calcs: list[CalcResult] = []
        self.data: list[tuple[str, str, dict[str, Any], str]] = []  # (ref, 'server.tool', args, result) of data calls
        self.seen = guardrails.Provenance()
        self.seen.add_text("question", self.context)
        self.book = guardrails.SignalBook()
        self.violations: list[str] = []
        self.history = ""  # what was asked and answered in earlier turns, for the answer step
        self.prior: dict[str, Any] | None = None  # the card of the last answered turn, for a what-if to compare with

    def snapshot(self) -> dict[str, Any]:
        """Everything a later turn needs, as plain JSON-able data."""
        return {"plan": self.plan, "sources": self.sources, "calls": self.calls, "calc_n": self.calc_n, "factory_n": self.factory._n,
                "evidence": [e.model_dump() for e in self.evidence], "calcs": [c.model_dump() for c in self.calcs],
                "data": [list(d) for d in self.data], "seen": self.seen.to_dict(), "book": self.book.to_dict(), "context": self.context}

    @classmethod
    def restore(cls, snap: dict[str, Any], as_of: str) -> "_Run":
        run = cls("", as_of)
        run.plan, run.sources, run.calls, run.calc_n = snap["plan"], snap["sources"], snap["calls"], snap["calc_n"]
        run.factory._n = snap["factory_n"]
        run.evidence = [EvidenceItem(**e) for e in snap["evidence"]]
        run.calcs = [CalcResult(**c) for c in snap["calcs"]]
        run.data = [tuple(d) for d in snap["data"]]  # type: ignore[misc]
        run.seen, run.book, run.context = guardrails.Provenance.from_dict(snap["seen"]), guardrails.SignalBook.from_dict(snap["book"]), snap["context"]
        return run

    def begin_turn(self, text: str) -> None:
        """A new user message: the per-turn budgets start again, the unresolved problems of the last turn do not carry over, and what
        the user wrote counts as given (a number or date in it needs no tool result, which is how a what-if input is allowed)."""
        self.replans = self.gap_rounds = self.repairs = 0
        self.in_gap_round = self.repair_turn = self.budget_out = self.ready = False
        self.gaps, self.violations = [], []
        self.context += " " + text
        self.seen.add_text(f"user_{sum(k.startswith('user_') for k in self.seen.texts) + 1}", text)


def _note(items: list[tuple[str, Any]]) -> str:
    return "\n".join(f"[new data-quality signal {sid} ({s.kind})] {s.summary}" for sid, s in items)


def _parse_calc(run: _Run, tool: str, args: dict[str, Any], payload: str, ref: str) -> None:
    try:
        data = json.loads(payload)
    except ValueError:
        return
    if isinstance(data, dict) and "result" in data and "error" not in data:
        run.calcs.append(CalcResult(id=ref, tool=tool, args=args, result=data["result"],
                                    assumptions=list(data.get("assumptions") or []), warnings=list(data.get("warnings") or [])))


def _draft_problems(run: _Run, args: dict[str, Any]) -> list[str]:
    """What in a draft traces to nothing: a figure, a date or a name the results (or the user's own words) do not contain."""
    text = " . ".join(str(args.get(k, "")) for k in ("to", "subject", "body"))
    nums = run.seen.known_numbers() | set(verifier._numbers_in(run.context))
    dates = run.seen.known_dates() | set(verifier._dates_in(run.context))
    problems = [f"{b} appears in no result" for b in verifier.unsupported(text, nums, dates)]
    problems += [f"the name {g} appears in no result" for g in verifier.ungrounded_names(text, run.seen.corpus())]
    return problems


async def _data_tool(run: _Run, pool: McpPool, tracer: Tracer, cfg, server: str, tool: str, args: dict[str, Any]) -> str:
    """Call one MCP tool for the agent; returns the text the agent sees (the result, tagged, plus any new signals)."""
    if server == CALC_SERVER:
        problems = guardrails.check_calc_args(args, run.seen, run.context)
        if problems:
            run.repairs += 1
            reason = f"calculation inputs not traceable: {'; '.join(problems)}"
            if run.repairs <= cfg.budget.max_repairs:
                tracer.repair(f"{server}.{tool} refused: {reason}", detail={"args": args})
                return ("Rejected, nothing was calculated: " + reason + ". Pass values exactly as they appear in earlier "
                        "[call_N] / [calc_N] results; do not compute them yourself. A figure you worked out (a rate, a total, a "
                        "difference, or a total over several rows such as stock across stores) is in no result: get it from a supply_calc tool "
                        "first (availability_waterfall nets and sums stock rows), or pass the quantities and dates it is made from, as the "
                        "results show them, to a tool that takes them.")
            run.violations.append(f"{tool}: {reason}")  # repairs used up: let it through, but it is on the card
    if server == DRAFT_SERVER:
        problems = _draft_problems(run, args)
        if problems:
            run.repairs += 1
            tracer.repair(f"{server}.{tool} refused: {'; '.join(problems)}", detail={"args": args})
            return ("Draft not saved: " + "; ".join(problems) + ". Every figure, date and name in a draft must come from the results you "
                    "were shown (or from what the user wrote). Rewrite it using only those.")
    try:
        payload, span = await pool.call(tracer, server, tool, args)
    except BudgetExceeded:
        run.budget_out = True
        return "Tool-call budget used up. Call done_gathering with what you have, or abstain."
    if server == CALC_SERVER:
        run.calc_n += 1
        ref = f"calc_{run.calc_n}"
        _parse_calc(run, tool, args, payload, ref)
    else:
        run.calls += 1
        ref = f"call_{run.calls}"
        run.evidence += map_result(run.factory, server, tool, args, payload, span)
        run.data.append((ref, f"{server}.{tool}", args, payload))
    run.seen.add(ref, payload)
    found = signals.detect(run.evidence, run.as_of, cfg) + signals.detect_unused_reservations(run.evidence, run.calcs, cfg)
    notes = _note(run.book.update(found))
    return f"[{ref}]\n{untrusted.wrap(server, payload)}" + (f"\n{notes}" if notes else "")


def _template_card(sub: Submission | None, verdict: str, headline: str, trace_id: str, caveats: list[str]) -> AnswerCard:
    return AnswerCard(verdict=verdict, confidence="LOW", headline=headline, key_numbers=sub.key_numbers if sub else [],
                      why=[], conflicts_and_caveats=caveats, trace_id=trace_id)


async def _compose(run: _Run, tracer: Tracer, question: str, sub: Submission, caveats: list[str]) -> AnswerCard:
    answer = next((k for k in sub.key_numbers if k.headline), None)  # the figure the headline must state
    comp = Computation(verdict=sub.verdict, key_numbers=sub.key_numbers, calc_results=run.calcs,
                       must_state=answer.text if answer else None)
    confidence = "LOW" if run.violations else sub.confidence
    nums, dates = verifier.allowed(comp, run.evidence, run.calcs)
    dates |= run.seen.known_dates()  # a date in any result the run was shown may be written in the card
    fix: list[str] | None = None
    wording = None
    for attempt in range(1, WORDING_ATTEMPTS + 1):
        try:
            wording = await composer.run(tracer, question, comp, confidence, caveats, attempt, fix)
        except Exception as exc:  # unreadable model reply: fall back to the template below
            tracer.error(type(exc).__name__, str(exc), recovered=True)
            wording = None
            break
        with tracer.stage("verifier", attempt) as stage:
            problems = [f"{b} appears in no result; remove it or use a number from key_numbers"
                        for b in verifier.unsupported(" ".join([wording.headline, *wording.why]), nums, dates)]
            labels = " ".join(f"{k.label} {k.text}" for k in sub.key_numbers)
            problems += [f"{g} appears in no result; remove it or use a name from the results"
                         for g in verifier.ungrounded_names(" . ".join([wording.headline, *wording.why]), run.seen.corpus() + " " + labels)]
            if answer and not verifier.states(wording.headline, answer.value):
                problems.append(f"the headline must state the answer figure {answer.text}")
            stage.done("The wording is supported and states the answer figure" if not problems else "; ".join(problems),
                       decision="continue" if not problems else "repair", detail={"problems": problems})
        if not problems:
            break
        tracer.repair("wording refused: " + "; ".join(problems))
        fix, wording = problems, None
    if wording is None:
        wording = composer.template_wording(sub.verdict, comp)
    return AnswerCard(verdict=sub.verdict, confidence=confidence, headline=wording.headline, key_numbers=sub.key_numbers,
                      why=wording.why, conflicts_and_caveats=caveats, not_verified=sub.not_verified + [f"Unresolved check: {v}" for v in run.violations], actions=sub.actions,
                      do_nothing=sub.do_nothing, escalation=sub.escalation, what_if=sub.what_if, trace_id=tracer.trace_id)


def _caveats(run: _Run, sub: Submission) -> list[str]:
    lines = [f"{run.book.current[d.signal_id].summary} -> {d.handling}" for d in sub.disclosed if d.signal_id in run.book.current]
    return lines + [f"Assumption: {a}" for a in sub.assumptions]


def _result(run: _Run, outcome: str, card: AnswerCard | None = None, question: str | None = None) -> AgentResult:
    return AgentResult(outcome=outcome, card=card, question_for_user=question, plan=run.plan, evidence=run.evidence,
                       calcs=run.calcs, signals=run.book.current, violations=run.violations, tool_calls=run.calls + run.calc_n,
                       sources=list(run.sources), gap_rounds=run.gap_rounds, out_of_plan=run.out_of_plan)


def _end(stage, run: _Run, outcome: str, summary: str, decision: str, *, reason: str | None = None,
         card: AnswerCard | None = None, question: str | None = None, **extra: Any) -> AgentResult:
    """Close the agent stage and build the result. The trace keeps the outcome and the final card (what a scorer reads)."""
    result = _result(run, outcome, card, question)
    stage.done(summary, decision=decision, reason=reason,
               detail={"outcome": outcome, "plan": run.plan, "sources": list(run.sources), "gap_rounds": run.gap_rounds,
                       "out_of_plan": run.out_of_plan, "violations": run.violations, "question_for_user": question,
                       "card": card.model_dump() if card else None, **extra})
    return result


def _gap_message(gaps: list[Gap]) -> str:
    lines = "\n".join(f"- {g.what}" + (f" (why: {g.why})" if g.why else "") + (f" [maybe in: {g.source}]" if g.source else "")
                      for g in gaps)
    return ("The answer step cannot answer yet. Evidence it found missing:\n" + lines + "\n"
            "Repair your plan: use update_plan (the complete list of sources, with the reason) if a source must be added, call only "
            "the additional tools these gaps need, and then call done_gathering. Do not repeat calls already made. If no source "
            "can supply a gap, call done_gathering anyway.")


def _resume_messages(messages: list[dict[str, Any]], answer: str | None) -> bool:
    """Make the conversation continuable after a turn that stopped early. ask_user (and abstain) end a turn with the model's last tool
    calls unanswered or answered with nothing; give each one a result, and put the user's reply in as ask_user's result. Returns
    whether the reply was delivered that way."""
    last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "assistant"), None)
    if last is None:
        return False
    results = {m["tool_call_id"]: m for m in messages[last + 1:] if m.get("role") == "tool"}
    delivered = False
    for call in messages[last].get("tool_calls") or []:
        is_ask = call["function"]["name"] == "ask_user"
        said = f"The user answered: {answer}" if is_ask and answer else None
        if call["id"] in results:
            if said and not results[call["id"]]["content"]:
                results[call["id"]]["content"], delivered = said, True
        else:
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": said or "Not run."})
            delivered = delivered or said is not None
    return delivered


async def _converse(state: _Run, pool: McpPool, tracer: Tracer, cfg, messages: list[dict[str, Any]], question: str) -> AgentResult:
    """One turn: gather, answer, and send the agent back for what is missing, until there is an answer, a question or a stop."""
    round_, answered_at = 0, -1  # the tool calls made when the answer step last ran
    while True:
        with tracer.stage("agent", round_ + 1, input={"question": question, "as_of": state.as_of}) as stage:
            ended = await _gather(state, pool, tracer, cfg, stage, messages)
            if ended is not None:
                return ended
        # A round that gathered nothing new cannot fill a gap: the answer step must answer with what it has.
        more = round_ < cfg.budget.max_gap_rounds and state.calls + state.calc_n > answered_at
        answered_at = state.calls + state.calc_n
        with tracer.stage("answer", round_ + 1, input={"calculations": [c.id for c in state.calcs],
                                                       "data_calls": [d[0] for d in state.data],
                                                       "signals": sorted(state.book.current)}) as stage:
            sub = await asyncio.to_thread(answerer.run, tracer, state, question, cfg, more)
            if isinstance(sub, Insufficient):
                round_ += 1
                state.gap_rounds, state.in_gap_round, state.ready = round_, True, False
                state.gaps.append(sub.missing)
                gaps = [g.model_dump() for g in sub.missing]
                stage.done(f"Evidence is not enough: {len(gaps)} gap(s); sent back to gathering (round {round_})",
                           decision="repair", reason="; ".join(g.what for g in sub.missing),
                           detail={"outcome": "insufficient", "gaps": gaps, "gap_rounds": round_})
                state.repair_turn = True
                messages.append({"role": "user", "content": _gap_message(sub.missing)})
                continue
            if sub is None:
                card = _template_card(None, "CANNOT DETERMINE", "The answer could not be written.", tracer.trace_id, state.violations)
                return _end(stage, state, "failed", "The answer step produced no valid answer", "failed", reason="no valid reply", card=card)
            card = await _compose(state, tracer, question, sub, _caveats(state, sub))
            if card.what_if is not None and state.prior:  # the earlier answer, from the session and not from the model
                card.what_if.base_verdict, card.what_if.base_headline = state.prior.get("verdict"), state.prior.get("headline")
            return _end(stage, state, "answered", f"Answered {sub.verdict}, confidence {card.confidence}", "continue", card=card,
                        submission=sub.model_dump())




async def turn(session: Session, text: str, tracer: Tracer) -> AgentResult:
    """One user message in a conversation (project.md D43): the first question, the answer to a clarifying question, a follow-up or a
    what-if. Evidence, calculations, provenance, signals and the plan carry over; the budgets are per turn. The session is updated
    in place (and saved if it has a path to save to by `session.save()`, which the caller decides)."""
    cfg = load_config()
    first = not session.messages
    state = _Run.restore(session.state, session.as_of) if session.state else _Run(text, session.as_of)
    if not first:
        state.begin_turn(text)
    state.history, state.prior = session.history(), session.last_card()
    async with McpPool(cfg.budget.max_tool_calls) as pool:
        state.available = [s for s in pool.sources() if s != CALC_SERVER]
        if first:
            messages = [{"role": "system", "content": prompts.agent(state.as_of, load_rulebook(), pool.guides())},
                        {"role": "user", "content": text}]
        else:
            messages = session.messages
            if session.pending:
                if not _resume_messages(messages, text):  # no ask_user call to answer: the reply still has to be said
                    messages.append({"role": "user", "content": f"Answer to your question: {text}"})
            else:
                _resume_messages(messages, None)
                messages.append({"role": "user", "content": "Follow-up from the user (the earlier results still stand: gather only what is "
                                                            f"new, and call update_plan if you need another source): {text}"})
        result = await _converse(state, pool, tracer, cfg, messages, text)
    session.messages, session.state = messages, state.snapshot()
    session.pending = result.question_for_user if result.outcome == "clarify" else None
    session.turns.append({"user": text, "outcome": result.outcome, "card": result.card.model_dump() if result.card else None,
                          "question_for_user": result.question_for_user, "trace_id": tracer.trace_id})
    return result


async def run(question: str, tracer: Tracer, as_of: str | None = None) -> AgentResult:
    """A single question with no conversation around it (what the baselines runner and the scenario cards use)."""
    return await turn(Session.new(as_of or world_as_of()), question, tracer)


def _exposed(state: _Run, pool: McpPool) -> list[dict[str, Any]]:
    """The tools the agent may see now: none of the data tools until a plan names sources, then only those sources' tools
    and the calculator's."""
    if not state.sources:
        return LOCAL_TOOLS
    return LOCAL_TOOLS + pool.agent_tools({*state.sources, CALC_SERVER})


async def _gather(state: _Run, pool: McpPool, tracer: Tracer, cfg, stage, messages: list[dict[str, Any]]) -> AgentResult | None:
    """The agent loop; `messages` is the whole conversation and is continued when the answer step sends the agent back.
    Returns the run's result if it ended here (clarify, abstain, failure); None if ready to answer."""
    client, nudges = llm_client.client(), {"text": 0, "glitch": 0}
    for _ in range(cfg.budget.max_llm_rounds):
        planning = not state.plan or state.repair_turn  # the turns that decide which sources to use
        state.repair_turn = False
        choice = traced_llm.chat(tracer, client, model=llm_client.planner_model() if planning else llm_client.model(),
                                 max_tokens=llm_client.max_tokens(), tools=_exposed(state, pool), messages=messages,
                                 extra_body=llm_client.extra_body()).choices[0]
        msg = choice.message
        if not msg.tool_calls:
            # An empty reply is a provider glitch (e.g. Gemini's MALFORMED_FUNCTION_CALL); text means the agent
            # did not finish. Each kind is sent back a limited number of times, counted apart, and traced.
            kind = "text" if msg.content else "glitch"
            nudges[kind] += 1
            if nudges[kind] > cfg.budget.max_repairs:
                card = _template_card(None, "CANNOT DETERMINE", "No answer was produced.", tracer.trace_id, state.violations)
                return _end(stage, state, "failed", "The agent stopped without finishing, asking or abstaining", "failed",
                            reason="no terminal tool call", card=card)
            if msg.content:
                messages.append({"role": "assistant", "content": msg.content})
                nudge = "Finish with done_gathering, ask_user or abstain."
            else:
                nudge = "Your last tool call could not be parsed. Call the tool again with valid JSON arguments."
            tracer.repair(f"reply had no tool call (finish_reason={choice.finish_reason})")
            messages.append({"role": "user", "content": nudge})
            continue
        messages.append({"role": "assistant", "content": msg.content,
                         "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})

        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except ValueError:
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": "Arguments were not valid JSON."})
                continue
            done, content = await _dispatch(state, pool, tracer, cfg, stage, tc.function.name, args)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
            if done is not None:
                return done
            if state.ready:
                stage.done(f"Finished gathering after {state.calls + state.calc_n} tool calls", decision="continue",
                           detail={"outcome": "gathered", "plan": state.plan, "sources": list(state.sources),
                                   "violations": state.violations})
                return None

    card = _template_card(None, "CANNOT DETERMINE", "No answer within the turn budget.", tracer.trace_id, state.violations)
    return _end(stage, state, "budget_exceeded", f"Stopped after {cfg.budget.max_llm_rounds} model turns without finishing",
                "failed", reason="max_llm_rounds used up", card=card)


def _read_sources(args: dict[str, Any], pool: McpPool) -> tuple[dict[str, str] | None, str]:
    """The sources a plan names -> why, or (None, what to tell the agent) if the list is unusable."""
    valid = sorted(s for s in pool.sources() if s != CALC_SERVER)
    raw = args.get("sources")
    if not isinstance(raw, list) or not raw:
        return None, f"Name at least one source in `sources`, each with a reason. The sources are: {', '.join(valid)}."
    chosen: dict[str, str] = {}
    for item in raw:
        name, why = (item.get("source"), item.get("why", "")) if isinstance(item, dict) else (item, "")
        if name not in valid:
            return None, f"{name!r} is not a source. The sources are: {', '.join(valid)} (supply_calc is always available)."
        chosen[str(name)] = str(why)
    return chosen, ""


async def _dispatch(state: _Run, pool: McpPool, tracer: Tracer, cfg, stage, name: str,
                    args: dict[str, Any]) -> tuple[AgentResult | None, str]:
    """Run one tool call from the agent. Returns (the run's result if this call ended it, text for the agent)."""
    if name == "record_plan":
        if state.plan:
            return None, "A plan is already recorded; use update_plan to change it."
        sources, problem = _read_sources(args, pool)
        if sources is None:
            return None, problem
        state.plan, state.sources = [str(s) for s in args.get("steps", [])], sources
        return None, f"Plan recorded. Tools available now: those of {', '.join(sources)}, and supply_calc."
    if name == "update_plan":
        if not state.in_gap_round and state.replans >= cfg.budget.max_replans:
            return None, "No plan revisions left. Continue, call done_gathering, or abstain."
        sources, problem = _read_sources(args, pool)
        if sources is None:
            return None, problem
        if not state.in_gap_round:
            state.replans += 1
        state.plan, state.sources = [str(s) for s in args.get("steps", [])], sources
        tracer.replan(str(args.get("reason", "")), detail={"steps": state.plan, "sources": list(sources)})
        return None, f"Plan updated. Tools available now: those of {', '.join(sources)}, and supply_calc."
    if name == "ask_user":
        options = args.get("options") or []
        text = str(args.get("question", "")) + (f" Options: {', '.join(map(str, options))}" if options else "")
        return _end(stage, state, "clarify", "The agent asked the user a question", "clarify", reason=text, question=text), ""
    if name == "abstain":
        reason = str(args.get("reason", ""))
        card = _template_card(None, "CANNOT DETERMINE", f"Cannot answer: {reason}", tracer.trace_id, state.violations)
        return _end(stage, state, "abstained", "The agent abstained", "abstain", reason=reason, card=card), ""
    if name == "done_gathering":
        if not state.plan:
            return None, "Record a plan with record_plan and gather evidence first."
        state.ready = True
        return None, "Gathering finished."

    resolved = pool.resolve(name)
    if resolved is None:
        return None, f"No tool named {name!r}."
    if not state.plan:
        return None, "Record a plan with record_plan before using data tools."
    server = resolved[0]
    if server != CALC_SERVER and server not in state.sources:
        state.out_of_plan += 1
        tracer.repair(f"{name} refused: {server} is not in the plan")
        return None, (f"{server} is not in your plan, so its tools are not available. If you need it, call update_plan with "
                      f"the complete list of sources and the reason (now: {', '.join(state.sources)}).")
    if state.budget_out:
        return None, "Tool-call budget used up. Call done_gathering with what you have, or abstain."
    return None, await _data_tool(state, pool, tracer, cfg, *resolved, args)


def run_sync(question: str, tracer: Tracer, as_of: str | None = None) -> AgentResult:
    return asyncio.run(run(question, tracer, as_of))


def turn_sync(session: Session, text: str, tracer: Tracer) -> AgentResult:
    return asyncio.run(turn(session, text, tracer))
