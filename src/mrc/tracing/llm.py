"""Traced LLM call with retries we own, so none are invisible.

The OpenAI client otherwise retries 429s/5xx silently (and Groq's free tier rate-limits often), which
hides how long a run actually waited. Here the client's own retries are turned off; this module retries
the failures worth retrying, logs each one as an llm_retry event (reason, wait), and logs the successful
request as an llm_call event. Anything else is logged as an error and raised.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import openai

from mrc.tracing.tracer import Tracer

MAX_RETRIES = 5  # per LLM call, after the first attempt
MAX_WAIT_S = 60.0  # never wait longer than this for one retry
BACKOFF_BASE_S = 2.0  # used when the server gives no retry-after: 2s, 4s, 8s ... capped at 30s
BACKOFF_CAP_S = 30.0

_RETRYABLE = (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError)


def _reason(exc: Exception) -> str:
    if isinstance(exc, openai.RateLimitError):
        return "429 rate limited"
    if isinstance(exc, openai.InternalServerError):
        return f"{getattr(exc, 'status_code', '5xx')} server error"
    if isinstance(exc, openai.APITimeoutError):
        return "timeout"
    return "connection error"


def _wait_seconds(exc: Exception, retry: int) -> float:
    """The server's retry-after if it sent one, else exponential backoff."""
    response = getattr(exc, "response", None)
    header = response.headers.get("retry-after") if response is not None else None
    if header:
        try:
            return min(float(header), MAX_WAIT_S)
        except ValueError:
            pass
    return min(BACKOFF_BASE_S * 2 ** (retry - 1), BACKOFF_CAP_S)


def chat(
    tracer: Tracer, client: Any, *, model: str, messages: list[dict[str, Any]], max_tokens: int,
    tools: list[dict[str, Any]] | None = None, extra_body: dict[str, Any] | None = None,
    max_retries: int = MAX_RETRIES, sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """One chat completion, traced. Returns the raw response object."""
    client = client.with_options(max_retries=0)
    kwargs: dict[str, Any] = dict(model=model, max_tokens=max_tokens, messages=messages)
    if tools:
        kwargs["tools"] = tools
    if extra_body:
        kwargs["extra_body"] = extra_body

    retry = 0
    while True:
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(**kwargs)
            break
        except _RETRYABLE as exc:
            retry += 1
            reason = _reason(exc)
            if retry > max_retries:
                tracer.error(type(exc).__name__, f"gave up after {max_retries} retries: {reason}")
                raise
            wait = _wait_seconds(exc, retry)
            tracer.llm_retry(reason=reason, wait_s=wait, attempt=retry)
            sleep(wait)
        except openai.APIError as exc:
            tracer.error(type(exc).__name__, str(exc))
            raise
    latency = time.perf_counter() - started

    choice = response.choices[0]
    usage = response.usage
    tracer.llm_call(
        model=model, messages=messages,
        response={"content": choice.message.content,
                  "tool_calls": [tc.model_dump() for tc in choice.message.tool_calls or []] or None},
        prompt_tokens=(usage.prompt_tokens or 0) if usage else 0,
        completion_tokens=(usage.completion_tokens or 0) if usage else 0,
        latency_s=latency, finish_reason=choice.finish_reason, n_tools=len(tools or []),
    )
    return response
