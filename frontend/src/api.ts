import type { AppConfig, Demo, DoneEvent, Draft, Evidence, SessionView, TraceEvent } from "./types";

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* the body was not JSON */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return (await response.json()) as T;
}

export const getConfig = () => call<AppConfig>("/api/config");
export const getDemos = () => call<Demo[]>("/api/demos");
export const getDrafts = () => call<Draft[]>("/api/drafts");
export const createSession = () => call<SessionView>("/api/sessions", { method: "POST" });
export const getSession = (id: string) => call<SessionView>(`/api/sessions/${id}`);
export const getEvidence = (id: string, ref: string) => call<Evidence>(`/api/sessions/${id}/evidence/${ref}`);
export const getTrace = (traceId: string) => call<{ events: TraceEvent[] }>(`/api/traces/${traceId}`);

export async function startTurn(sessionId: string, text: string): Promise<string> {
  const body = await call<{ turn_id: string }>(`/api/sessions/${sessionId}/turns`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  return body.turn_id;
}

/** Follow a turn's progress. Calls onEvent for each trace event and onDone once with the outcome; returns a function that stops listening. */
export function followTurn(turnId: string, onEvent: (e: TraceEvent) => void, onDone: (d: DoneEvent) => void, onLost: () => void): () => void {
  const source = new EventSource(`/api/turns/${turnId}/events`);
  let finished = false;
  source.onmessage = (m) => onEvent(JSON.parse(m.data) as TraceEvent);
  source.addEventListener("done", (m) => {
    finished = true;
    source.close();
    onDone(JSON.parse((m as MessageEvent).data) as DoneEvent);
  });
  source.onerror = () => {
    if (!finished) {
      source.close();
      onLost();
    }
  };
  return () => source.close();
}
