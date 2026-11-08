"""Composer: word the card. It receives only computed results, never raw tool output (design 5.4)."""

from __future__ import annotations

import asyncio
import json

from pydantic import BaseModel, Field

from mrc.agent import prompts
from mrc.agent.llm_json import ask_json
from mrc.agent.models import Computation
from mrc.tracing.tracer import Tracer


class Wording(BaseModel):
    headline: str
    why: list[str] = Field(default_factory=list)


def template_wording(verdict: str, comp: Computation) -> Wording:
    """Deterministic fallback used when the model's text keeps containing numbers we cannot trace."""
    ordered = sorted(comp.key_numbers, key=lambda k: k.text != comp.must_state)  # the answer figure first
    shown = "; ".join(f"{k.label} {k.text}" for k in ordered[:4])
    lead = "" if verdict == "N/A" else f"Verdict: {verdict}. "
    return Wording(headline=f"{lead}{shown}".strip(), why=[])


async def run(tracer: Tracer, question: str, comp: Computation, confidence: str, caveats: list[str], attempt: int,
              fix: list[str] | None = None) -> Wording:
    payload = {"question": question, "confidence": confidence,
               # a quantity question has no yes/no verdict: do not show "N/A", the model reads it as "does not apply"
               **({"verdict": comp.verdict} if comp.verdict != "N/A" else {"answer_type": "a quantity, not a yes/no"}),
               **({"must_state_in_headline": comp.must_state} if comp.must_state else {}),
               "key_numbers": [{"label": k.label, "text": k.text} for k in comp.key_numbers],
               "caveats": caveats[:6], **({"problems_with_your_previous_text": fix} if fix else {})}
    with tracer.stage("composer", attempt=attempt, input=payload) as stage:
        wording = await asyncio.to_thread(ask_json, tracer, Wording, system=prompts.COMPOSER, user=json.dumps(payload, indent=1))
        wording.why = wording.why[:3]
        stage.done(f"Wrote a headline and {len(wording.why)} bullets", detail=wording.model_dump())
    return wording
