"""B1 baseline (requirements.md 11.2): an LLM with no tools at all - the hallucination
reference. No MCP, no erp_sql, nothing: just the question against the model's own
"knowledge". Every other baseline (B2, B3, B4) is measured against this to show that
tool access and structure actually earn their keep (instructions.md section 7: "report
where the simple baseline wins - that is a finding, not an embarrassment").

LLM access goes through a shared OpenAI-compatible client (mrc.baselines.llm_client,
TR-2) so the provider/model can be swapped without touching this file, same as B2.
"""

from __future__ import annotations

from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer

PROMPT_VERSION = "b1-v1"

SYSTEM_PROMPT = """You are asked a question about a specific company's materials,
projects, stock and purchase orders. You have NO access to that company's data and no
tools - you cannot look anything up. Answer as best you can, but be explicit that this
is an unverified guess: do not invent specific project names, material IDs, quantities
or dates as if they were real records. Say plainly that you cannot verify this without
access to the actual data.
"""


def run(question: str, tracer: Tracer) -> str:
    """One LLM call, no tools. The call is traced inside a single 'answer' stage."""
    with tracer.stage("answer") as stage:
        response = traced_llm.chat(
            tracer, llm_client.client(), model=llm_client.model(), max_tokens=llm_client.max_tokens(),
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ],
            extra_body=llm_client.extra_body(),
        )
        answer = response.choices[0].message.content or ""
        stage.done("Answered from the model's own knowledge, no tools", detail={"answer": answer})
    return answer
