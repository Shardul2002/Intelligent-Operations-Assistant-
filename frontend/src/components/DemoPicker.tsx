import type { Demo } from "../types";

export default function DemoPicker({ demos, onPick, disabled }: { demos: Demo[]; onPick: (d: Demo) => void; disabled: boolean }) {
  return (
    <section className="demos">
      <h1>Will we have the material?</h1>
      <p className="lead">
        Ask about a project, a material, an order or a supplier. Answers show the verdict, the figures behind it, the conflicts between sources, and
        what to do. Or start from one of these real cases in the data:
      </p>
      <div className="demo-grid">
        {demos.map((d) => (
          <button key={d.id} className="demo" disabled={disabled} onClick={() => onPick(d)}>
            <strong>{d.title}</strong>
            <span>{d.subtitle}</span>
          </button>
        ))}
      </div>
    </section>
  );
}
