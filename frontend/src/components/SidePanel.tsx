import { useEffect, useState } from "react";
import { getTrace } from "../api";
import type { TraceEvent, TurnResult } from "../types";

type Tab = "plan" | "trace" | "signals";

function Metric({ label, value }: { label: string; value: string | number | undefined }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value ?? "-"}</strong>
    </div>
  );
}

function TraceList({ traceId }: { traceId: string | null }) {
  const [events, setEvents] = useState<TraceEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setEvents(null);
    setError(null);
    if (!traceId) return;
    getTrace(traceId)
      .then((t) => setEvents(t.events))
      .catch((e: Error) => setError(e.message));
  }, [traceId]);
  if (!traceId) return <p className="muted">No trace for this turn.</p>;
  if (error) return <p className="error-text">{error}</p>;
  if (!events) return <p className="muted">Loading the trace.</p>;
  const shown = events.filter((e) => ["stage_end", "tool_call", "replan", "repair", "error"].includes(e.event));
  return (
    <ol className="timeline">
      {shown.map((e) => (
        <li key={e.seq} className={"ev ev-" + e.event}>
          <span className="t">{e.t_s.toFixed(1)}s</span>
          <span className="what">{e.summary}</span>
        </li>
      ))}
    </ol>
  );
}

export default function SidePanel({ result, open, onToggle }: { result: TurnResult | null; open: boolean; onToggle: () => void }) {
  const [tab, setTab] = useState<Tab>("plan");
  if (!open) {
    return (
      <aside className="side collapsed">
        <button className="link" onClick={onToggle} title="Show the plan and trace">
          Plan and trace
        </button>
      </aside>
    );
  }
  const m = result?.metrics ?? {};
  const signals = Object.entries(result?.signals ?? {});
  return (
    <aside className="side">
      <header className="side-head">
        <div className="tabs" role="tablist">
          {(["plan", "trace", "signals"] as Tab[]).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "tab active" : "tab"} onClick={() => setTab(t)}>
              {t === "plan" ? "Plan" : t === "trace" ? "Trace" : `Signals${signals.length ? ` (${signals.length})` : ""}`}
            </button>
          ))}
        </div>
        <button className="link" onClick={onToggle} aria-label="Hide the panel">
          Hide
        </button>
      </header>
      {!result ? (
        <p className="muted pad">Ask a question and the plan, the calls it made and the data-quality signals it found will appear here.</p>
      ) : (
        <div className="side-body">
          <div className="metrics">
            <Metric label="Tool calls" value={m.tool_calls} />
            <Metric label="Model calls" value={m.llm_calls} />
            <Metric label="Repairs" value={m.repairs} />
            <Metric label="Tokens in" value={m.prompt_tokens?.toLocaleString()} />
          </div>
          {tab === "plan" && (
            <div>
              <h3>Sources it used</h3>
              {result.sources.length ? <p>{result.sources.join(", ")}</p> : <p className="muted">None recorded.</p>}
              <h3>Steps</h3>
              {result.plan.length ? (
                <ol>
                  {result.plan.map((p, i) => (
                    <li key={i}>{p}</li>
                  ))}
                </ol>
              ) : (
                <p className="muted">No plan recorded for this turn.</p>
              )}
              {result.gap_rounds > 0 && <p className="muted">It went back for missing evidence {result.gap_rounds} time(s).</p>}
              {result.violations.length > 0 && (
                <>
                  <h3>Unresolved checks</h3>
                  <ul>
                    {result.violations.map((v, i) => (
                      <li key={i}>{v}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
          {tab === "trace" && <TraceList traceId={result.trace_id} />}
          {tab === "signals" &&
            (signals.length ? (
              <ul className="signals">
                {signals.map(([id, s]) => (
                  <li key={id}>
                    <span className="sig-kind">{s.kind.replace(/_/g, " ")}</span>
                    <p>{s.summary}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">No data-quality signals were detected.</p>
            ))}
        </div>
      )}
    </aside>
  );
}
