"""Benchmark: does Ask's retrieval and verification beat a plain LLM?

    python -m evaluation.benchmark.run                         # A0, A, B and C on every question
    python -m evaluation.benchmark.run --configs A,C --repo minbpe --limit 5 --max-usd 0.50
    python -m evaluation.benchmark.run --estimate              # print the estimate, call nothing
    python -m evaluation.benchmark.run --compare RUN_A RUN_B

Before anything is sent it checks questions.yaml (verify.py), refuses unreviewed questions unless
--allow-unreviewed is passed, prints the model calls and cost it expects per configuration, and
waits for a yes (--yes skips the wait). Each question runs every chosen configuration in turn, so
a run cut short still compares the configurations on the same questions.

- --max-usd: the most this invocation may spend: answering, judging, grading and the
  after-the-fact checks together. Every provider call is checked against it before it is sent,
  assuming the call uses its whole output allowance, so the cap is never passed. The pair that
  would pass it is dropped, and the run stops with everything finished so far.
- --run-id: results go to results/<run_id>.json, saved after every pair. Running again with the
  same id resumes: pairs (question, configuration) already in the file are skipped, and failed
  ones are tried again. The models must be the same.
- Writes results/<run_id>.json (everything), results/<run_id>.results.md (the tables) and
  results/<run_id>.grader_check.md (10 random gradings to check the grader by hand).

Models come from the environment as in the app: EL_PROVIDER / EL_MODEL_ASK answer, EL_EVALUATOR
and EL_MODEL_JUDGE judge, and the grader is a different model where possible
(metrics.choose_grader; EL_GRADE_PROVIDER / EL_MODEL_GRADE override). README.md explains the
configurations and how to read the results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from analysis.understanding.report import load_report
from evaluation.benchmark import metrics, verify
from intelligence.ask import (
    ANSWER_MAX_TOKENS,
    ANSWER_SYSTEM,
    CONFIGURATIONS,
    MAX_CLAIMS,
    PLAIN_SYSTEM,
    _input_room,
    answer_lookup,
    ask,
    plain_source,
)
from intelligence.budget import Budget, BudgetExceeded, cost_usd, estimate_tokens
from intelligence.evaluators import Evaluator, Thresholds
from intelligence.evaluators.choice import evaluator_kind, make_evaluator
from intelligence.evaluators.jev import jev_status, jev_version
from intelligence.evaluators.llm_judge import JUDGE_SYSTEM
from intelligence.providers import Provider, ai_status, provider_for
from intelligence.sendlog import Metered, Send, record_sends
from retrieval.evidence import build_evidence, format_evidence
from retrieval.source import SnapshotFiles
from verification.checks import UNVERIFIED

HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
CONFIG_ORDER = ("A0", "A", "B", "C")
CONFIG_LABELS = {"A0": "plain LLM, whole repository", "A": "full-text evidence",
                 "B": "Ask's evidence (+ graph, issues)", "C": "B + verification"}
JUDGE_MAX_TOKENS = 1200  # LlmJudgeEvaluator's allowance
OVERHEAD_BUDGET = (10**9, 10.0**9)  # grading and post-checks: only --max-usd limits them

# What the estimate assumes. Typical: a normal answer. High: every output allowance used (not a
# bound: --max-usd is the guarantee).
TYPICAL = {"answer_out": 900, "claims": 4, "items_cited": 1.5, "judge_out": 150,
           "grade_out": 300}
HIGH = {"answer_out": ANSWER_MAX_TOKENS, "claims": MAX_CLAIMS, "items_cited": 3,
           "judge_out": JUDGE_MAX_TOKENS, "grade_out": metrics.GRADER_MAX_TOKENS}
A0_ITEM_CHARS = 1500  # a cited range, for judging A0's claims (it has no evidence package)


# --------------------------------------------------------------------------- the run's spend cap


class RunCapReached(BudgetExceeded):
    """The next call could take this invocation past --max-usd."""


class RunCap:
    """--max-usd across every provider call of one invocation."""

    def __init__(self, max_usd: float | None) -> None:
        self.max_usd = max_usd
        self.spent = 0.0
        self.reached = False

    def check(self, model: str, input_tokens: int, max_output: int) -> None:
        if self.max_usd is None:
            return
        cost = cost_usd(model, input_tokens, max_output)
        if cost is None or self.spent + cost > self.max_usd:
            self.reached = True
            raise RunCapReached(f"the run's limit of ${self.max_usd:g} (--max-usd) was reached")

    def add(self, cost: float | None) -> None:
        self.spent += cost or 0.0


class CappedBudget(Budget):
    """A per-question budget that is also checked against the run's --max-usd. Every provider
    call goes through Budget.check and Budget.record (the LLM judge and Jev included)."""

    def __init__(self, max_tokens: int, max_cost: float, cap: RunCap) -> None:
        super().__init__(max_tokens, max_cost)
        self.cap = cap

    def check(self, model: str, prompt_chars: int, max_output: int) -> None:
        super().check(model, prompt_chars, max_output)
        self.cap.check(model, estimate_tokens(prompt_chars), max_output)

    def record(self, model: str, input_tokens: int, output_tokens: int) -> float | None:
        cost = super().record(model, input_tokens, output_tokens)
        self.cap.add(cost)
        return cost


# --------------------------------------------------------------------------- inputs


@dataclass
class Models:
    answer: Provider | None
    judge: Provider | None
    grader: Provider | None
    grader_reason: str = ""
    evaluator: Evaluator | None = None  # tests: a fixed evaluator instead of EL_EVALUATOR's

    @classmethod
    def from_env(cls) -> Models:
        answer = provider_for("ask")
        grader, why = metrics.choose_grader(answer)
        return cls(answer, provider_for("judge"), grader, why)

    def evaluator_for(self, metered: Metered) -> Evaluator | None:
        return self.evaluator or make_evaluator(self.judge, metered)

    def judge_model(self) -> str | None:
        if self.evaluator is not None:
            return self.evaluator.name
        if evaluator_kind() == "jev":
            return jev_version()
        return self.judge.model if self.judge else None

    def problem(self) -> str | None:
        """Why the run can't start, or None."""
        if self.answer is None:
            return ai_status()[1] or "No answering model is configured."
        if self.evaluator is None and evaluator_kind() == "jev" and not jev_status()[0]:
            return f"EL_EVALUATOR is jev, but {jev_status()[1]}"
        if self.evaluator is None and evaluator_kind() != "jev" and self.judge is None:
            return "No judge model is configured (C and the unsupported-claim checks need one)."
        if self.grader is None:
            return f"No grading model: {self.grader_reason}"
        return None

    def priced(self) -> list[str]:
        """Models with no known price (--max-usd can't be enforced for them)."""
        models = [self.answer.model if self.answer else None, self.grader.model
                  if self.grader else None]
        if self.evaluator is None:
            models.append(self.judge_model())
        return sorted({m for m in models if m and cost_usd(m, 1, 1) is None})

    def describe(self) -> dict:
        def one(p: Provider | None) -> dict | None:
            return {"provider": p.name, "model": p.model} if p else None

        return {"answer": one(self.answer), "judge": one(self.judge),
                "evaluator": self.evaluator.name if self.evaluator else evaluator_kind(),
                "judge_model": self.judge_model(), "grader": one(self.grader),
                "grader_reason": self.grader_reason}


def load_questions(path: Path, roots: dict[str, Path] | None = None,
                   allow_unreviewed: bool = False) -> list[dict]:
    """questions.yaml once verify passes and, unless allowed, every question is reviewed."""
    report = verify.check(path, roots)
    if report.problems:
        raise SystemExit(f"{path} failed verification, so it won't be run:\n  "
                         + "\n  ".join(report.problems)
                         + "\nRun `python -m evaluation.benchmark.verify` for details.")
    if report.unreviewed and not allow_unreviewed:
        shown = ", ".join(report.unreviewed[:8]) + (" ..." if len(report.unreviewed) > 8 else "")
        raise SystemExit(f"{len(report.unreviewed)} of {report.total} questions aren't reviewed "
                         f"yet ({shown}). Review them from LABEL_SHEET.md and set "
                         "`reviewed: true`, or pass --allow-unreviewed for a trial run.")
    return verify.load(path)


def select(questions: list[dict], repo: str | None = None, limit: int | None = None) -> list[dict]:
    chosen = [q for q in questions if not repo or repo.lower() in q["snapshot"].lower()]
    if repo and not chosen:
        known = ", ".join(sorted({q["snapshot"] for q in questions}))
        raise SystemExit(f"No question's snapshot matches --repo {repo!r}. Snapshots: {known}")
    return chosen[:limit] if limit else chosen


def parse_configs(text: str) -> list[str]:
    names = [c.strip() for c in text.split(",") if c.strip()]
    unknown = [c for c in names if c not in CONFIGURATIONS]
    if unknown or not names:
        raise SystemExit(f"Unknown configuration {', '.join(unknown) or '(none)'}; choose from "
                         f"{', '.join(CONFIG_ORDER)}.")
    return [c for c in CONFIG_ORDER if c in names]


class Snapshots:
    """Each snapshot's report and files, loaded once."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[dict, SnapshotFiles]] = {}
        self._plain: dict[tuple[str, str], int] = {}

    def get(self, snapshot_id: str) -> tuple[dict, SnapshotFiles]:
        if snapshot_id not in self._cache:
            report = load_report(snapshot_id)
            if report is None:
                raise SystemExit(f"{snapshot_id} hasn't been analysed in this database. Add the "
                                 "repository at that commit in the app, then run again.")
            self._cache[snapshot_id] = (report, SnapshotFiles(snapshot_id))
        return self._cache[snapshot_id]

    def plain_chars(self, snapshot_id: str, model: str) -> int:
        """About how many characters A0 sends for this snapshot (its source, cut to the room)."""
        key = (snapshot_id, model)
        if key not in self._plain:
            report, files = self.get(snapshot_id)
            room = _input_room(Budget.from_env(), model, ANSWER_MAX_TOKENS) * 3
            source, _ = plain_source(report, files, room - len(PLAIN_SYSTEM) - 200)
            self._plain[key] = len(PLAIN_SYSTEM) + 100 + len(source)
        return self._plain[key]


# --------------------------------------------------------------------------- estimate


def estimate(pairs: list[tuple[dict, str]], models: Models, snapshots: Snapshots) -> dict:
    """Model calls and cost per configuration, worked out offline (the router, the evidence and
    A0's source are built exactly as the run will; outputs follow TYPICAL and HIGH)."""
    answer_model, judge_model = models.answer.model, models.judge_model()
    grader_model = models.grader.model if models.grader else None
    rows = {c: {"pairs": 0, "answer_calls": 0, "judge_calls": [0, 0], "cost": [0.0, 0.0]}
            for c in CONFIG_ORDER if any(c == p[1] for p in pairs)}
    overhead = {"grade_calls": 0, "judge_calls": [0, 0], "cost": [0.0, 0.0]}
    unknown: set[str] = set()
    lookups: dict[str, bool] = {}
    evidence: dict[tuple[str, bool], list] = {}

    def add(where: dict, model: str | None, chars: float, out: int, i: int, times: int = 1) -> None:
        cost = cost_usd(model, estimate_tokens(int(chars)), out) if model else None
        if cost is None:
            unknown.add(model or "?")
        else:
            where["cost"][i] += cost * times

    for q, config in pairs:
        options, row = CONFIGURATIONS[config], rows[config]
        row["pairs"] += 1
        report, files = snapshots.get(q["snapshot"])
        if q["id"] not in lookups:
            looked = answer_lookup(q["snapshot"], q["question"])
            lookups[q["id"]] = looked is not None and bool(looked["claims"])
        grade_chars = (len(metrics.GRADER_SYSTEM) + len(q["question"]) + 120
                       + sum(len(f) + 4 for f in q["expected_facts"]))
        if not options.plain and lookups[q["id"]]:  # answered from the index: graded only
            overhead["grade_calls"] += 1
            for i, lim in enumerate((TYPICAL, HIGH)):
                add(overhead, grader_model, grade_chars + 400, lim["grade_out"], i)
            continue
        if options.plain:
            answer_chars, item_chars = snapshots.plain_chars(q["snapshot"], answer_model), \
                A0_ITEM_CHARS
        else:
            key = (q["id"], options.graph)
            if key not in evidence:
                evidence[key] = build_evidence(q["snapshot"], q["question"], report, files,
                                               graph=options.graph)
            items = evidence[key]
            if not items:  # nothing matches: Ask answers without a call
                continue
            answer_chars = (len(ANSWER_SYSTEM) + len(q["question"]) + 12
                            + len(format_evidence(items)))
            item_chars = mean(len(e.text) for e in items)
        row["answer_calls"] += 1
        overhead["grade_calls"] += 1
        for i, lim in enumerate((TYPICAL, HIGH)):
            add(row, answer_model, answer_chars, lim["answer_out"], i)
            judge_chars = len(JUDGE_SYSTEM) + 250 + lim["items_cited"] * item_chars
            where = row if options.verify else overhead  # C judges; the rest are post-checked
            where["judge_calls"][i] += lim["claims"]
            add(where, judge_model, judge_chars, lim["judge_out"], i, lim["claims"])
            add(overhead, grader_model, grade_chars + 200 * lim["claims"], lim["grade_out"], i)
    total = [sum(r["cost"][i] for r in rows.values()) + overhead["cost"][i] for i in (0, 1)]
    return {"pairs": len(pairs), "configs": rows, "overhead": overhead, "total": total,
            "unknown_prices": sorted(unknown), "typical": TYPICAL, "high": HIGH}


def money(value: float | None) -> str:
    if value is None:
        return "-"
    return f"${value:.2f}" if value >= 1 else f"${value:.4f}"


def _calls(pair: list[int]) -> str:
    return str(pair[0]) if pair[0] == pair[1] else f"{pair[0]}-{pair[1]}"


def format_estimate(est: dict, models: Models, done: int = 0) -> str:
    m = models.describe()
    lines = [f"Estimate for {est['pairs']} question/configuration pairs"
             + (f" ({done} already done in this run id)" if done else "") + ", before any call:",
             "",
             "| Configuration | Answer calls | Judge calls | Cost (typical) | Cost (high) |",
             "|---|---|---|---|---|"]
    answers = judges_t = judges_m = 0
    for config, row in est["configs"].items():
        lines.append(f"| {config} {CONFIG_LABELS[config]} | {row['answer_calls']} "
                     f"| {_calls(row['judge_calls'])} | {money(row['cost'][0])} "
                     f"| {money(row['cost'][1])} |")
        answers += row["answer_calls"]
        judges_t += row["judge_calls"][0]
        judges_m += row["judge_calls"][1]
    o = est["overhead"]
    all_judges = _calls([judges_t + o["judge_calls"][0], judges_m + o["judge_calls"][1]])
    lines += [f"| Measurement: {o['grade_calls']} gradings, after-the-fact checks | "
              f"| {_calls(o['judge_calls'])} | {money(o['cost'][0])} | {money(o['cost'][1])} |",
              f"| Total | {answers} | {all_judges} | {money(est['total'][0])} "
              f"| {money(est['total'][1])} |",
              "",
              f"Typical: about {TYPICAL['answer_out']} output tokens an answer, "
              f"{TYPICAL['claims']} claims, {TYPICAL['judge_out']} tokens a judgment, "
              f"{TYPICAL['grade_out']} a grading. High: every output allowance and "
              f"{HIGH['claims']} claims. Input is counted at 3 characters a token (cautious).",
              f"Answering: {_who(m['answer'])} | judge: {m['evaluator']} ({m['judge_model']}) | "
              f"grader: {_who(m['grader'])}, {m['grader_reason']}"]
    if est["unknown_prices"]:
        lines.append(f"No price is known for {', '.join(est['unknown_prices'])}: its calls "
                     "aren't in the costs.")
    return "\n".join(lines)


def _who(model: dict | None) -> str:
    return f"{model['provider']}/{model['model']}" if model else "none"


# --------------------------------------------------------------------------- one pair


def _send(s: Send) -> dict:
    return {"purpose": s.purpose, "provider": s.provider, "model": s.model,
            "input_tokens": s.input_tokens, "output_tokens": s.output_tokens,
            "cost_usd": s.cost_usd, "latency_ms": s.latency_ms, "error": s.error,
            "prompt_sha256": s.prompt_sha256, "prompt_chars": len(s.prompt), "sent_at": s.sent_at}


def run_pair(question: dict, config: str, models: Models, snapshots: Snapshots,
             cap: RunCap) -> dict:
    """Ask the question under one configuration, check its claims after the fact and grade it.
    If the cap is reached on the way the caller drops the result (cap.reached)."""
    limits = Budget.from_env()
    own = Metered(CappedBudget(limits.max_tokens, limits.max_cost, cap))
    started = time.perf_counter()
    result = ask(question["snapshot"], question["question"], models.answer, models.judge,
                 models.evaluator, options=CONFIGURATIONS[config], metered=own)
    wall_ms = (time.perf_counter() - started) * 1000
    if cap.reached:
        return {}
    evidence = result["evidence"]
    claims = [{"text": c["text"], "status": c["status"], "reason": c["reason"],
               "evidence_ids": c["evidence_ids"],
               "citations": metrics.citations_for(c, evidence), "post": None}
              for c in result["claims"]]
    overhead = Metered(CappedBudget(*OVERHEAD_BUDGET, cap))
    _, files = snapshots.get(question["snapshot"])
    evaluator = (models.evaluator_for(overhead) if any(c["status"] == UNVERIFIED for c in claims)
                 else None)
    metrics.post_check(claims, evidence, files, evaluator, Thresholds(**result["thresholds"]))
    if cap.reached:
        return {}
    record = {
        "question_id": question["id"], "snapshot": question["snapshot"],
        "kind": question["kind"], "config": config, "status": result["status"],
        "route_kind": result["kind"], "route": result["route"], "summary": result["summary"],
        "zero_ai": result["status"] == "answered" and not own.sends,
        "claims": claims,
        "evidence": [{k: v for k, v in e.items() if k != "text"} for e in evidence],
        "plain": result.get("plain"), "wall_ms": round(wall_ms, 1),
        "sends": [_send(s) for s in own.sends],
    }
    record["grading"] = metrics.grade(question, record, models.grader, overhead)
    record["overhead_sends"] = [_send(s) for s in overhead.sends]
    record_sends(question["snapshot"], None, overhead.sends)  # what left the machine, all of it
    return record


def failed(record: dict) -> str | None:
    """Why a pair should be tried again on resume (a provider failure, not a wrong answer)."""
    if record["status"] == "failed":
        return record["summary"]
    if (record.get("grading") or {}).get("error"):
        return f"grading failed: {record['grading']['error']}"
    return None


# --------------------------------------------------------------------------- the run


def _code_version() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, text=True,
                             capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _confirmed(confirm: Callable[[str], str]) -> bool:
    try:
        answer = confirm("Send these calls? Type yes to run: ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def run(configs: list[str], *, questions_path: Path = verify.DEFAULT_QUESTIONS,
        repo: str | None = None, limit: int | None = None, max_usd: float | None = None,
        run_id: str | None = None, allow_unreviewed: bool = False, yes: bool = False,
        estimate_only: bool = False, models: Models | None = None, out_dir: Path = RESULTS_DIR,
        roots: dict[str, Path] | None = None, confirm: Callable[[str], str] = input,
        progress: Callable[[str], None] = print) -> dict | None:
    """Returns the run's state (what results/<run_id>.json holds), or None if not confirmed."""
    every = load_questions(questions_path, roots, allow_unreviewed)
    questions = select(every, repo, limit)
    if not questions:
        raise SystemExit("No questions to run.")
    run_id = run_id or datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    if not re.fullmatch(r"[\w.-]+", run_id):
        raise SystemExit("--run-id may use letters, digits, '.', '-' and '_' only.")
    models = models or Models.from_env()
    if problem := models.problem():
        raise SystemExit(problem)
    if max_usd is not None and models.priced():
        raise SystemExit(f"No price is known for {', '.join(models.priced())}, so --max-usd "
                         "can't be enforced. Choose priced models or leave --max-usd out.")

    path = out_dir / f"{run_id}.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    described = models.describe()
    if state and state["models"] != described:
        raise SystemExit(f"Run {run_id} used other models ({state['models']}); start a new "
                         "--run-id to run with these.")
    done = {(r["question_id"], r["config"]) for r in state["records"]} if state else set()
    pairs = [(q, c) for q in questions for c in configs if (q["id"], c) not in done]

    snapshots = Snapshots()
    for snapshot in sorted({q["snapshot"] for q in questions}):
        snapshots.get(snapshot)  # every snapshot analysed, before anything is sent
    if pairs:
        progress(f"Working out the estimate for {len(pairs)} pairs (offline: the router, the "
                 "evidence and A0's source are built as the run will; about a minute for all)...")
        est = estimate(pairs, models, snapshots)
        progress(format_estimate(est, models, len(done)))
        if max_usd is not None:
            progress(f"--max-usd ${max_usd:g}: the run stops before any call that could pass it.")
        if estimate_only:
            return {"estimate": est}
        if not yes and not _confirmed(confirm):
            progress("Not run: nothing was sent.")
            return None
    else:
        progress(f"Nothing left to run in {run_id}: every pair is done.")
        if estimate_only:
            return {"estimate": None}

    limits = Budget.from_env()
    state = state or {
        "run_id": run_id, "started_at": _now(), "code_version": _code_version(),
        "questions_file": str(questions_path), "models": described,
        "thresholds": Thresholds.from_env().to_dict(),
        "per_question_limits": {"max_tokens": limits.max_tokens, "max_cost_usd": limits.max_cost},
        "configs": [], "snapshots": [], "records": [], "failures": [], "spent_usd": 0.0,
    }
    state["questions_sha256"] = hashlib.sha256(Path(questions_path).read_bytes()).hexdigest()
    state["configs"] = [c for c in CONFIG_ORDER if c in set(state["configs"]) | set(configs)]
    state["snapshots"] = sorted(set(state["snapshots"]) | {q["snapshot"] for q in questions})
    state["failures"] = [f for f in state["failures"]
                         if (f["question_id"], f["config"]) not in {(q["id"], c) for q, c in pairs}]
    state["stopped"] = None
    cap = RunCap(max_usd)
    for n, (question, config) in enumerate(pairs, 1):
        cap.reached = False
        before = cap.spent
        record = run_pair(question, config, models, snapshots, cap)
        if cap.reached:
            state["stopped"] = (f"Stopped before finishing {question['id']} {config}: the next "
                                f"call could pass --max-usd ${max_usd:g}. Finished pairs are kept; "
                                f"run again with --run-id {run_id} to go on.")
            progress(state["stopped"])
            break
        why = failed(record)
        if why:
            state["failures"].append({"question_id": question["id"], "config": config,
                                      "reason": why, "at": _now()})
        else:
            state["records"].append(record)
        state["spent_usd"] = round(state["spent_usd"] + cap.spent - before, 6)
        state["updated_at"] = _now()
        _save(path, state)
        coverage = (record.get("grading") or {}).get("coverage")
        progress(f"  {n}/{len(pairs)} {question['id']} {config}: "
                 + (f"failed ({why})" if why else
                    f"{record['status']}, coverage {'-' if coverage is None else f'{coverage:.0%}'}"
                    f", {money(cap.spent - before)}"))
    return finish(state, every, out_dir, progress)


def finish(state: dict, questions: list[dict], out_dir: Path,
           progress: Callable[[str], None] = print) -> dict:
    """Summaries, grader_check.md and results.md for everything the run holds."""
    qmap = {q["id"]: q for q in questions}
    records = [r for r in state["records"] if r["question_id"] in qmap]
    state["updated_at"] = _now()
    state["summary"] = metrics.summarize_run(records, qmap)
    run_id = state["run_id"]
    check = out_dir / f"{run_id}.grader_check.md"
    state["grader_check"] = {"path": check.name,
                             "gradings": metrics.export_grader_check(records, qmap, check,
                                                                     seed=run_id)}
    report = out_dir / f"{run_id}.results.md"
    report.write_text(render_markdown(state, qmap), encoding="utf-8", newline="\n")
    _save(out_dir / f"{run_id}.json", state)
    progress(f"\n{len(records)} pairs recorded, {len(state['failures'])} failed (tried again on "
             f"resume). Results: {report}  Grader check: {check}")
    return state


# --------------------------------------------------------------------------- results.md


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:,.0f}"


COLUMNS = [  # (header, metrics key, format)
    ("Fact coverage", "fact_coverage", _pct),
    ("Citation precision", "citation_precision", _pct),
    ("Citation recall", "citation_recall", _pct),
    ("Unsupported claims", "unsupported_rate", _pct),
    ("Raw unsupported", "raw_unsupported_rate", _pct),
    ("Latency p50 (ms)", "latency_p50_ms", _num),
    ("Latency p95 (ms)", "latency_p95_ms", _num),
    ("Tokens / question", "tokens_per_question", _num),
    ("Cost / question", "cost_per_question", money),
    ("Lookup accuracy", "lookup_accuracy", _pct),
    ("Lookups with zero AI", "lookup_zero_ai", _pct),
]


def _table(summaries: dict[str, dict]) -> list[str]:
    head = ["Config", "Questions", *[c[0] for c in COLUMNS], "Claims stated",
            "Insufficient / rejected"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for config, s in summaries.items():
        claims = s.get("claims", {})
        cells = [config, str(s["questions"]), *[fmt(s.get(key)) for _, key, fmt in COLUMNS],
                 str(s.get("claims_stated", 0)),
                 f"{claims.get('insufficient', 0)} / {claims.get('rejected', 0)}"]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def render_markdown(state: dict, qmap: dict[str, dict]) -> str:
    m, t, lim = state["models"], state["thresholds"], state["per_question_limits"]
    summary = state["summary"]
    run_questions = {r["question_id"] for r in state["records"]}
    lines = [
        f"# Benchmark results: {state['run_id']}", "",
        f"- Date: {state['updated_at'][:10]} (started {state['started_at']}, last updated "
        f"{state['updated_at']}); code {state.get('code_version') or 'unknown'}",
        f"- Answering model: {_who(m['answer'])}. Evaluator: {m['evaluator']} "
        f"({m['judge_model']}). Grader: {_who(m['grader'])}, {m['grader_reason']}.",
        "- Snapshots: " + ", ".join(f"`{s}`" for s in state["snapshots"]),
        f"- Questions: {len(run_questions)} of {len(qmap)}; {len(state['records'])} pairs "
        f"recorded, {len(state['failures'])} failed (tried again on resume).",
        f"- Per-question limits, as Ask ships: {lim['max_tokens']:,} tokens, "
        f"${lim['max_cost_usd']:g}. Thresholds: support >= {t['support']}, sufficiency >= "
        f"{t['sufficiency']}, contradiction < {t['contradiction']}.",
    ]
    if state.get("stopped"):
        lines.append(f"- **Incomplete.** {state['stopped']}")
    lines += ["", "## By configuration", "",
              "A0 vs A isolates retrieval, A vs B graph context, B vs C verification. README.md "
              "defines every column.", "", *_table(summary["configs"]), "", "## By kind"]
    for kind in metrics.KINDS:
        rows = {c: k[kind] for c, k in summary["by_kind"].items() if kind in k}
        if rows:
            lines += ["", f"### {kind.replace('_', ' ')}", "", *_table(rows)]
    own = sum(s.get("cost_total") or 0 for s in summary["configs"].values())
    over = sum(s.get("overhead_cost_total") or 0 for s in summary["configs"].values())
    gc = state.get("grader_check", {})
    lines += ["", "## Cost", "",
              f"Configurations: {money(own)}. Measurement (grading and the after-the-fact "
              f"checks): {money(over)}. Spent by this run id in all: {money(state['spent_usd'])}.",
              "", "## Grader check", "",
              f"`{gc.get('path')}` holds {gc.get('gradings', 0)} random gradings. Mark each fact; "
              "if you agree with the grader on fewer than about 90%, don't trust fact coverage "
              "until the rubric or the facts are fixed.", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- --compare

COMPARED = [("fact_coverage", "Fact coverage", "pct"),
            ("citation_precision", "Citation precision", "pct"),
            ("citation_recall", "Citation recall", "pct"),
            ("unsupported_rate", "Unsupported claims", "pct"),
            ("raw_unsupported_rate", "Raw unsupported", "pct"),
            ("latency_p50_ms", "Latency p50", "ms"), ("latency_p95_ms", "Latency p95", "ms"),
            ("tokens_per_question", "Tokens / question", "num"),
            ("cost_per_question", "Cost / question", "usd"),
            ("lookup_accuracy", "Lookup accuracy", "pct"),
            ("lookup_zero_ai", "Lookups with zero AI", "pct")]


def _load_run(ref: str, out_dir: Path) -> dict:
    path = Path(ref)
    if not (path.suffix == ".json" and path.is_file()):
        path = out_dir / f"{ref}.json"
    if not path.is_file():
        raise SystemExit(f"No run {ref!r} (looked for {path}).")
    state = json.loads(path.read_text(encoding="utf-8"))
    if "summary" not in state:
        raise SystemExit(f"{path} has no summary yet.")
    return state


def _show(value: float | None, kind: str) -> str:
    if value is None:
        return "-"
    return {"pct": _pct, "ms": lambda v: f"{v:,.0f} ms", "num": _num, "usd": money}[kind](value)


def _delta(a: float | None, b: float | None, kind: str) -> str:
    if a is None or b is None:
        return "-"
    d = b - a
    return {"pct": f"{d * 100:+.1f} pp", "ms": f"{d:+,.0f} ms", "num": f"{d:+,.0f}",
            "usd": f"{'+' if d >= 0 else '-'}${abs(d):.4f}"}[kind]


def compare(ref_a: str, ref_b: str, out_dir: Path = RESULTS_DIR) -> str:
    a, b = _load_run(ref_a, out_dir), _load_run(ref_b, out_dir)
    lines = [f"# {a['run_id']} vs {b['run_id']}", ""]
    for state in (a, b):
        m = state["models"]
        lines.append(f"- {state['run_id']}: answering {_who(m['answer'])}, evaluator "
                     f"{m['evaluator']} ({m['judge_model']}), grader {_who(m['grader'])}; "
                     f"{len(state['records'])} pairs"
                     + (" (incomplete)" if state.get("stopped") else ""))
    lines += ["", f"| Config | Metric | {a['run_id']} | {b['run_id']} | Difference |",
              "|---|---|---|---|---|"]
    sa, sb = a["summary"]["configs"], b["summary"]["configs"]
    for config in CONFIG_ORDER:
        if config not in sa and config not in sb:
            continue
        for key, label, kind in COMPARED:
            va, vb = sa.get(config, {}).get(key), sb.get(config, {}).get(key)
            lines.append(f"| {config} | {label} | {_show(va, kind)} | {_show(vb, kind)} "
                         f"| {_delta(va, vb, kind)} |")
    return "\n".join(lines)


# --------------------------------------------------------------------------- command line


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--configs", default=",".join(CONFIG_ORDER),
                        help="comma-separated: A0, A, B, C (default: all)")
    parser.add_argument("--repo", help="only questions whose snapshot id contains this text")
    parser.add_argument("--limit", type=int, help="only the first N questions")
    parser.add_argument("--max-usd", type=float,
                        help="the most this invocation may spend; it stops cleanly before")
    parser.add_argument("--run-id", help="results/<run_id>.json; an existing id resumes")
    parser.add_argument("--allow-unreviewed", action="store_true",
                        help="run questions not yet reviewed (trial runs only)")
    parser.add_argument("--yes", action="store_true", help="don't wait for confirmation")
    parser.add_argument("--estimate", action="store_true",
                        help="print the estimate and exit without calling any model")
    parser.add_argument("--compare", nargs=2, metavar=("RUN_A", "RUN_B"),
                        help="print two runs side by side with the difference per metric")
    parser.add_argument("--questions", type=Path, default=verify.DEFAULT_QUESTIONS)
    args = parser.parse_args(argv)
    if args.compare:
        print(compare(*args.compare))
        return 0
    state = run(parse_configs(args.configs), questions_path=args.questions, repo=args.repo,
                limit=args.limit, max_usd=args.max_usd, run_id=args.run_id,
                allow_unreviewed=args.allow_unreviewed, yes=args.yes,
                estimate_only=args.estimate)
    return 0 if state is None or not state.get("stopped") else 2


if __name__ == "__main__":
    sys.exit(main())
