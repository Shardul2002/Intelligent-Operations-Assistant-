"""B1 baseline (requirements.md 11.2): an LLM with no tools at all - the hallucination
reference. No MCP, no erp_sql, nothing: just the question against the model's own
"knowledge". Every other baseline (B2, B3, B4) is measured against this to show that
tool access and structure actually earn their keep (instructions.md section 7: "report
where the simple baseline wins - that is a finding, not an embarrassment").

LLM access goes through OpenRouter's OpenAI-compatible API (TR-2), same as B2.
"""

from __future__ import annotations

import os

from openai import OpenAI

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-5")  # TR-2: record in every trace
MAX_TOKENS = 600

SYSTEM_PROMPT = """You are asked a question about a specific company's materials,
projects, stock and purchase orders. You have NO access to that company's data and no
tools - you cannot look anything up. Answer as best you can, but be explicit that this
is an unverified guess: do not invent specific project names, material IDs, quantities
or dates as if they were real records. Say plainly that you cannot verify this without
access to the actual data.
"""


def run(question: str) -> str:
    client = OpenAI(base_url=OPENROUTER_BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"])
    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ],
    )
    return response.choices[0].message.content or ""
