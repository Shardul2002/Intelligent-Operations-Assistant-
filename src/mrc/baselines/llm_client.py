"""Shared OpenAI-compatible LLM client config for the baselines (TR-2: thin, swappable
interface). Groq and OpenRouter both expose an OpenAI-compatible Chat Completions API,
so swapping providers - or adding another OpenAI-compatible one later - means adding an
entry here, not touching b1/b2's agent logic.

Select the provider with LLM_PROVIDER (default: groq); override the model with
LLM_MODEL, otherwise each provider's default below is used. Record model() in every
trace (TR-2).
"""

from __future__ import annotations

import os
from typing import Any

from openai import OpenAI

PROVIDERS: dict[str, dict[str, Any]] = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key_env": "GROQ_API_KEY",
        "default_model": "openai/gpt-oss-20b",  # lighter reasoning overhead, more free-tier TPM headroom than 120b
        # gpt-oss is a reasoning model that otherwise burns the whole max_tokens budget on
        # hidden reasoning before any visible answer - keep it cheap given Groq's free-tier
        # per-minute token cap.
        "extra_body": {"reasoning_effort": "medium"},
        "max_tokens": 1800,  # must stay under Groq's free-tier 8000 TPM once summed with the conversation
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "default_model": "anthropic/claude-sonnet-5",
        "extra_body": {},
        "max_tokens": 600,  # OpenRouter reserves credit against max_tokens up front (402 if it can't "afford" it)
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GEMINI_API_KEY",
        "default_model": "gemini-2.5-flash",  # gemini-pro-latest -> gemini-3.1-pro has a 0
        # free-tier token quota on this key (billed-plan only); gemini-flash-latest (-> a
        # newer release) was returning 503 overloaded twice in a row, so pinned to the
        # more established 2.5-flash instead
        "extra_body": {},
        "max_tokens": 3500,  # no TPM/reasoning-token constraint like the other two providers
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "api_key_env": None,  # a local server needs no key; the client library just wants a non-empty string
        "default_model": "qwen3.5:4b",
        "extra_body": {},
        "max_tokens": 2500,  # local: no rate limit or bill, but a small model slows down as the output grows
    },
}


def _provider() -> dict[str, str]:
    name = os.environ.get("LLM_PROVIDER", "groq")
    if name not in PROVIDERS:
        raise ValueError(f"Unknown LLM_PROVIDER '{name}'; choose one of {sorted(PROVIDERS)}")
    return PROVIDERS[name]


def model() -> str:
    return os.environ.get("LLM_MODEL", _provider()["default_model"])


def planner_model() -> str:
    """The model for turns where the agent plans (its first turn, and the turn after the answer step sends it back for
    missing evidence). LLM_PLANNER_MODEL, otherwise the same as model()."""
    return os.environ.get("LLM_PLANNER_MODEL") or model()


def extra_body() -> dict[str, str]:
    """Provider-specific request fields beyond the standard OpenAI chat-completions
    shape (e.g. Groq's gpt-oss reasoning_effort). Empty for providers that don't need any."""
    return _provider().get("extra_body", {})


def max_tokens() -> int:
    """Output token budget - provider-specific since the limiting factor differs per
    provider (Groq: TPM rate limit; OpenRouter: credit-affordability check; Gemini: none
    of the above, so it can afford more headroom)."""
    return _provider()["max_tokens"]


def client() -> OpenAI:
    cfg = _provider()
    key_env = cfg["api_key_env"]
    return OpenAI(base_url=cfg["base_url"], api_key=os.environ[key_env] if key_env else "ollama")
