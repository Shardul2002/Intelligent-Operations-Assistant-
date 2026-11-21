"""The comparison table reads many traces and cards; these tests build both by hand."""

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from _evidence import AS_OF

from mrc.eval import compare
from mrc.tracing.tracer import Tracer


def _card(root, split, name, verdict="YES", family="QF1", challenges=("CH3",)):
    path = root / "cards" / split
    path.mkdir(parents=True, exist_ok=True)
    spec = {"id": name, "family": family, "as_of": AS_OF, "clarification_ok": False, "abstain_expected": False,
            "challenges": list(challenges), "expected": {"verdict": verdict, "confidence": "MEDIUM",
                                                         "numbers": [{"material": "MAT-1", "required": 100.0, "tolerance": 1.0}]}}
    (path / f"{name}.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")


def _b4(root, name, verdict="YES", confidence="MEDIUM"):
    card = {"verdict": verdict, "confidence": confidence, "headline": "Need 100 kg.", "why": [], "key_numbers": [],
            "conflicts_and_caveats": [], "not_verified": []}
    with Tracer(root / "traces", question="q", system="b4", scenario=name, as_of=AS_OF) as t:
        with t.stage("answer") as stage:
            stage.done("done", detail={"outcome": "answered", "card": card, "violations": [], "submission": {"disclosed": []}})
    return t.path


def _b2(root, name, answer):
    with Tracer(root / "traces", question="q", system="b2", scenario=name, as_of=AS_OF) as t:
        with t.stage("agent_loop") as stage:
            stage.done("done", detail={"answer": answer})
    return t.path


def _rows(root, **kw):
    return compare.collect(root / "traces", root / "cards", **kw)


def test_the_table_has_one_cell_per_card_and_system_and_a_summary_by_split(tmp_path):
    _card(tmp_path, "dev", "c1")
    _card(tmp_path, "val", "c2")
    _b4(tmp_path, "c1")
    _b2(tmp_path, "c1", "No. Short of material.")
    _b4(tmp_path, "c2", verdict="NO")
    text = compare.render(_rows(tmp_path))
    lines = text.splitlines()
    assert lines[0].split() == ["split", "card", "b2", "b4"]
    assert any(l.startswith("dev") and "c1" in l and "(1)" in l for l in lines)
    assert any(l.split()[:2] == ["val", "b4"] for l in lines) and lines[-1].startswith("systems with no scored traces") and "b3" in lines[-1]


def test_all_runs_averages_a_cell_and_the_default_keeps_only_the_latest(tmp_path):
    _card(tmp_path, "dev", "c1")
    _b4(tmp_path, "c1")               # scores 1.0 on verdict, number missing -> partial overall
    _b4(tmp_path, "c1", verdict="NO")  # wrong verdict
    latest, every = _rows(tmp_path), _rows(tmp_path, latest=False)
    assert len(latest) == 1 and len(every) == 2
    assert "(2)" in compare.per_card(every, ["b4"], False) and "(1)" in compare.per_card(latest, ["b4"], False)


def test_holdout_cards_are_aggregated_not_listed_unless_asked(tmp_path):
    _card(tmp_path, "holdout", "secret")
    _b4(tmp_path, "secret")
    rows = _rows(tmp_path)
    assert "secret" not in compare.render(rows) and "secret" in compare.render(rows, holdout_detail=True)
    assert any(l.split()[:2] == ["holdout", "b4"] for l in compare.render(rows).splitlines())  # the aggregate row is there


def test_summaries_group_by_family_and_challenge(tmp_path):
    _card(tmp_path, "dev", "c1", family="QF1", challenges=("CH3", "CH13"))
    _card(tmp_path, "dev", "c2", family="QF2", challenges=("CH1",))
    _b4(tmp_path, "c1")
    _b4(tmp_path, "c2")
    by_family = compare.summary(_rows(tmp_path), ["b4"], "family")
    assert "QF1" in by_family and "QF2" in by_family
    by_challenge = compare.summary(_rows(tmp_path), ["b4"], "challenge")
    assert all(tag in by_challenge for tag in ("CH3", "CH13", "CH1"))


def test_unfinished_and_unknown_traces_are_skipped_not_scored(tmp_path, capsys):
    _card(tmp_path, "dev", "c1")
    full = _b4(tmp_path, "c1")
    lines = full.read_text(encoding="utf-8").splitlines()
    cut = full.with_name("2000-01-01_0000_c1_b4.jsonl")
    cut.write_text("\n".join(l for l in lines if json.loads(l)["event"] != "trace_end") + "\n", encoding="utf-8")
    _b4(tmp_path, "no_such_card")
    rows = _rows(tmp_path)
    assert [r["scenario"] for r in rows] == ["c1"] and "skipped 2" in capsys.readouterr().err
