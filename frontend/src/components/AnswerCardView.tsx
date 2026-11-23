import type { Action, Card, TurnResult } from "../types";

function Refs({ refs, onRef }: { refs: string[]; onRef: (ref: string) => void }) {
  if (!refs.length) return null;
  return (
    <span className="refs">
      {refs.map((r) => (
        <button key={r} className="chip" title="Show the raw result behind this" onClick={() => onRef(r)}>
          {r}
        </button>
      ))}
    </span>
  );
}

const verdictClass = (v: string) => "verdict v-" + v.toLowerCase().replace(/[^a-z]+/g, "-");

function ActionItem({ n, a, onRef }: { n: number; a: Action; onRef: (ref: string) => void }) {
  const facts = [
    a.act_by ? ["Act by", a.act_by] : null,
    a.approval ? ["Approval", a.approval] : null,
    a.owner_role ? ["Owner", a.owner_role] : null,
    a.effect ? ["Effect", a.effect] : null,
  ].filter(Boolean) as string[][];
  return (
    <li className="action">
      <div className="action-head">
        <span className="rank">{n}</span>
        <strong>
          {a.kind} {a.target}
          {a.via ? <> via {a.via}</> : null}
        </strong>
        <Refs refs={a.refs} onRef={onRef} />
      </div>
      <p>{a.summary}</p>
      {a.conditions.length > 0 && <p className="condition">Condition: {a.conditions.join("; ")}</p>}
      {facts.length > 0 && (
        <dl className="facts">
          {facts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}

function Section({ title, count, open, children }: { title: string; count?: number; open?: boolean; children: React.ReactNode }) {
  return (
    <details className="section" open={open}>
      <summary>
        {title}
        {count !== undefined && <span className="count">{count}</span>}
      </summary>
      <div className="section-body">{children}</div>
    </details>
  );
}

export default function AnswerCardView({ card, onRef, onTrace }: { card: Card; onRef: (ref: string) => void; onTrace: () => void; result?: TurnResult }) {
  return (
    <article className="card">
      <header className="card-head">
        <span className={verdictClass(card.verdict)}>{card.verdict}</span>
        <span className={"confidence c-" + card.confidence.toLowerCase()}>Confidence {card.confidence.toLowerCase()}</span>
        {card.what_if && <span className="tag">What-if</span>}
      </header>
      <h2 className="headline">{card.headline}</h2>

      {card.key_numbers.length > 0 && (
        <table className="numbers">
          <tbody>
            {card.key_numbers.map((k, i) => (
              <tr key={i} className={k.headline ? "is-answer" : ""}>
                <th scope="row">{k.label}</th>
                <td>{k.text}</td>
                <td>
                  <Refs refs={k.refs} onRef={onRef} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {card.what_if && (
        <div className="whatif">
          <div className="whatif-assumption">
            <span className="label">Assumption</span> {card.what_if.hypothesis}
          </div>
          {card.what_if.base_headline && (
            <div className="compare">
              <div>
                <span className="label">Before</span>
                <p>
                  {card.what_if.base_verdict}: {card.what_if.base_headline}
                </p>
              </div>
              <div>
                <span className="label">If so</span>
                <p>{card.what_if.delta}</p>
              </div>
            </div>
          )}
          <Refs refs={card.what_if.refs} onRef={onRef} />
        </div>
      )}

      {card.why.length > 0 && (
        <Section title="Why" count={card.why.length} open>
          <ul>
            {card.why.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </Section>
      )}
      {card.actions.length > 0 && (
        <Section title="Actions, best first" count={card.actions.length} open>
          <ol className="actions">
            {card.actions.map((a, i) => (
              <ActionItem key={i} n={i + 1} a={a} onRef={onRef} />
            ))}
          </ol>
        </Section>
      )}
      {card.do_nothing && (
        <Section title="If nothing is done">
          <p>{card.do_nothing.summary}</p>
          <Refs refs={card.do_nothing.refs} onRef={onRef} />
        </Section>
      )}
      {card.escalation && (
        <Section title="Escalation" open>
          <p>{card.escalation}</p>
        </Section>
      )}
      {card.conflicts_and_caveats.length > 0 && (
        <Section title="Conflicts and caveats" count={card.conflicts_and_caveats.length}>
          <ul>
            {card.conflicts_and_caveats.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </Section>
      )}
      {card.not_verified.length > 0 && (
        <Section title="Not verified" count={card.not_verified.length}>
          <ul>
            {card.not_verified.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </Section>
      )}

      <footer className="card-foot">
        <button className="link" onClick={onTrace}>
          How this was worked out
        </button>
      </footer>
    </article>
  );
}
