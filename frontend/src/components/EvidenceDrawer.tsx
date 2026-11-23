import { useEffect, useState } from "react";
import { getEvidence } from "../api";
import type { Evidence } from "../types";

const MAX_ROWS = 30;
const MAX_CELL = 400;

function show(v: unknown): string {
  const text = typeof v === "string" ? v : JSON.stringify(v);
  return text.length > MAX_CELL ? text.slice(0, MAX_CELL) + "..." : text;
}

function Row({ row }: { row: Record<string, unknown> }) {
  return (
    <dl className="evidence-row">
      {Object.entries(row)
        .filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && v.length === 0) && !(typeof v === "object" && v !== null && !Array.isArray(v) && Object.keys(v).length === 0))
        .map(([k, v]) => (
          <div key={k}>
            <dt>{k.replace(/_/g, " ")}</dt>
            <dd>{show(v)}</dd>
          </div>
        ))}
    </dl>
  );
}

function Body({ ev }: { ev: Evidence }) {
  if (ev.kind === "calc") {
    return (
      <>
        <h3>Inputs</h3>
        <Row row={ev.args} />
        <h3>Result</h3>
        <pre>{JSON.stringify(ev.result, null, 2)}</pre>
        {(ev.assumptions ?? []).length > 0 && (
          <>
            <h3>Assumptions</h3>
            <ul>
              {ev.assumptions!.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </>
        )}
        {(ev.warnings ?? []).length > 0 && (
          <>
            <h3>Warnings</h3>
            <ul>
              {ev.warnings!.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </>
        )}
      </>
    );
  }
  const payload = ev.payload as { rows?: Record<string, unknown>[]; warnings?: string[]; location?: string; as_of?: string } | string;
  if (typeof payload === "string" || !payload || !Array.isArray(payload.rows)) return <pre>{typeof payload === "string" ? payload : JSON.stringify(payload, null, 2)}</pre>;
  return (
    <>
      <p className="muted">
        {payload.location} - as of {payload.as_of} - {payload.rows.length} row(s)
      </p>
      {(payload.warnings ?? []).length > 0 && (
        <ul className="warnings">
          {payload.warnings!.map((w, i) => (
            <li key={i}>{w}</li>
          ))}
        </ul>
      )}
      {payload.rows.slice(0, MAX_ROWS).map((r, i) => (
        <Row key={i} row={r} />
      ))}
      {payload.rows.length > MAX_ROWS && <p className="muted">{payload.rows.length - MAX_ROWS} more row(s) not shown.</p>}
      <details>
        <summary>Raw result</summary>
        <pre>{JSON.stringify(ev.payload, null, 2)}</pre>
      </details>
    </>
  );
}

export default function EvidenceDrawer({ sessionId, refId, onClose }: { sessionId: string; refId: string; onClose: () => void }) {
  const [ev, setEv] = useState<Evidence | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setEv(null);
    setError(null);
    getEvidence(sessionId, refId)
      .then(setEv)
      .catch((e: Error) => setError(e.message));
  }, [sessionId, refId]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="drawer" role="dialog" aria-label={`Evidence ${refId}`}>
      <header className="drawer-head">
        <div>
          <span className="chip static">{refId}</span>
          {ev && (
            <span className="muted">
              {ev.kind === "calc" ? "calculation" : ev.server} - {ev.tool}
            </span>
          )}
        </div>
        <button className="link" onClick={onClose}>
          Close
        </button>
      </header>
      <div className="drawer-body">
        {error && <p className="error-text">{error}</p>}
        {!ev && !error && <p className="muted">Loading.</p>}
        {ev && ev.kind === "data" && (
          <>
            <h3>What was asked</h3>
            <Row row={ev.args} />
          </>
        )}
        {ev && <Body ev={ev} />}
      </div>
    </div>
  );
}
