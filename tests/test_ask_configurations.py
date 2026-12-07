"""The benchmark's Ask configurations (A0, A, B, C): what evidence each builds, which claims get
checked, and what is stored. Offline: FakeProvider and a fixed evaluator."""

from intelligence.ask import CONFIGURATIONS, AskOptions, ask, plain_claims, plain_source
from intelligence.budget import Budget
from intelligence.providers.fake import FakeProvider
from intelligence.sendlog import Metered
from retrieval.source import SnapshotFiles, range_sha256
from tests.test_ask import FixedEvaluator, answer_citing, rows, shop  # noqa: F401 (fixture)
from verification.checks import INSUFFICIENT, REJECTED, UNVERIFIED, VERIFIED

QUESTION = "how are order totals priced?"


def run(snapshot, config, provider, evaluator=None, question=QUESTION):
    metered = Metered(Budget(max_tokens=200_000, max_cost=10))
    result = ask(snapshot, question, answer_provider=provider, evaluator=evaluator,
                 options=CONFIGURATIONS[config], metered=metered)
    return result, metered


def test_a_has_the_same_code_evidence_as_b_without_graph_neighbours_or_issues(shop):  # noqa: F811
    a, _ = run(shop, "A", answer_citing())
    b, _ = run(shop, "B", answer_citing())
    assert a["evidence"] and {e["kind"] for e in a["evidence"]} == {"code"}
    extra = [e for e in b["evidence"] if e["kind"] != "code"]
    assert extra, "B should add graph neighbours or issues for this question"
    assert [e for e in b["evidence"] if e["kind"] == "code"] == a["evidence"]


def test_a_and_b_leave_claims_unchecked(shop):  # noqa: F811
    evaluator = FixedEvaluator()
    for config in ("A", "B"):
        result, metered = run(shop, config, answer_citing(("Totals come from pricing", ["E1"]),
                                                          ("Made up", ["E99"])), evaluator)
        assert [c["status"] for c in result["claims"]] == [UNVERIFIED, UNVERIFIED]
        assert result["claims"][0]["checks"] == [] and result["claims"][0]["judgment"] is None
        assert [s.purpose for s in metered.sends] == ["answer"]
    assert evaluator.seen == []


def test_c_checks_citations_then_asks_the_evaluator(shop):  # noqa: F811
    evaluator = FixedEvaluator()
    result, _ = run(shop, "C", answer_citing(("Totals come from pricing", ["E1"]),
                                             ("Made up", ["E99"])), evaluator)
    assert [c["status"] for c in result["claims"]] == [VERIFIED, REJECTED]
    assert evaluator.seen == [("Totals come from pricing", ["E1"])]  # a rejected claim isn't

    weak, _ = run(shop, "C", answer_citing(("Totals come from pricing", ["E1"])),
                  FixedEvaluator(support=0.2))
    assert weak["claims"][0]["status"] == INSUFFICIENT


def test_lookups_go_through_the_router_with_no_provider_call(shop):  # noqa: F811
    for config in ("A", "B", "C"):
        provider = answer_citing()
        result, metered = run(shop, config, provider, question="what calls total")
        assert result["kind"] == "lookup" and result["claims"]
        assert provider.calls == [] and metered.sends == []
        assert result["options"] == {**CONFIGURATIONS[config].__dict__}


def test_benchmark_runs_store_nothing_in_the_history_but_log_their_sends(shop):  # noqa: F811
    result, _ = run(shop, "B", answer_citing(("Totals come from pricing", ["E1"])))
    assert rows("asks") == []
    sends = [r for r in rows("provider_sends") if r["ask_id"] == result["id"]]
    assert len(sends) == 1 and sends[0]["latency_ms"] is not None
    assert result["options"] == {"graph": True, "verify": False, "plain": False, "store": False}


def test_the_default_options_are_ask_as_it_ships():
    assert AskOptions() == AskOptions(graph=True, verify=True, plain=False, store=True)


# --------------------------------------------------------------------------- A0


def plain_answer(*claims):
    return FakeProvider({"summary": "Totals are summed.",
                         "claims": [{"text": t, "citations": c} for t, c in claims]})


def test_a0_sends_the_numbered_source_and_skips_the_router(shop):  # noqa: F811
    provider = plain_answer()
    result = ask(shop, "what calls total", answer_provider=provider,
                 options=CONFIGURATIONS["A0"], metered=Metered(Budget(200_000, 10)))
    assert result["kind"] == "analytical" and len(provider.calls) == 1
    prompt = provider.calls[0]["messages"][0]["content"]
    assert "<source>" in prompt and "=== shop/pricing.py" in prompt
    assert "1| " in prompt and "sk-live" not in prompt  # numbered lines, secrets redacted
    # Every file with text: shop/__init__.py is empty, so one of the 8 has nothing to send.
    assert (result["plain"]["files_included"], result["plain"]["files_total"]) == (7, 8)
    assert result["plain"]["truncated"] is False


def test_a0_citations_become_checkable_evidence(shop):  # noqa: F811
    files = SnapshotFiles(shop)
    lines = files.lines("shop/pricing.py")
    data = {"claims": [
        {"text": "total is in pricing", "citations": [{"path": "./shop/pricing.py", "start": 1,
                                                       "end": 2}]},
        {"text": "same lines again", "citations": [{"path": "shop/pricing.py", "start": 1,
                                                    "end": 2}]},
        {"text": "a file that isn't there", "citations": [{"path": "shop/nope.py", "start": 1,
                                                           "end": 3}]},
        {"text": "past the end", "citations": [{"path": "shop/pricing.py", "start": 1,
                                                "end": 999}]},
        {"text": "no citation", "citations": []},
    ]}
    claims, items = plain_claims(data, files)
    assert [c["evidence_ids"] for c in claims] == [["P1"], ["P1"], ["P2"], ["P3"], []]
    assert items[0].path == "shop/pricing.py" and items[0].sha256 == range_sha256(lines, 1, 2)
    assert items[1].sha256 == "" and items[2].sha256 == ""  # they fail the citation checks


def test_a0_source_is_cut_to_the_budget(shop):  # noqa: F811
    from analysis.understanding.report import load_report

    report, files = load_report(shop), SnapshotFiles(shop)
    full, meta = plain_source(report, files, 1_000_000)
    assert meta["truncated"] is False
    cut, meta = plain_source(report, files, 400)
    assert meta["truncated"] is True and len(cut) <= 400 + len("</source>")

    provider = plain_answer()
    small = Budget(max_tokens=2000 + 400, max_cost=10)  # room for the answer and a little source
    result = ask(shop, QUESTION, answer_provider=provider, options=CONFIGURATIONS["A0"],
                 metered=Metered(small))
    assert result["status"] == "answered" and result["plain"]["truncated"] is True
    assert small.tokens <= small.max_tokens


def test_a0_claims_are_unverified_until_scored(shop):  # noqa: F811
    result = ask(shop, QUESTION, answer_provider=plain_answer(
        ("total sums prices", [{"path": "shop/pricing.py", "start": 1, "end": 2}])),
        options=CONFIGURATIONS["A0"], metered=Metered(Budget(200_000, 10)))
    assert [c["status"] for c in result["claims"]] == [UNVERIFIED]
    assert result["evidence"][0]["id"] == "P1" and rows("asks") == []
