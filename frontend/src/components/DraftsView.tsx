import { useEffect, useState } from "react";
import { getDrafts } from "../api";
import type { Draft } from "../types";

export default function DraftsView({ onClose }: { onClose: () => void }) {
  const [drafts, setDrafts] = useState<Draft[] | null>(null);
  useEffect(() => {
    getDrafts()
      .then(setDrafts)
      .catch(() => setDrafts([]));
  }, []);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" role="dialog" aria-label="Drafts" onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <strong>Drafts</strong>
          <button className="link" onClick={onClose}>
            Close
          </button>
        </header>
        <div className="drawer-body">
          <p className="muted">Drafts are saved for you to review. Nothing here has been sent, and the system cannot send anything.</p>
          {drafts === null && <p className="muted">Loading.</p>}
          {drafts?.length === 0 && <p className="muted">No drafts yet. Ask for one after an answer, for example "Draft an email to the supplier about PO 4005".</p>}
          {drafts?.map((d) => (
            <article key={d.draft_id} className="draft">
              <div className="draft-label">{d.label}</div>
              <dl className="facts">
                <div>
                  <dt>Id</dt>
                  <dd>{d.draft_id}</dd>
                </div>
                <div>
                  <dt>Kind</dt>
                  <dd>{d.kind}</dd>
                </div>
                <div>
                  <dt>To</dt>
                  <dd>{d.to}</dd>
                </div>
                <div>
                  <dt>Subject</dt>
                  <dd>{d.subject}</dd>
                </div>
              </dl>
              <pre>{d.body}</pre>
            </article>
          ))}
        </div>
      </div>
    </div>
  );
}
