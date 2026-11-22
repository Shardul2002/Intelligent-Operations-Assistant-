"""Typed objects passed between stages (requirements.md 9.2 to 9.4). Every stage's output is one of these."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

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

    kind: Literal["source_disagreement", "possible_duplicate", "stale_record", "old_count", "unit_missing",
                 "reservation_not_used", "supplier_date_differs"]
    key: str = ""  # what the signal is about, stable as more evidence arrives, so the same signal keeps its id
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
    headline: bool = False  # the figure that most directly answers the question; the card's headline must state it
    refs: list[str] = Field(default_factory=list)  # calc ids and evidence ids behind it

    @field_validator("refs")
    @classmethod
    def _bare_refs(cls, refs: list[str]) -> list[str]:
        """The agent sees results tagged '[call_3]'; accept the tag as shown as well as the bare id."""
        return [r.strip().strip("[]()").strip() for r in refs]


class Action(BaseModel):
    """One recommended way to close a shortage (FR-A). It is only ever shown when an evaluate_option result it cites says feasible."""

    kind: Literal["expedite", "substitute", "reorder"]
    target: str  # the short material, or the PO line for an expedite
    via: str | None = None  # the substitute material, or the supplier to reorder from
    summary: str  # one sentence: what to do; its figures and dates come from the cited results
    effect: str | None = None  # gap closed, new date and cost as the result shows them
    owner_role: str | None = None  # the role the documents name, if one does
    act_by: str | None = None  # latest date to act (ISO), from the results
    approval: str | None = None  # the role whose written approval is needed
    conditions: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)  # must include the evaluate_option result (calc_N) that says feasible

    @field_validator("refs")
    @classmethod
    def _bare_refs(cls, refs: list[str]) -> list[str]:
        return [r.strip().strip("[]()").strip() for r in refs]


class DoNothing(BaseModel):
    summary: str  # what happens if nothing is done, with its exposure
    refs: list[str] = Field(default_factory=list)

    @field_validator("refs")
    @classmethod
    def _bare_refs(cls, refs: list[str]) -> list[str]:
        return [r.strip().strip("[]()").strip() for r in refs]


class WhatIf(BaseModel):
    """A hypothetical turn (FR-S2): inputs changed in calculations only, never in the data, and the difference from the earlier answer."""

    hypothesis: str  # what is assumed, worded as an assumption and never as a fact
    changed_inputs: list[str] = Field(default_factory=list)
    delta: str  # the difference from the earlier answer; its figures come from the cited results or the user's own message
    refs: list[str] = Field(default_factory=list)
    base_verdict: str | None = None  # the earlier answer, filled in by code, not by the model
    base_headline: str | None = None

    @field_validator("refs")
    @classmethod
    def _bare_refs(cls, refs: list[str]) -> list[str]:
        return [r.strip().strip("[]()").strip() for r in refs]


class AnswerCard(BaseModel):
    verdict: Verdict
    confidence: Confidence
    headline: str
    key_numbers: list[KeyNumber]
    why: list[str]
    conflicts_and_caveats: list[str]
    not_verified: list[str] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)  # ranked; none is shown unless it is feasible
    do_nothing: DoNothing | None = None
    escalation: str | None = None  # when no action is feasible: who should decide
    what_if: WhatIf | None = None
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


class Disclosure(BaseModel):
    """The agent's statement about one detected signal: which value it used and under which rule."""

    signal_id: str
    handling: str


class Submission(BaseModel):
    """What the answer step hands in. The wording of the card is written afterwards from this."""

    verdict: Verdict
    confidence: Confidence
    key_numbers: list[KeyNumber] = Field(default_factory=list)
    disclosed: list[Disclosure] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    not_verified: list[str] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    do_nothing: DoNothing | None = None
    escalation: str | None = None
    what_if: WhatIf | None = None


class Gap(BaseModel):
    """A fact the question needs that no gathered result contains."""

    what: str
    why: str = ""
    source: str | None = None  # a source that might hold it, if the answer step can tell


class Insufficient(BaseModel):
    """The answer step's other reply: the evidence is not enough, and what is missing (D27)."""

    status: Literal["insufficient"]
    missing: list[Gap] = Field(min_length=1)


class AgentResult(BaseModel):
    """How a run ended. `card` is set unless the agent asked the user a question."""

    outcome: Literal["answered", "clarify", "abstained", "budget_exceeded", "failed"]
    card: AnswerCard | None = None
    question_for_user: str | None = None
    plan: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    calcs: list[CalcResult] = Field(default_factory=list)
    signals: dict[str, Signal] = Field(default_factory=dict)
    violations: list[str] = Field(default_factory=list)  # guardrail problems the agent did not fix
    tool_calls: int = 0
    sources: list[str] = Field(default_factory=list)  # the sources the plan named, as last updated
    gap_rounds: int = 0  # times the answer step sent the agent back for missing evidence
    out_of_plan: int = 0  # tool calls refused because their source was not in the plan
