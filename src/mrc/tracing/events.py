"""The trace vocabulary: every event name, defined once. README.md in this package explains each field.

A trace is a JSONL file, one event per line. Keep this list short - a reader should be able to hold
all of it in their head. Add an event only if no existing one can say it.
"""

SCHEMA_VERSION = 1

# event name -> what it records
EVENTS: dict[str, str] = {
    "trace_start": "The question, system, scenario, as_of, model, prompt versions, git commit, config.",
    "stage_start": "A pipeline stage (planner, worker_sql, ...) begins an attempt; its input is in 'detail'.",
    "stage_end": "The stage finishes: summary, decision, reason, duration; its full output is in 'detail'.",
    "llm_call": "One successful LLM request: tokens, latency, finish reason; messages and response in 'detail'.",
    "llm_retry": "An LLM request failed and will be retried: why (e.g. 429), how long it waits, which retry.",
    "tool_call": "One MCP tool call: server, tool, args, latency, size, ok; the full result is in 'detail'.",
    "replan": "The orchestrator went back to the Planner: why.",
    "repair": "A stage output was rejected (e.g. by the Verifier) and is being redone: why.",
    "error": "Something failed: error type, message, whether the run recovered.",
    "trace_end": "The run ends: status (ok or error), duration.",
}

# Fields every event line carries, in this order, before any event-specific fields.
COMMON_FIELDS = ("seq", "ts", "t_s", "stage", "attempt", "event", "span", "parent", "summary")
