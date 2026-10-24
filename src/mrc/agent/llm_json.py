"""Ask the LLM for a JSON object and validate it against a pydantic model, with one traced repair."""

from __future__ import annotations

import json
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from mrc.baselines import llm_client
from mrc.tracing import llm as traced_llm
from mrc.tracing.tracer import Tracer

T = TypeVar("T", bound=BaseModel)


def extract_json(text: str) -> Any:
    """The JSON object in a model reply, tolerating code fences and text around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start : end + 1])


def ask_json(tracer: Tracer, model_cls: type[T], *, system: str, user: str, repairs: int = 1) -> T:
    """Call the LLM; on invalid JSON or a schema miss, log a 'repair' event and ask again (up to `repairs` times)."""
    client = llm_client.client()
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in range(repairs + 1):
        response = traced_llm.chat(
            tracer, client, model=llm_client.model(), max_tokens=llm_client.max_tokens(), messages=messages,
            extra_body=llm_client.extra_body(),
        )
        text = response.choices[0].message.content or ""
        try:
            return model_cls.model_validate(extract_json(text))
        except (ValueError, ValidationError) as exc:
            problem = " ".join(str(exc).split())[:200]
            if attempt == repairs:
                raise
            tracer.repair(f"{model_cls.__name__} reply was invalid: {problem}", detail={"reply": text})
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"That reply was not valid ({problem}). "
                                                     "Reply with ONLY the corrected JSON object."}]
    raise AssertionError("unreachable")
