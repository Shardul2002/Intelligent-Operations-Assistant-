// Mirrors the API's JSON (src/mrc/agent/models.py, src/mrc/api/app.py). Keep in step with them.

export type Verdict = "YES" | "NO" | "AT RISK" | "CANNOT DETERMINE" | "N/A";
export type Confidence = "HIGH" | "MEDIUM" | "LOW";

export interface KeyNumber {
  label: string;
  value: number | string | null;
  unit?: string | null;
  text: string;
  headline: boolean;
  refs: string[];
}

export interface Action {
  kind: "expedite" | "substitute" | "reorder";
  target: string;
  via: string | null;
  summary: string;
  effect: string | null;
  owner_role: string | null;
  act_by: string | null;
  approval: string | null;
  conditions: string[];
  refs: string[];
}

export interface WhatIf {
  hypothesis: string;
  changed_inputs: string[];
  delta: string;
  refs: string[];
  base_verdict: string | null;
  base_headline: string | null;
}

export interface Card {
  verdict: Verdict;
  confidence: Confidence;
  headline: string;
  key_numbers: KeyNumber[];
  why: string[];
  conflicts_and_caveats: string[];
  not_verified: string[];
  actions: Action[];
  do_nothing: { summary: string; refs: string[] } | null;
  escalation: string | null;
  what_if: WhatIf | null;
  trace_id: string | null;
}

export interface Metrics {
  llm_calls?: number;
  tool_calls?: number;
  repairs?: number;
  replans?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
}

export interface TurnResult {
  outcome: string;
  card: Card | null;
  question_for_user: string | null;
  plan: string[];
  sources: string[];
  gap_rounds: number;
  violations: string[];
  signals: Record<string, { kind: string; summary: string }>;
  trace_id: string | null;
  metrics: Metrics;
}

export interface TurnRecord {
  user: string;
  outcome: string;
  card: Card | null;
  question_for_user: string | null;
  trace_id: string | null;
}

export interface SessionView {
  session_id: string;
  as_of: string;
  pending: string | null;
  turns: TurnRecord[];
}

export interface TraceEvent {
  seq: number;
  t_s: number;
  event: string;
  stage?: string | null;
  attempt?: number | null;
  summary: string;
  server?: string;
  tool?: string;
  decision?: string | null;
  reason?: string | null;
  duration_s?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  status?: string;
}

export interface DoneEvent {
  status: "done" | "error";
  result: TurnResult | null;
  error: string | null;
}

export interface Demo {
  id: string;
  title: string;
  subtitle: string;
  ask: string;
  followups: string[];
}

export interface AppConfig {
  as_of: string;
  model: string;
  planner_model: string;
  provider: string;
  prompt_versions: Record<string, string>;
}

export interface Evidence {
  ref: string;
  kind: "data" | "calc";
  server?: string;
  tool: string;
  args: Record<string, unknown>;
  payload?: unknown;
  result?: unknown;
  assumptions?: string[];
  warnings?: string[];
}

export interface Draft {
  draft_id: string;
  kind: string | null;
  to: string | null;
  subject: string | null;
  as_of: string | null;
  label: string;
  body: string;
}

// What the conversation shows: what the user said, an answer or a question, or an error.
export type ChatItem =
  | { kind: "user"; text: string }
  | { kind: "answer"; result: TurnResult }
  | { kind: "error"; message: string };
