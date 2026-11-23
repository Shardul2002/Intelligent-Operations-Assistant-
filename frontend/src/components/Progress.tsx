import { useEffect, useState } from "react";
import type { TraceEvent } from "../types";

// The trace events worth showing a person while a turn runs, in plain words.
function describe(e: TraceEvent): string | null {
  switch (e.event) {
    case "stage_start":
      return e.stage === "answer" ? "Writing the answer" : e.stage === "agent" ? "Planning and gathering evidence" : null;
    case "tool_call":
      return `Reading ${e.server}: ${e.tool}`;
    case "replan":
      return "Revising the plan";
    case "repair":
      return "Correcting a step that failed a check";
    case "error":
      return "A step failed and is being retried";
    default:
      return null;
  }
}

export default function Progress({ events }: { events: TraceEvent[] }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const lines = events.map(describe).filter((x): x is string => x !== null);
  const recent = lines.slice(-6);
  return (
    <div className="progress" role="status" aria-live="polite">
      <div className="progress-head">
        <span className="spinner" aria-hidden />
        <strong>{recent.length ? recent[recent.length - 1] : "Starting"}</strong>
        <span className="elapsed">{seconds}s</span>
      </div>
      {recent.length > 1 && (
        <ul>
          {recent.slice(0, -1).map((l, i) => (
            <li key={i}>{l}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
