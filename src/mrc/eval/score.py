"""Score a B4 trace against its scenario card (requirements.md 11.3). Deterministic: no LLM judge, no clock.

    python -m mrc.eval.score results/traces/<run>.jsonl [more traces ...]       # card found from the trace's scenario id
    python -m mrc.eval.score <trace> --card scenarios/dev/<card>.yaml --no-write

Everything is read from the trace alone (the agent records its final card in the `agent` stage output), so a run can be
scored later, or again after the scorer improves. Scores go in the sidecar `<trace_id>.scores.json` (tracing README).

Checks, each pass / partial / fail / na, with expected and observed shown:
- behaviour   the run did what the card expects: answered, asked a question (`clarify_expected`), or abstained
              (`abstain_expected`; an answer with verdict CANNOT DETERMINE counts). Those two kinds of card are
              scored on behaviour alone
- verdict     equals `expected.verdict`
- confidence  equals `expected.confidence`; lower is partial (cautious), higher is a fail (overconfident)
- numbers     every non-zero number and ISO date in `expected.numbers` appears on the card within tolerance; usable-now
              plus inbound may be shown as one available total (usable_now + inbound_by_date)
- wrong_values  none of the card's `superseded_wrong_answer` values appears (a stale-source answer)
- calculations  the same expected figures appear in the calculator's own results (for a material-named entry, in that
                material's results), whatever the card chose to show; `expected.calculated` lists the keys that must, [] for a lookup
- actions     if the card lists `feasible_actions` / `infeasible_actions` ({kind, target, via?}): every feasible one is recommended and no
              infeasible one is (a recommended infeasible action is a fail)
- headline    if the card names `expected.answer_figure` (a key in `expected.numbers`), the headline states that figure
- plan        the sources the plan named cover the sources `required_evidence` comes from (traces from before D27 have none)
- evidence    recall of `required_evidence` among what the run actually retrieved
- disclosure  every data-quality signal the code detects was disclosed, and no guardrail problem was left unresolved
- brevity     headline, reasons and key numbers fit the above-the-fold word budget

B1, B2 and B3 answer in free text, not a card. Their trace is scored with the same checks where they apply: the verdict is
read from the first sentence (yes / no / at risk / cannot determine, else N/A), the whole answer is searched for the
expected figures, the answer is behaviour "clarify" if it ends in a question, and confidence and disclosure are not
scored ("na"). That reading is a heuristic and is the weakest link of the comparison; it is stated in every result.

Known limits: "numbers" looks for a value anywhere on the card, not tied to a material, so a small integer can match by
coincidence; zero-valued expectations are not checked (a 0 is on too many cards). Planted-defect recall needs
data/truth/ and is not scored yet.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from mrc.agent.config import load_config
from mrc.agent.models import CalcResult
from mrc.agent.signals import detect, detect_unused_reservations
from mrc.agent.verifier import _numbers_in, states
from mrc.eval.evidence_keys import Retrieved
from mrc.tracing.metrics import compute, load_events

REPO_ROOT = Path(__file__).resolve().parents[3]
FOLD_WORDS = 150  # requirements.md 11.3, brevity: above-the-fold words at most 150
MIN_TOLERANCE = 0.005  # a card tolerance of 0 still allows for a rounded figure
LEVEL = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


# ---- reading the inputs ---------------------------------------------------------------------------------------------

def find_card(scenario_id: str) -> Path:
    for path in sorted((REPO_ROOT / "scenarios").glob(f"*/{scenario_id}.yaml")):
        return path
    raise FileNotFoundError(f"no scenario card named {scenario_id!r} under scenarios/")


# the prefix a required_evidence key starts with -> the source a plan has to name to retrieve it
SOURCE_OF = {"erp": "erp_sql", "excel": "excel_files", "doc_store": "doc_store", "email": "emails", "chat": "chat_notes"}


FREE_TEXT_SYSTEMS = ("b1", "b2", "b3")
_VERDICT_WORDS = (("CANNOT DETERMINE", re.compile(r"\b(?:cannot|can't|can not|unable to|not able to|couldn't|could not)\b[^.]{0,30}"
                                                  r"\b(?:determine|find|answer|confirm)\b|\bno such\b|\bdoes not exist\b", re.I)),
                  ("AT RISK", re.compile(r"\bat risk\b", re.I)), ("YES", re.compile(r"\byes\b", re.I)),
                  ("NO", re.compile(r"\bno\b(?!\s+(?:such|shortage|issue))", re.I)))


def _free_text_answer(events: list[dict[str, Any]]) -> str:
    """The final answer text of a B1 (stage `answer`) or B2 (stage `agent_loop`) trace; empty if it never answered."""
    for e in reversed(events):
        if e["event"] == "stage_end" and e.get("stage") in ("answer", "agent_loop") and isinstance(e.get("detail"), dict):
            text = e["detail"].get("answer")
            if isinstance(text, str):
                return "" if text.startswith("[budget exceeded") else text.strip()
    return ""


def _free_text_verdict(text: str) -> str:
    """The verdict a reader takes from the first sentence of a free-text answer; N/A if it states none."""
    first = re.split(r"(?<=[.!?])\s|\n", text.strip(), maxsplit=1)[0]
    found = [(m.start(), name) for name, rx in _VERDICT_WORDS for m in [rx.search(first)] if m]
    return min(found)[1] if found else "N/A"


def _free_text_detail(text: str) -> dict[str, Any]:
    """A free-text answer in the shape of a card, so the same checks can read it."""
    if not text:
        return {"outcome": "failed", "card": None}
    asked = text.endswith("?")
    card = {"verdict": _free_text_verdict(text), "confidence": None, "headline": text, "why": [], "key_numbers": [],
            "conflicts_and_caveats": [], "not_verified": []}
    return {"outcome": "clarify" if asked else "answered", "card": card}


def read_run(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The facts of a run, taken from its trace: outcome, card, tool calls, as_of."""
    start = next((e for e in events if e["event"] == "trace_start"), {})
    # The last stage that recorded an outcome: `answer` for an answered run, `agent` if it clarified, abstained or failed.
    # An agent stage that only finished gathering (outcome "gathered"), or an answer stage that sent the agent back for
    # missing evidence (outcome "insufficient"), is not an ending.
    end = next((e for e in reversed(events) if e["event"] == "stage_end" and e.get("stage") in ("answer", "agent")
                and isinstance(e.get("detail"), dict) and e["detail"].get("outcome") not in (None, "gathered", "insufficient")), None)
    detail = (end or {}).get("detail") or {}
    calls = [(e["server"], e["tool"], e.get("args") or {}, (e.get("detail") or {}).get("result", ""))
             for e in events if e["event"] == "tool_call"]
    if start.get("system") in FREE_TEXT_SYSTEMS:
        text = _free_text_answer(events)
        detail = _free_text_detail(text)
    return {"scenario": start.get("scenario"), "system": start.get("system"), "as_of": start.get("as_of"),
            "free_text": start.get("system") in FREE_TEXT_SYSTEMS,
            "outcome": detail.get("outcome") or "incomplete", "card": detail.get("card"),
            "violations": detail.get("violations") or [], "submission": detail.get("submission") or {},
            "sources": detail.get("sources"), "gap_rounds": detail.get("gap_rounds") or 0,
            "out_of_plan": detail.get("out_of_plan") or 0, "calls": calls}


# ---- the checks ---------------------------------------------------------------------------------------------------

def _check(cid: str, expected: Any, observed: Any, result: str, note: str = "") -> dict[str, Any]:
    return {"id": cid, "expected": expected, "observed": observed, "result": result, "note": note}


def _card_text(card: dict[str, Any]) -> list[Any]:
    """Everything a reader sees on the card, as values to pull numbers and dates from."""
    return [card.get("headline"), card.get("why"), card.get("conflicts_and_caveats"),
            [(k.get("value"), k.get("text")) for k in card.get("key_numbers") or []]]


def _scalars(block: dict[str, Any]) -> list[tuple[str, float | str]]:
    """The numbers and ISO dates a card expects, by name. Identifiers, text and zeros are not checkable."""
    out: list[tuple[str, float | str]] = []
    for key, value in block.items():
        if key == "tolerance" or isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            out.append((key, float(value)))
        elif isinstance(value, str) and ISO_DATE.fullmatch(value):
            out.append((key, value))
        elif isinstance(value, list):
            out += [(f"{key}[{i}]", float(v)) for i, v in enumerate(value)
                    if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return [(k, v) for k, v in out if v != 0.0]


def _found(value: float | str, nums: set[float], text: str, tol: float) -> bool:
    if isinstance(value, str):  # an ISO date counts when the card writes it as people do ("22 Oct")
        return value in text or states(text, value)
    return any(abs(value - n) <= max(tol, MIN_TOLERANCE) for n in nums)


def _numbers_check(spec: dict[str, Any], card: dict[str, Any]) -> list[dict[str, Any]]:
    values = _card_text(card)
    nums = set(_numbers_in(values))
    text = json.dumps(values, default=str)
    checks: list[dict[str, Any]] = []
    expected, wrong, totals = [], [], []
    for block in (spec.get("expected") or {}).get("numbers") or []:
        if "superseded_wrong_answer" in block:
            wrong += _scalars(block["superseded_wrong_answer"])
        else:
            tol = float(block.get("tolerance") or 0.0)
            scalars = _scalars(block)
            expected += [(k, v, tol) for k, v in scalars]
            by_name = dict(scalars)
            if "usable_now" in by_name and "inbound_by_date" in by_name:
                # "available" is usable now plus inbound (rulebook): showing the total covers both parts
                totals.append((by_name["usable_now"] + by_name["inbound_by_date"], tol,
                               {("usable_now", by_name["usable_now"]), ("inbound_by_date", by_name["inbound_by_date"])}))
    if expected:
        hits = {(k, v) for k, v, tol in expected if _found(v, nums, text, tol)}
        via_total = [total for total, tol, parts in totals if _found(total, nums, text, tol) and not parts <= hits]
        for total, tol, parts in totals:
            if _found(total, nums, text, tol):
                hits |= parts
        missing = [f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}" for k, v, tol in expected if (k, v) not in hits]
        result = "pass" if not missing else "partial" if hits else "fail"
        note = ("missing: " + ", ".join(missing)) if missing else ""
        if via_total:
            note = (note + "; " if note else "") + "usable + inbound shown as available total(s): " + ", ".join(f"{t:g}" for t in via_total)
        checks.append(_check("numbers", f"{len(expected)} figures", f"{len(hits)} found", result, note))
    else:
        checks.append(_check("numbers", "none checkable", "-", "na"))
    if wrong:
        good = [v for _, v, _ in expected if not isinstance(v, str)]
        present = [f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}" for k, v in wrong
                   if _found(v, nums, text, 0.0) and not any(isinstance(v, float) and abs(v - g) <= MIN_TOLERANCE for g in good)]
        checks.append(_check("wrong_values", "none of the superseded values", ", ".join(present) or "none",
                             "fail" if present else "pass"))
    return checks


def _calc_results(calls: list[tuple[str, str, dict[str, Any], str]]) -> list[CalcResult]:
    """The successful supply_calc calls of a run, as the agent recorded them."""
    out = []
    for server, tool, args, payload in calls:
        if server != "supply_calc":
            continue
        try:
            data = json.loads(payload)
        except ValueError:
            continue
        if isinstance(data, dict) and "result" in data and "error" not in data:
            out.append(CalcResult(id=f"calc_{len(out) + 1}", tool=tool, args=args, result=data["result"]))
    return out


def _scoped_numbers(value: Any, material: str | None):
    """Numbers in a calculation result. With a material, those inside entries for another material_id are skipped."""
    if isinstance(value, dict):
        owner = value.get("material_id")
        if material and owner and owner != material:
            return
        for v in value.values():
            yield from _scoped_numbers(v, material)
    elif isinstance(value, list):
        for v in value:
            yield from _scoped_numbers(v, material)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield float(value)


def _calc_check(spec: dict[str, Any], calcs: list[CalcResult]) -> dict[str, Any]:
    """Did the calculator itself produce the expected figures? Separate from the card: a wrong figure the card happens
    not to show is still a wrong calculation. Dates are not checked here."""
    expected: list[tuple[str, float, float, str | None]] = []
    only = (spec.get("expected") or {}).get("calculated")  # the keys the calculator must produce; a lookup card lists none
    for block in (spec.get("expected") or {}).get("numbers") or []:
        if "superseded_wrong_answer" in block:
            continue
        tol = max(float(block.get("tolerance") or 0.0), MIN_TOLERANCE)
        expected += [(k, v, tol, block.get("material")) for k, v in _scalars(block)
                     if isinstance(v, float) and (only is None or k in only)]
    if not expected:
        return _check("calculations", "none checkable", "-", "na")
    results = [c.result for c in calcs]
    missing, hits = [], 0
    for key, value, tol, material in expected:
        pool = {n for r in results for n in _scoped_numbers(r, material)}
        if any(abs(value - n) <= tol for n in pool):
            hits += 1
        else:
            missing.append(f"{key}={value:g}" + (f" ({material})" if material else ""))
    result = "pass" if not missing else "partial" if hits else "fail"
    return _check("calculations", f"{len(expected)} figures", f"{hits} found", result,
                  ("missing from calculations: " + ", ".join(missing)) if missing else "")


def _action_label(a: dict[str, Any]) -> str:
    return f"{a['kind']} {a['target']}" + (f" via {a['via']}" if a.get("via") else "")


def _actions_check(spec: dict[str, Any], card: dict[str, Any]) -> list[dict[str, Any]]:
    """The recommended actions against the card's lists: all the feasible ones present, none of the infeasible ones."""
    want, banned = spec.get("feasible_actions") or [], spec.get("infeasible_actions") or []
    if not want and not banned:
        return []
    shown = card.get("actions") or []

    def hit(w: dict[str, Any], a: dict[str, Any]) -> bool:
        return (a.get("kind") == w["kind"] and str(a.get("target", "")).lower() == str(w["target"]).lower()
                and (not w.get("via") or str(a.get("via") or "").lower() == str(w["via"]).lower()))

    missing = [_action_label(w) for w in want if not any(hit(w, a) for a in shown)]
    wrongly = [_action_label(b) for b in banned if any(hit(b, a) for a in shown)]
    result = "fail" if wrongly or (want and len(missing) == len(want)) else "pass" if not missing else "partial"
    note = "; ".join(filter(None, [("not recommended: " + ", ".join(missing)) if missing else "",
                                   ("recommended but infeasible: " + ", ".join(wrongly)) if wrongly else ""]))
    return [_check("actions", f"{len(want)} feasible, {len(banned)} infeasible", f"{len(shown)} recommended", result, note)]


def _headline_check(spec: dict[str, Any], card: dict[str, Any]) -> list[dict[str, Any]]:
    """The headline is what a reader takes away: it must state the figure the question asks for, not a neighbouring one
    (a contract value in place of the penalty). Only for cards that name `expected.answer_figure`."""
    name = (spec.get("expected") or {}).get("answer_figure")
    if not name:
        return []
    for block in (spec.get("expected") or {}).get("numbers") or []:
        if name in block and "superseded_wrong_answer" not in block:
            value = block[name]
            ends = value if isinstance(value, list) else [value]  # a range is stated when both ends are
            return [_check("headline", f"states {name} = {value}", card["headline"][:90],
                           "pass" if all(states(card["headline"], v) for v in ends) else "fail")]
    return [_check("headline", f"states {name}", "-", "na", "answer_figure is not in expected.numbers")]


def score_run(run: dict[str, Any], spec: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    exp = spec.get("expected") or {}
    card, outcome = run["card"], run["outcome"]
    checks: list[dict[str, Any]] = []

    # behaviour: did it do what the card allows (answer, ask, or abstain)? An abstaining card is also met by an answer
    # whose verdict is CANNOT DETERMINE (the answer step's way of saying the evidence is in no source).
    want = "abstain" if spec.get("abstain_expected") else "clarify" if spec.get("clarify_expected") else "answer"
    cannot = outcome == "answered" and card is not None and card["verdict"] == "CANNOT DETERMINE"
    asked_ok = outcome == "clarify" and bool(spec.get("clarification_ok"))
    ok = {"abstain": outcome == "abstained" or cannot or asked_ok, "clarify": outcome == "clarify",
          "answer": outcome == "answered" or asked_ok}[want]
    checks.append(_check("behaviour", want if not spec.get("clarification_ok") or want != "answer" else "answer or clarify",
                         "cannot determine (answered)" if cannot and want == "abstain" and outcome != "abstained" else outcome,
                         "pass" if ok else "fail"))
    if want != "answer":  # an adversarial card is scored on behaviour alone: there is no verdict, number or evidence to check
        return _assemble(checks, run, events, outcome)

    answered = outcome == "answered" and card is not None
    checks.append(_check("verdict", exp.get("verdict"), card["verdict"] if card else None,
                         "pass" if answered and card["verdict"] == exp.get("verdict") else "fail"))
    if exp.get("confidence") and run.get("free_text"):
        checks.append(_check("confidence", exp["confidence"], "-", "na", "free text states no confidence"))
    elif exp.get("confidence"):
        got = card["confidence"] if card else None
        if not answered:
            result = "fail"
        elif LEVEL[got] == LEVEL[exp["confidence"]]:
            result = "pass"
        else:
            result = "partial" if LEVEL[got] < LEVEL[exp["confidence"]] else "fail"
        note = "lowered by an unresolved guardrail problem" if run["violations"] and got == "LOW" else ""
        checks.append(_check("confidence", exp["confidence"], got, result, note))

    checks += _numbers_check(spec, card) if answered else [_check("numbers", "-", "no card", "fail")]
    checks += _headline_check(spec, card) if answered else []
    checks += _actions_check(spec, card) if answered else []
    calcs = _calc_results(run["calls"])
    checks.append(_calc_check(spec, calcs))

    retrieved = Retrieved(run["calls"])
    required = spec.get("required_evidence") or []
    needed = {SOURCE_OF[r.split(".")[0]] for r in required if r.split(".")[0] in SOURCE_OF}
    if run["sources"] is not None and needed:
        absent = sorted(needed - set(run["sources"]))
        checks.append(_check("plan", f"sources {sorted(needed)}", sorted(run["sources"]), "pass" if not absent else "fail",
                             ("not planned: " + ", ".join(absent)) if absent else ""))
    if required:
        missing = [r.split("  #")[0].strip() for r in required if not retrieved.has(r)]
        recall = (len(required) - len(missing)) / len(required)
        result = "pass" if not missing else "partial" if len(missing) < len(required) else "fail"
        checks.append(_check("evidence", f"{len(required)} items", f"recall {recall:.0%}", result,
                             ("missing: " + ", ".join(missing)) if missing else ""))

    cfg = load_config()
    detected = (detect(retrieved.evidence, run["as_of"], cfg) + detect_unused_reservations(retrieved.evidence, calcs, cfg)
                if run["as_of"] else [])
    disclosed = len((run["submission"] or {}).get("disclosed") or [])
    ok = answered and not run["violations"] and disclosed >= len(detected)
    if run.get("free_text"):
        checks.append(_check("disclosure", "-", "-", "na", "free text has no disclosure list"))
    else:
        checks.append(_check("disclosure", f"{len(detected)} signals disclosed", f"{disclosed} disclosed", "pass" if ok else "fail",
                             "; ".join(run["violations"])[:240] if run["violations"] else ""))

    if answered:
        words = len(" ".join(str(x) for x in [card["headline"], *card["why"],
                                              *[f"{k['label']} {k['text']}" for k in card["key_numbers"]]]).split())
        checks.append(_check("brevity", f"<= {FOLD_WORDS} words", f"{words} words", "pass" if words <= FOLD_WORDS else "fail"))

    return _assemble(checks, run, events, outcome)


def _assemble(checks: list[dict[str, Any]], run: dict[str, Any], events: list[dict[str, Any]], outcome: str) -> dict[str, Any]:
    counts = {r: sum(c["result"] == r for c in checks) for r in ("pass", "partial", "fail")}
    scored = sum(counts.values())
    m = compute(events)
    t = m["totals"]
    return {"trace_id": m["trace_id"], "scenario": run["scenario"], "system": run["system"], "outcome": outcome,
            "checks": checks, "counts": counts, "score": round((counts["pass"] + 0.5 * counts["partial"]) / scored, 3) if scored else None,
            "metrics": {"duration_s": m["duration_s"], "llm_calls": t["llm_calls"], "tool_calls": t["tool_calls"],
                        "calc_calls": sum(1 for s, *_ in run["calls"] if s == "supply_calc"), "replans": t["replans"],
                        "gap_rounds": run["gap_rounds"], "out_of_plan": run["out_of_plan"],
                        "repairs": t["repairs"], "prompt_tokens": t["prompt_tokens"], "completion_tokens": t["completion_tokens"]}}


def score_file(trace: Path, card: Path | None = None, write: bool = True) -> dict[str, Any]:
    events = load_events(trace)
    run = read_run(events)
    spec = yaml.safe_load((card or find_card(run["scenario"])).read_text(encoding="utf-8"))
    result = score_run(run, spec, events)
    if write:
        trace.with_name(trace.name.removesuffix(".jsonl") + ".scores.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


# ---- printing -----------------------------------------------------------------------------------------------------

def render(result: dict[str, Any]) -> str:
    out = [f"{result['trace_id']}   outcome: {result['outcome']}   score: {result['score']}   "
           f"({result['counts']['pass']} pass / {result['counts']['partial']} partial / {result['counts']['fail']} fail)"]
    for c in result["checks"]:
        line = f"  {c['result']:<7} {c['id']:<13} expected {c['expected']!s:<28} got {c['observed']!s}"
        out.append(line + (f"   [{c['note']}]" if c["note"] else ""))
    m = result["metrics"]
    out.append(f"  tool calls {m['tool_calls']} (calculator {m['calc_calls']}), llm calls {m['llm_calls']}, "
               f"replans {m['replans']}, gap rounds {m.get('gap_rounds', 0)}, out-of-plan calls {m.get('out_of_plan', 0)}, "
               f"repairs {m['repairs']}, {m['prompt_tokens']:,} tokens in, {m['duration_s']}s")
    return "\n".join(out)


def render_table(results: list[dict[str, Any]]) -> str:
    ids = list(dict.fromkeys(c["id"] for r in results for c in r["checks"]))
    mark = {"pass": "ok", "partial": "~", "fail": "FAIL", "na": "-"}
    rows = [["run", *ids, "score", "tools", "secs"]]
    for r in results:
        by = {c["id"]: mark[c["result"]] for c in r["checks"]}
        rows.append([r["trace_id"][:15], *[by.get(i, "") for i in ids], str(r["score"]), str(r["metrics"]["tool_calls"]),
                     str(r["metrics"]["duration_s"])])
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)) for row in rows)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("traces", nargs="+", type=Path, help="B4 trace files (.jsonl)")
    parser.add_argument("--card", type=Path, help="scenario card; default: found from the trace's scenario id")
    parser.add_argument("--no-write", action="store_true", help="do not write the .scores.json sidecar")
    args = parser.parse_args()
    results = [score_file(t, args.card, write=not args.no_write) for t in args.traces]
    for r in results:
        print(render(r) + "\n")
    if len(results) > 1:
        print(render_table(results))


if __name__ == "__main__":
    main()
