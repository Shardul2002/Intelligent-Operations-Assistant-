# Traces

Every run writes one trace: `results/traces/<trace_id>.jsonl`, one event per line, written as it happens
(a crash still leaves a readable file). Next to it, `<trace_id>.timeline.txt` is the same run as a readable
timeline - open it in any editor.

`trace_id` looks like `2026-10-24_1859_qf2_ms_plate_type_b_sql_excel_01_b2`: date, time, scenario, system.

## Read a trace

```
python -m mrc.tracing show    <trace.jsonl>                  # timeline: one line per stage and call
python -m mrc.tracing show    <trace.jsonl> --full           # ...plus messages, tool results, stage outputs
python -m mrc.tracing show    <trace.jsonl> --stage agent    # what a stage received and produced (e.g. the agent's plan)
python -m mrc.tracing metrics <trace.jsonl>                  # counts per stage and in total (JSON)
```

## Questions and where the answer is

| Question | Where |
|---|---|
| What plan did the agent make? | `show --stage agent` (the plan it recorded, and every revision, are in the stage output and its `replan` events); `show --stage answer` for the separate answer step |
| Why did it replan / retry / repair? | `[replan]`, `[retry]`, `[repair]` lines in the timeline; each has a plain-text reason |
| How many retries happened? | `TOTAL` line (llm retries, replans, repairs), or per stage in `metrics` |
| Where did the time go? | stage durations in the timeline; `llm_retry` waits show rate-limit delays |
| What did a tool return? | `show --full`, or `grep` the `tool_call` line and read `detail.result` |
| Did the run finish? | header says `[ok]`, `[error]` or `[incomplete]` (no `trace_end`: crashed or still running) |

Handy greps on the raw file:
```
grep '"event": "llm_retry"' trace.jsonl        # every rate-limit wait
grep '"ok": false' trace.jsonl                 # every failed tool call
grep '"event": "error"' trace.jsonl            # everything that went wrong
```

## One line of the file

```json
{"seq": 7, "ts": "2026-10-24T18:59:41+05:30", "t_s": 12.1, "stage": "agent", "attempt": 1,
 "event": "stage_end", "span": "agent.1", "parent": null,
 "summary": "Planned 5 steps: erp_sql x3, excel_files x1, supply_calc x1",
 "decision": "continue", "reason": null, "duration_s": 6.42, "detail": {"plan": {}}, "trace_id": "..."}
```

The first nine fields are on every event, in this order: `seq` (order), `ts` (clock time), `t_s` (seconds
since the run began), `stage`, `attempt`, `event`, `span`, `parent`, `summary` (one plain sentence).
Event-specific fields follow. `detail` is the bulky part (full prompts, tool results, stage outputs) and is
always last; `trace_id` is the very last field.

Spans are named by what they are: a stage is `agent.1` (name, attempt); its calls are `agent.1.llm_2`
and `agent.1.tool_3`; `parent` names the stage. An LLM retry belongs to the call it precedes.

LLM messages are logged incrementally: the first `llm_call` in a stage holds the whole conversation, later
ones only what was added since (`messages_before` says where the new part starts, `messages_total` how many
exist). Concatenate to rebuild any call's full input.

## Events (defined once, in `events.py`)

| Event | Meaning |
|---|---|
| `trace_start` | The question, system, scenario, as_of, model, prompt versions, git commit, config |
| `stage_start` | A pipeline stage begins an attempt; its input is in `detail` |
| `stage_end` | The stage finishes: summary, `decision`, `reason`, duration; its full output is in `detail` |
| `llm_call` | One successful LLM request: tokens, latency, finish reason; messages and response in `detail` |
| `llm_retry` | An LLM request failed and will be retried: reason (e.g. 429), wait, which retry |
| `tool_call` | One MCP tool call: server, tool, args, latency, size, `ok` (false for an error result; an `empty` result - no rows - is still ok); the full result in `detail` |
| `replan` | The agent revised its plan, and why |
| `repair` | A stage output was rejected (e.g. by the Verifier) and is being redone, and why |
| `error` | Something failed: type, message, whether the run recovered |
| `trace_end` | The run ends: status (`ok` or `error`), duration |

`decision` on a stage is plain words (`continue`, `replan`, `clarify`, `abstain`, `failed`) and `reason`
says why, e.g. `clarify` / `two projects named Delta`.

## Rules

- Metrics are computed from the events when you look (`metrics.py`); they are never stored in the trace.
- LLM calls go through `mrc.tracing.llm.chat`, which owns retries so none are invisible.
- Scores for a run (hand or automated) go in a sidecar `<trace_id>.scores.json`, so the trace stays raw.
- `results/baselines/*.json` are the older, pre-tracing run records (schema 1). They stay as they are.
