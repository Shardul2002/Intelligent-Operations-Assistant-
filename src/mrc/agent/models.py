"""Typed objects passed between stages (requirements.md 9.2 to 9.4). Every stage's output is one of these."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Verdict = Literal["YES", "NO", "AT RISK", "CANNOT DETERMINE", "N/A"]  # N/A: a quantity question, scored on numbers
Confidence = Literal["HIGH", "MEDIUM", "LOW"]


class EvidenceItem(BaseModel):
    """One fact with where it came from. Built by code from a tool result, never typed by the LLM."""

    id: str
    source_system: str
    source_ref: dict[str, Any]
    attribute: str
    entity: dict[str, Any]
    value: Any
    unit: str | None = None
    as_of: str | None = None
    method: str
    confidence: float = 1.0
    quote: str | None = None
    warnings: list[str] = Field(default_factory=list)
    detail: dict[str, Any] = Field(default_factory=dict)
    tool_call_span: str | None = None  # the trace event it came from


class Signal(BaseModel):
    """A data-quality fact found in the evidence by code. Detection only: which value to use, and how, is the
    agent's decision under the rulebook; the guardrails only check that the answer discloses it."""

    kind: Literal["source_disagreement", "possible_duplicate", "stale_record", "old_count", "unit_missing"]
    summary: str  # one plain sentence, what a reader of the card should be told
    entity: dict[str, Any] = Field(default_factory=dict)
    values: list[dict[str, Any]] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class CalcResult(BaseModel):
    """One supply_calc call exactly as made, so any number can be reproduced."""

    id: str
    tool: str
    args: dict[str, Any]
    result: Any
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class KeyNumber(BaseModel):
    label: str
    value: float | str | None
    unit: str | None = None
    text: str  # how it is shown, e.g. "1,246.5 kg"
    refs: list[str] = Field(default_factory=list)  # calc ids and evidence ids behind it


class AnswerCard(BaseModel):
    verdict: Verdict
    confidence: Confidence
    headline: str
    key_numbers: list[KeyNumber]
    why: list[str]
    conflicts_and_caveats: list[str]
    not_verified: list[str] = Field(default_factory=list)
    trace_id: str | None = None


class Computation(BaseModel):
    """What the Calculator hands the Composer: verdict and numbers are decided here, in code."""

    verdict: Verdict
    key_numbers: list[KeyNumber]
    calc_results: list[CalcResult]
    notes: list[str] = Field(default_factory=list)  # caveats the calculation itself raised
    facts: dict[str, Any] = Field(default_factory=dict)  # plain numbers the Composer may also cite (counts, dates)
    complete: bool = True  # False if a needed input or calc was missing
    must_state: str | None = None  # the figure that IS the answer (e.g. "480,000 INR"); the headline must contain it
