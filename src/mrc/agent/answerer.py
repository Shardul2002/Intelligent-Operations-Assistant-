"""The answer step: a fresh, short context that turns what was gathered into the verdict, confidence and key numbers.

It sees the question, the rulebook, the detected signals, every calculation result and every data result - and none of
the gathering conversation. It cannot call tools. Its reply goes through the same guardrails as before (every key number
cites a result that contains it; every signal is disclosed) and is sent back with the exact problems, a limited number
of times. The composer then words the card from the accepted answer.
"""

from __future__ import annotations

import json
from typing import Any

from mrc.agent import guardrails, prompts, untrusted
from mrc.agent.config import AgentConfig, load_rulebook
from mrc.agent.llm_json import extract_json
from mrc.agent.models import Insufficient, Submission
from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer

ARGS_SHOWN = 200  # characters of a call's arguments shown next to its result; the result itself is shown whole


def evidence_text(run: Any) -> str:
    """What was gathered, each result under its [call_N] / [calc_N] tag so the answer can cite it."""
    parts = []
    if run.book.current:
        parts.append("Detected data-quality signals (each must be disclosed):\n"
                     + "\n".join(f"{sid} [{s.kind}] {s.summary}" for sid, s in run.book.current.items()))
    else:
        parts.append("No data-quality signals were detected.")
    for c in run.calcs:
        extra = "".join(f"\n{label}: {'; '.join(items)}" for label, items in (("assumptions", c.assumptions), ("warnings", c.warnings)) if items)
        inputs = json.dumps(c.args, default=str, separators=(",", ":"))
        parts.append(f"[{c.id}] supply_calc.{c.tool}\ninputs: {inputs}\nresult: {json.dumps(c.result, default=str)}{extra}")
    for ref, label, args, payload in run.data:
        shown = json.dumps(args, default=str)
        server = label.split(".")[0]
        parts.append(f"[{ref}] {label}({shown if len(shown) <= ARGS_SHOWN else shown[:ARGS_SHOWN] + '...'})\n"
                     f"{untrusted.wrap(server, payload)}")
    return "\n\n".join(parts)


def _briefing(state: Any, more_allowed: bool) -> str:
    """Which sources the plan used, what the answer step reported missing before, and whether it may ask for more."""
    unused = [s for s in state.available if s not in state.sources]
    lines = [f"Sources used: {', '.join(state.sources) or 'none'}. Sources not used: {', '.join(unused) or 'none'}."]
    if state.gaps:
        said = "; ".join(g.what for g in state.gaps[-1])
        lines.append(f"You reported these gaps before: {said}. More evidence has been gathered since.")
    lines.append("More gathering is allowed: if a fact the question needs is missing, reply with the insufficient form."
                 if more_allowed else
                 "More gathering is NOT allowed: answer with what you have; if a fact is still missing, give confidence LOW and "
                 "list it in not_verified.")
    return "\n".join(lines)


def run(tracer: Tracer, state: Any, question: str, cfg: AgentConfig, more_allowed: bool = False) -> Submission | Insufficient | None:
    """The accepted Submission, an Insufficient (only if more gathering is allowed) saying what is missing, or None if the
    model never produced a valid reply. A submission that still breaks a guardrail after the allowed repairs is returned
    with its problems added to state.violations."""
    client = llm_client.client()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompts.answer(state.as_of, load_rulebook())},
        {"role": "user", "content": f"Question: {question}\n\n"
                                    + (f"Earlier in this conversation:\n{state.history}\n\n" if getattr(state, "history", "") else "")
                                    + f"{_briefing(state, more_allowed)}\n\n{evidence_text(state)}"}]
    attempts = cfg.budget.max_repairs + 1
    for attempt in range(1, attempts + 1):
        text = traced_llm.chat(tracer, client, model=llm_client.model(), max_tokens=llm_client.max_tokens(),
                               messages=messages, extra_body=llm_client.extra_body()).choices[0].message.content or ""
        last = attempt == attempts
        try:
            data = extract_json(text)
            if isinstance(data, dict) and data.get("status") == "insufficient":
                if more_allowed:
                    return Insufficient.model_validate(data)
                raise ValueError("no more gathering is allowed: answer with what you have, confidence LOW, and list each "
                                 "missing fact in not_verified")
            sub = Submission.model_validate(data)
        except ValueError as exc:  # no JSON, bad JSON, or the wrong shape
            if last:
                return None
            reason = f"Your reply was not valid ({' '.join(str(exc).split())[:200]}). Reply with ONLY the corrected JSON object."
        else:
            problems = guardrails.check_answer(sub, state.seen, state.book.current, state.calcs, can_gather=more_allowed)
            if not problems:
                return sub
            if last:
                state.violations += problems  # the card goes out with these listed and confidence LOW
                return sub
            reason = "Answer not accepted. Fix and reply with the full corrected JSON object:\n- " + "\n- ".join(problems)
        tracer.repair(reason.splitlines()[0][:200], detail={"reply": text, "problems": reason})
        messages += [{"role": "assistant", "content": text}, {"role": "user", "content": reason}]
    return None
