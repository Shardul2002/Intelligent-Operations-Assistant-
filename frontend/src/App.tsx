import { useCallback, useEffect, useRef, useState } from "react";
import { createSession, followTurn, getConfig, getDemos, startTurn } from "./api";
import AnswerCardView from "./components/AnswerCardView";
import DemoPicker from "./components/DemoPicker";
import DraftsView from "./components/DraftsView";
import EvidenceDrawer from "./components/EvidenceDrawer";
import Progress from "./components/Progress";
import SidePanel from "./components/SidePanel";
import type { AppConfig, ChatItem, Demo, TraceEvent, TurnResult } from "./types";

const GENERIC_FOLLOWUPS = ["Why is that the verdict?", "What should we do about it?"];

// The clarifying question may end with "Options: a, b, c"; turn those into buttons.
function splitOptions(question: string): { text: string; options: string[] } {
  const m = question.match(/^([\s\S]*?)\s*Options?:\s*([\s\S]+)$/i);
  if (!m) return { text: question, options: [] };
  const options = m[2]
    .replace(/\.$/, "")
    .split(/,|;|\bor\b/)
    .map((o) => o.trim().replace(/^["']|["']$/g, ""))
    .filter(Boolean);
  return { text: m[1], options };
}

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [demos, setDemos] = useState<Demo[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [items, setItems] = useState<ChatItem[]>([]);
  const [events, setEvents] = useState<TraceEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [input, setInput] = useState("");
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [selected, setSelected] = useState<TurnResult | null>(null);
  const [panelOpen, setPanelOpen] = useState(true);
  const [evidenceRef, setEvidenceRef] = useState<string | null>(null);
  const [showDrafts, setShowDrafts] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const stop = useRef<(() => void) | null>(null);
  const bottom = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    getConfig().then(setConfig).catch((e: Error) => setLoadError(e.message));
    getDemos().then(setDemos).catch(() => setDemos([]));
    return () => stop.current?.();
  }, []);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [items, events, running]);

  const send = useCallback(
    async (text: string, followups: string[] = []) => {
      const question = text.trim();
      if (!question || running) return;
      setInput("");
      setSuggestions([]);
      setEvents([]);
      setRunning(true);
      setItems((prev) => [...prev, { kind: "user", text: question }]);
      const fail = (message: string) => {
        setItems((prev) => [...prev, { kind: "error", message }]);
        setRunning(false);
      };
      try {
        let id = sessionId;
        if (!id) {
          id = (await createSession()).session_id;
          setSessionId(id);
        }
        const turnId = await startTurn(id, question);
        stop.current = followTurn(
          turnId,
          (e) => setEvents((prev) => [...prev, e]),
          (done) => {
            if (done.status === "done" && done.result) {
              const result = done.result;
              setItems((prev) => [...prev, { kind: "answer", result }]);
              setSelected(result);
              setSuggestions(result.card ? [...followups, ...GENERIC_FOLLOWUPS].slice(0, 4) : []);
              setRunning(false);
            } else {
              fail(done.error ?? "The turn failed.");
            }
          },
          () => fail("Lost the connection to the server. Check that it is still running, then ask again."),
        );
      } catch (e) {
        fail((e as Error).message);
      }
    },
    [running, sessionId],
  );

  const pickDemo = (d: Demo) => send(d.ask, d.followups);
  const newConversation = () => {
    stop.current?.();
    setSessionId(null);
    setItems([]);
    setEvents([]);
    setSelected(null);
    setSuggestions([]);
    setEvidenceRef(null);
    setRunning(false);
  };

  const lastIndex = items.length - 1;
  const openEvidence = (ref: string) => sessionId && setEvidenceRef(ref);

  return (
    <div className={"app" + (panelOpen ? " with-side" : "")}>
      <header className="topbar">
        <div className="brand">
          <strong>Provenance Operations Assistant</strong>
          {config && (
            <span className="muted">
              Data as of {config.as_of} - {config.model}
            </span>
          )}
        </div>
        <nav>
          <button className="link" onClick={() => setShowDrafts(true)}>
            Drafts
          </button>
          <button className="link" onClick={newConversation} disabled={!items.length}>
            New conversation
          </button>
        </nav>
      </header>

      <main className="main">
        <div className="thread">
          {loadError && <p className="error-text">Cannot reach the server: {loadError}. Start it with python -m mrc.api.</p>}
          {!items.length && !running && <DemoPicker demos={demos} onPick={pickDemo} disabled={running} />}

          {items.map((item, i) => {
            if (item.kind === "user") return <div key={i} className="msg user">{item.text}</div>;
            if (item.kind === "error") return <div key={i} className="msg error-text" role="alert">{item.message}</div>;
            const r = item.result;
            if (r.card)
              return (
                <AnswerCardView
                  key={i}
                  card={r.card}
                  onRef={openEvidence}
                  onTrace={() => {
                    setSelected(r);
                    setPanelOpen(true);
                  }}
                />
              );
            if (r.question_for_user) {
              const { text, options } = splitOptions(r.question_for_user);
              return (
                <div key={i} className="msg assistant">
                  <p>{text}</p>
                  {options.length > 0 && i === lastIndex && (
                    <div className="options">
                      {options.map((o) => (
                        <button key={o} className="option" disabled={running} onClick={() => send(o)}>
                          {o}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            }
            return <div key={i} className="msg assistant">No answer was produced ({r.outcome}).</div>;
          })}

          {running && <Progress events={events} />}
          <div ref={bottom} />
        </div>

        <div className="composer-wrap">
          {suggestions.length > 0 && !running && (
            <div className="suggestions">
              {suggestions.map((s) => (
                <button key={s} className="suggestion" onClick={() => send(s)}>
                  {s}
                </button>
              ))}
            </div>
          )}
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              send(input);
            }}
          >
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about a project, material, order or supplier"
              aria-label="Your question"
              disabled={running}
            />
            <button type="submit" className="primary" disabled={running || !input.trim()}>
              Ask
            </button>
          </form>
        </div>
      </main>

      <SidePanel result={selected} open={panelOpen} onToggle={() => setPanelOpen((o) => !o)} />
      {evidenceRef && sessionId && <EvidenceDrawer sessionId={sessionId} refId={evidenceRef} onClose={() => setEvidenceRef(null)} />}
      {showDrafts && <DraftsView onClose={() => setShowDrafts(false)} />}
    </div>
  );
}
