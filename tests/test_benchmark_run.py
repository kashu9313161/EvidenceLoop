"""The benchmark runner: unreviewed questions refused, the estimate and confirmation, results
files, the --max-usd cap, resume and --compare. Offline: fake providers and a fixed evaluator on
the small shop snapshot."""

import json

import pytest
import yaml

from evaluation.benchmark import run as bench
from intelligence import budget
from intelligence.ask import PLAIN_SYSTEM
from intelligence.providers import Completion
from intelligence.providers.fake import FakeProvider
from tests.test_ask import FixedEvaluator, shop  # noqa: F401 (fixture)


def write_questions(path, snapshot, reviewed=True):
    questions = [
        {"id": "s-h1", "kind": "how_it_works", "question": "how are order totals priced?",
         "expected_facts": ["total sums the items", "place_order calls pricing.total"],
         "expected_paths": [{"path": "shop/pricing.py", "start": 3, "end": 4,
                             "contains": "def total"}]},
        {"id": "s-h2", "kind": "change_impact",
         "question": "what breaks if place_order changes its signature?",
         "expected_facts": ["the orders endpoint calls place_order", "It is in shop/api.py"],
         "expected_paths": [{"path": "shop/api.py", "start": 8, "end": 9,
                             "contains": "place_order()"}]},
        {"id": "s-l1", "kind": "lookup", "question": "what calls total",
         "expected_facts": ["place_order calls total", "It is called in shop/orders.py"],
         "expected_paths": [{"path": "shop/orders.py", "start": 3, "end": 4,
                             "contains": "pricing.total"}]},
    ]
    for q in questions:
        q.update(snapshot=snapshot, reviewed=reviewed)
    path.write_text(yaml.safe_dump({"version": 1, "questions": questions}, sort_keys=False),
                    encoding="utf-8")
    return path


def answering(system, messages):
    """A0 cites path:line; the others cite evidence ids."""
    if system == PLAIN_SYSTEM:
        return {"summary": "Totals.", "claims": [
            {"text": "total sums the items",
             "citations": [{"path": "shop/pricing.py", "start": 3, "end": 4}]}]}
    return {"summary": "Totals.", "claims": [{"text": "total sums the items",
                                              "evidence_ids": ["E1"]}]}


GRADES = {"facts": [{"index": 1, "present": True, "reasoning": "Stated."},
                    {"index": 2, "present": False, "reasoning": "Not stated."}]}


class Paid(FakeProvider):
    """A fake provider with a price (see `priced`): 500 output tokens a call."""

    def complete(self, system, messages, schema, max_tokens=4000):
        done = super().complete(system, messages, schema, max_tokens)
        return Completion(done.data, input_tokens=100, output_tokens=500)


@pytest.fixture
def priced(monkeypatch):
    # $1 per million output tokens, input free: a call costs $0.0005, and the cap check
    # assumes the whole allowance (answer $0.002, grading $0.0015).
    monkeypatch.setitem(budget.PRICES_PER_MTOK, "bench-model", (0.0, 1.0))


def models(answer=None, grader=None):
    return bench.Models(answer or FakeProvider(answering), None,
                        grader or FakeProvider(GRADES, model="grader-1"), "test grader",
                        evaluator=FixedEvaluator())


@pytest.fixture
def setup(shop, tmp_path):  # noqa: F811
    questions = write_questions(tmp_path / "questions.yaml", shop)
    out = tmp_path / "results"

    def go(configs=("A0", "A", "C"), **kwargs):
        kwargs.setdefault("models", models())
        kwargs.setdefault("yes", True)
        kwargs.setdefault("run_id", "t1")
        return bench.run(list(configs), questions_path=questions, out_dir=out,
                         progress=lambda *_: None, **kwargs)

    return go, questions, out


def test_unreviewed_questions_are_refused(shop, tmp_path):  # noqa: F811
    questions = write_questions(tmp_path / "q.yaml", shop, reviewed=False)
    answer = FakeProvider(answering)
    with pytest.raises(SystemExit, match="--allow-unreviewed"):
        bench.run(["A"], questions_path=questions, models=models(answer), yes=True,
                  out_dir=tmp_path / "out", progress=lambda *_: None)
    assert answer.calls == []
    state = bench.run(["A"], questions_path=questions, models=models(answer), yes=True,
                      allow_unreviewed=True, out_dir=tmp_path / "out", progress=lambda *_: None)
    assert len(state["records"]) == 3


def test_configs_are_checked_and_ordered():
    assert bench.parse_configs("C, A0,A,C") == ["A0", "A", "C"]
    with pytest.raises(SystemExit, match="Unknown configuration Z"):
        bench.parse_configs("A,Z")


def test_the_estimate_comes_first_and_no_sends_nothing(setup):
    go, _, out = setup
    answer, printed = FakeProvider(answering), []
    state = bench.run(["A0", "A", "C"], questions_path=setup[1], out_dir=out,
                      models=models(answer), confirm=lambda _: "no", run_id="t0",
                      progress=printed.append)
    assert state is None and answer.calls == []
    assert not (out / "t0.json").exists()
    text = printed[1]
    assert "| A0 plain LLM, whole repository | 3 |" in text  # A0 answers every question
    assert "| A full-text evidence | 2 |" in text  # the lookup is answered from the index
    assert "| C B + verification | 2 | 8-12 |" in text
    assert go(estimate_only=True)["estimate"]["pairs"] == 9


def test_a_run_writes_json_results_md_and_grader_check(setup):
    go, _, out = setup
    state = go()
    assert len(state["records"]) == 9 and state["failures"] == []
    by = {(r["question_id"], r["config"]): r for r in state["records"]}
    assert by[("s-l1", "A")]["zero_ai"] and by[("s-l1", "C")]["zero_ai"]
    assert not by[("s-l1", "A0")]["zero_ai"]  # A0 has no router
    assert by[("s-h1", "A0")]["claims"][0]["citations"] == [
        {"path": "shop/pricing.py", "start": 3, "end": 4}]
    assert by[("s-h1", "A")]["claims"][0]["post"]["status"] == "verified"
    assert by[("s-h1", "A")]["grading"]["coverage"] == 0.5
    assert "text" not in by[("s-h1", "A")]["evidence"][0]

    saved = json.loads((out / "t1.json").read_text(encoding="utf-8"))
    assert saved["summary"]["configs"]["A"]["lookup_zero_ai"] == 1.0
    assert saved["models"]["grader"] == {"provider": "fake", "model": "grader-1"}
    md = (out / "t1.results.md").read_text(encoding="utf-8")
    assert "## By configuration" in md and "### lookup" in md and "### change impact" in md
    assert md.count("| A0 | ") == 4  # the main table and one per kind
    assert setup[1].read_text(encoding="utf-8").split('snapshot: ')[1].split("\n")[0] in md
    assert "fake/fake-model" in md and "fake/grader-1" in md
    assert state["updated_at"][:10] in md
    check = (out / "t1.grader_check.md").read_text(encoding="utf-8")
    assert check.count("## ") == 9  # fewer than 10 gradings: all of them


def test_the_budget_cap_stops_cleanly_and_keeps_partial_results(setup, priced):
    go, _, out = setup
    answer = Paid(answering, model="bench-model")
    grader = Paid(GRADES, model="bench-model")
    state = go(["A"], models=models(answer, grader), max_usd=0.0029)
    # Pair 1 fits: answer (could cost $0.002) then grading. Pair 2's answer could pass the cap.
    assert [r["question_id"] for r in state["records"]] == ["s-h1"]
    assert "--max-usd" in state["stopped"] and "--run-id t1" in state["stopped"]
    assert state["spent_usd"] == pytest.approx(0.001)
    assert len(answer.calls) == 1
    saved = json.loads((out / "t1.json").read_text(encoding="utf-8"))
    assert [r["question_id"] for r in saved["records"]] == ["s-h1"]
    assert "Incomplete" in (out / "t1.results.md").read_text(encoding="utf-8")


def test_max_usd_needs_priced_models(setup):
    go, _, _ = setup
    with pytest.raises(SystemExit, match="No price is known for fake-model"):
        go(["A"], max_usd=1.0)


def test_resume_skips_finished_pairs(setup, priced):
    go, _, _ = setup
    go(["A"], models=models(Paid(answering, model="bench-model"),
                            Paid(GRADES, model="bench-model")), max_usd=0.0029)
    answer = Paid(answering, model="bench-model")
    state = go(["A"], models=models(answer, Paid(GRADES, model="bench-model")))
    assert len(answer.calls) == 1  # only s-h2: s-h1 is done and s-l1 needs no AI
    assert sorted(r["question_id"] for r in state["records"]) == ["s-h1", "s-h2", "s-l1"]
    assert state["stopped"] is None

    again = Paid(error="must not be called", model="bench-model")
    state = go(["A"], models=models(again, Paid(GRADES, model="bench-model")))
    assert again.calls == [] and len(state["records"]) == 3

    with pytest.raises(SystemExit, match="used other models"):
        go(["A"], models=models(FakeProvider(answering, model="other")))


def test_failed_pairs_are_tried_again_on_resume(setup):
    go, _, _ = setup
    state = go(["A"], models=models(FakeProvider(error="rate limited")))
    assert [r["question_id"] for r in state["records"]] == ["s-l1"]  # the index needs no AI
    assert {f["question_id"] for f in state["failures"]} == {"s-h1", "s-h2"}
    answer = FakeProvider(answering)
    state = go(["A"], models=models(answer))
    assert len(answer.calls) == 2 and state["failures"] == []
    assert len(state["records"]) == 3


def test_compare_prints_both_runs_with_the_difference(setup):
    go, _, out = setup
    go(["A", "C"], run_id="r1")
    second = json.loads((out / "r1.json").read_text(encoding="utf-8"))
    second["run_id"] = "r2"
    second["summary"]["configs"]["A"]["fact_coverage"] = 0.75
    second["summary"]["configs"]["A"]["cost_per_question"] = None
    (out / "r2.json").write_text(json.dumps(second), encoding="utf-8")
    text = bench.compare("r1", str(out / "r2.json"), out)
    assert "| A | Fact coverage | 50% | 75% | +25.0 pp |" in text
    assert "| C | Fact coverage | 50% | 50% | +0.0 pp |" in text
    assert "| A | Cost / question | - | - | - |" in text
    with pytest.raises(SystemExit, match="No run 'nope'"):
        bench.compare("r1", "nope", out)
