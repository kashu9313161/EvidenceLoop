"""Benchmark metrics on a hand-made fixture: stated claims, citation overlap, the grader, the
after-the-fact checks, the summaries and the grader-check export. Offline: fake providers and a
fixed evaluator."""

import pytest

from evaluation.benchmark import metrics
from intelligence.evaluators import Thresholds
from intelligence.providers import named_provider
from intelligence.providers.fake import FakeProvider
from intelligence.sendlog import Metered
from retrieval.source import range_sha256
from tests.test_ask import FixedEvaluator
from verification.checks import INSUFFICIENT, REJECTED, UNVERIFIED, VERIFIED

QUESTIONS = {
    "q1": {"id": "q1", "kind": "how_it_works", "question": "How does a work?",
           "expected_facts": ["a calls b", "b returns a token"],
           "expected_paths": [{"path": "a.py", "start": 10, "end": 20},
                              {"path": "b.py", "start": 1, "end": 5}]},
    "q2": {"id": "q2", "kind": "lookup", "question": "where is token",
           "expected_facts": ["token is a function", "It is defined in a.py"],
           "expected_paths": [{"path": "a.py", "start": 30, "end": 31}]},
}


def claim(text, status, *cites, post=None):
    return {"text": text, "status": status, "reason": "", "evidence_ids": [],
            "citations": [{"path": p, "start": s, "end": e} for p, s, e in cites],
            "post": {"status": post, "reason": ""} if post else None}


def send(purpose, latency, tokens=(0, 0), cost=0.0):
    return {"purpose": purpose, "model": "m", "input_tokens": tokens[0],
            "output_tokens": tokens[1], "cost_usd": cost, "latency_ms": latency}


def record(qid, config, claims, coverage=None, sends=(), zero_ai=False, overhead=()):
    return {"question_id": qid, "snapshot": "s", "kind": QUESTIONS[qid]["kind"],
            "config": config, "status": "answered", "zero_ai": zero_ai, "claims": claims,
            "grading": {"model": "grader", "coverage": coverage, "facts": []}
            if coverage is not None else None,
            "sends": list(sends), "overhead_sends": list(overhead)}


@pytest.fixture
def records():
    return [
        # A: two unverified claims, one citing an expected range; the after-the-fact check
        # rejects the other.
        record("q1", "A", [claim("a calls b", UNVERIFIED, ("a.py", 12, 14), post=VERIFIED),
                           claim("c is odd", UNVERIFIED, ("c.py", 1, 3), post=REJECTED)],
               coverage=0.5, sends=[send("answer", 100, (1000, 200), 0.001)],
               overhead=[send("grade", 30, (300, 50), 0.0004)]),
        # A: a lookup answered from the index.
        record("q2", "A", [claim("token is in a.py", VERIFIED, ("a.py", 30, 30), post=VERIFIED)],
               coverage=1.0, zero_ai=True),
        # C: one verified claim; the rejected and insufficient ones aren't stated, even though
        # the rejected one cites an expected range.
        record("q1", "C", [claim("a calls b", VERIFIED, ("a.py", 10, 20), post=VERIFIED),
                           claim("b is cached", REJECTED, ("b.py", 1, 5), post=REJECTED),
                           claim("b retries", INSUFFICIENT, ("b.py", 2, 2), post=INSUFFICIENT)],
               coverage=0.5, sends=[send("answer", 200, (2000, 300), 0.002),
                                    send("judge", 50, (500, 40), None)]),
        # C: the lookup fell through to the model, which stated nothing.
        record("q2", "C", [], coverage=0.0, sends=[send("answer", 80, (900, 20), 0.0009)]),
    ]


# --------------------------------------------------------------------------- claims & citations


def test_stated_claims_are_unverified_or_verified_only(records):
    assert [c["text"] for c in metrics.stated(records[0])] == ["a calls b", "c is odd"]
    assert [c["text"] for c in metrics.stated(records[2])] == ["a calls b"]


def test_overlap_needs_the_same_path_and_shared_lines():
    a = {"path": "a.py", "start": 10, "end": 20}
    assert metrics.overlaps(a, {"path": "a.py", "start": 20, "end": 25})
    assert metrics.overlaps(a, {"path": "a.py", "start": 1, "end": 10})
    assert not metrics.overlaps(a, {"path": "a.py", "start": 21, "end": 30})
    assert not metrics.overlaps(a, {"path": "b.py", "start": 10, "end": 20})


def test_citation_precision_and_recall(records):
    assert metrics.citation_scores(records[0], QUESTIONS["q1"]["expected_paths"]) == (0.5, 0.5)
    assert metrics.citation_scores(records[1], QUESTIONS["q2"]["expected_paths"]) == (1.0, 1.0)
    # C's rejected claim cites b.py 1-5, but it isn't stated, so b.py isn't recalled.
    assert metrics.citation_scores(records[2], QUESTIONS["q1"]["expected_paths"]) == (1.0, 0.5)
    # Nothing cited: no precision, zero recall.
    assert metrics.citation_scores(records[3], QUESTIONS["q2"]["expected_paths"]) == (None, 0.0)


def test_citations_come_from_the_evidence_items():
    evidence = [{"id": "E1", "path": "a.py", "start": 3, "end": 9},
                {"id": "E2", "path": "b.py", "start": 1, "end": 2}]
    found = metrics.citations_for({"evidence_ids": ["E2", "E9"]}, evidence)
    assert found == [{"path": "b.py", "start": 1, "end": 2}]


# --------------------------------------------------------------------------- after-the-fact checks


class Files:
    """Just enough of SnapshotFiles for the citation checks."""

    def __init__(self, files):
        self.files = files

    def has(self, path):
        return path in self.files

    def lines(self, path):
        return self.files.get(path)


def test_post_check_judges_unchecked_claims_and_keeps_checked_ones():
    lines = [f"line {n}" for n in range(1, 21)]
    files = Files({"a.py": lines})
    evidence = [
        {"id": "E1", "path": "a.py", "start": 2, "end": 4, "kind": "code", "label": "",
         "text": "\n".join(lines[1:4]), "sha256": range_sha256(lines, 2, 4)},
        {"id": "E2", "path": "a.py", "start": 5, "end": 6, "kind": "code", "label": "",
         "text": "", "sha256": "stale"},
    ]
    claims = [
        {"text": "a is fine", "status": UNVERIFIED, "evidence_ids": ["E1"]},
        {"text": "a is stale", "status": UNVERIFIED, "evidence_ids": ["E2"]},
        {"text": "a was checked", "status": INSUFFICIENT, "reason": "Low support.",
         "evidence_ids": ["E1"]},
    ]
    evaluator = FixedEvaluator()
    metrics.post_check(claims, evidence, files, evaluator, Thresholds())
    assert [c["post"]["status"] for c in claims] == [VERIFIED, REJECTED, INSUFFICIENT]
    assert claims[2]["post"]["reason"] == "Low support."
    assert evaluator.seen == [("a is fine", ["E1"])]  # rejected by the checks; C's kept
    assert metrics.unsupported(claims) == (2, 3)


# --------------------------------------------------------------------------- the grader


def grader_saying(*verdicts):
    return FakeProvider({"facts": [{"index": n, "present": present, "reasoning": why}
                                   for n, present, why in verdicts]}, model="grader-1")


def test_grade_scores_the_stated_claims_with_reasons(records):
    grader = grader_saying((1, True, 'It says "a calls b".'), (2, False, "Not mentioned."))
    grading = metrics.grade(QUESTIONS["q1"], records[2], grader, Metered())
    assert grading["coverage"] == 0.5
    assert grading["model"] == "grader-1"
    assert grading["facts"][0] == {"fact": "a calls b", "present": True,
                                   "reasoning": 'It says "a calls b".'}
    prompt = grader.calls[0]["messages"][0]["content"]
    assert "<answer>\n- a calls b\n</answer>" in prompt
    assert "b is cached" not in prompt  # rejected: not stated, so not graded
    assert "1. a calls b\n2. b returns a token" in prompt
    assert grader.calls[0]["system"] == metrics.GRADER_SYSTEM


def test_grade_without_stated_claims_scores_zero_without_a_call(records):
    grader = FakeProvider(error="must not be called")
    grading = metrics.grade(QUESTIONS["q2"], records[3], grader, Metered())
    assert grading["coverage"] == 0.0
    assert grader.calls == []


def test_a_fact_the_grader_skips_counts_as_absent(records):
    grading = metrics.grade(QUESTIONS["q1"], records[0], grader_saying((1, True, "Yes.")),
                            Metered())
    assert grading["coverage"] == 0.5
    assert grading["facts"][1]["reasoning"] == "The grader skipped this fact."


def test_a_failed_grading_is_kept_out_of_coverage(records):
    grading = metrics.grade(QUESTIONS["q1"], records[0], FakeProvider(error="down"), Metered())
    assert grading["coverage"] is None and grading["error"] == "down"
    assert metrics.grade(QUESTIONS["q1"], records[0], None, Metered())["coverage"] is None


class Stub:
    def __init__(self, name, model):
        self.name, self.model = name, model


@pytest.fixture
def providers(monkeypatch):
    """named_provider with only the providers in `available` keyed."""
    available: set[str] = set()

    def fake(name, model=None):
        if name not in available:
            return None
        return Stub(name, model or metrics.DEFAULT_MODELS[name])

    monkeypatch.setattr(metrics, "named_provider", fake)
    for name in ("EL_GRADE_PROVIDER", "EL_MODEL_GRADE"):
        monkeypatch.delenv(name, raising=False)
    return available


def test_the_grader_is_another_provider_when_there_is_one(providers):
    providers.update({"anthropic", "gemini"})
    grader, why = metrics.choose_grader(Stub("anthropic", "claude-haiku-5-5"))
    assert (grader.name, grader.model) == ("gemini", "gemini-3.5-flash-lite")
    assert "different provider" in why


def test_the_grader_is_a_sibling_model_with_one_provider(providers):
    providers.add("anthropic")
    grader, _ = metrics.choose_grader(Stub("anthropic", "claude-haiku-5-5"))
    assert grader.model == "claude-sonnet-5-5"
    answer = Stub("anthropic", "claude-opus-5-5")
    grader, why = metrics.choose_grader(answer)
    assert grader is answer and "read with care" in why


def test_the_grader_can_be_chosen(providers, monkeypatch):
    providers.update({"anthropic", "gemini"})
    monkeypatch.setenv("EL_GRADE_PROVIDER", "gemini")
    monkeypatch.setenv("EL_MODEL_GRADE", "gemini-3.6-flash")
    grader, _ = metrics.choose_grader(Stub("anthropic", "claude-haiku-5-5"))
    assert (grader.name, grader.model) == ("gemini", "gemini-3.6-flash")
    monkeypatch.delenv("EL_GRADE_PROVIDER")
    grader, _ = metrics.choose_grader(Stub("anthropic", "claude-haiku-5-5"))
    assert (grader.name, grader.model) == ("anthropic", "gemini-3.6-flash")


def test_named_provider_needs_its_key(monkeypatch):
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert named_provider("gemini") is None
    assert named_provider("nope") is None
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    provider = named_provider("gemini", "gemini-3.6-flash")
    assert (provider.name, provider.model) == ("gemini", "gemini-3.6-flash")


# --------------------------------------------------------------------------- summaries


def test_percentile_is_nearest_rank():
    assert metrics.percentile(list(range(1, 21)), 50) == 10
    assert metrics.percentile(list(range(1, 21)), 95) == 19
    assert metrics.percentile([5.0], 95) == 5.0
    assert metrics.percentile([], 50) is None


def test_summary_per_configuration(records):
    a = metrics.summarize(records[:2], QUESTIONS)
    assert a["questions"] == 2
    assert a["fact_coverage"] == 0.75
    assert a["citation_precision"] == 0.75
    assert a["citation_recall"] == 0.75
    assert a["unsupported_rate"] == pytest.approx(1 / 3)
    assert a["claims_stated"] == 3
    assert (a["latency_p50_ms"], a["latency_p95_ms"]) == (0, 100)
    assert a["tokens_per_question"] == 600
    assert a["cost_per_question"] == pytest.approx(0.0005)
    assert a["overhead_cost_total"] == pytest.approx(0.0004)
    assert (a["lookup_accuracy"], a["lookup_zero_ai"]) == (1.0, 1.0)

    c = metrics.summarize(records[2:], QUESTIONS)
    assert c["citation_precision"] == 1.0  # the question citing nothing has no precision
    assert c["citation_recall"] == 0.25
    assert c["unsupported_rate"] == 0.0
    assert c["raw_unsupported_rate"] == pytest.approx(2 / 3)
    assert c["claims"] == {VERIFIED: 1, REJECTED: 1, INSUFFICIENT: 1}
    assert (c["latency_p50_ms"], c["latency_p95_ms"]) == (80, 250)
    assert c["cost_per_question"] is None  # the judge's price is unknown: no average
    assert c["cost_unknown"] == 1 and c["cost_total"] == pytest.approx(0.0009)
    assert (c["lookup_accuracy"], c["lookup_zero_ai"]) == (0.0, 0.0)


def test_run_summary_splits_by_configuration_and_kind(records):
    summary = metrics.summarize_run(records, QUESTIONS)
    assert list(summary["configs"]) == ["A", "C"]
    assert set(summary["by_kind"]["C"]) == {"how_it_works", "lookup"}
    assert summary["by_kind"]["A"]["lookup"]["lookup_accuracy"] == 1.0
    assert summary["by_kind"]["A"]["how_it_works"]["lookup_accuracy"] is None


# --------------------------------------------------------------------------- grader check


def test_grader_check_exports_ten_seeded_gradings(records, tmp_path):
    graded = []
    for n in range(12):
        r = record("q1", "A" if n % 2 else "B", [claim(f"claim {n}", UNVERIFIED)], coverage=0.5)
        r["question_id"] = "q1"
        r["config"] = f"{r['config']}{n}"
        r["grading"]["facts"] = [{"fact": "a calls b", "present": True,
                                  "reasoning": f"It says | claim {n}."}]
        graded.append(r)
    ungraded = record("q2", "A", [], coverage=0.0)
    ungraded["grading"]["model"] = None  # scored 0 without a call: nothing to check
    out = tmp_path / "grader_check.md"
    assert metrics.export_grader_check(graded + [ungraded], QUESTIONS, out, seed="run-1") == 10
    first = out.read_text(encoding="utf-8")
    assert first.count("## ") == 10
    assert "It says \\| claim" in first and "☐ yes ☐ no" in first
    assert "where is token" not in first
    metrics.export_grader_check(list(reversed(graded)), QUESTIONS, out, seed="run-1")
    assert out.read_text(encoding="utf-8") == first  # same run, same picks
