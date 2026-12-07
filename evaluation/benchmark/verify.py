"""Check questions.yaml before anything is run against it.

    python -m evaluation.benchmark.verify [path/to/questions.yaml]

- Checks the schema: fields, unique ids, kinds, 2-4 expected facts, and expected paths with
  1-based inclusive line ranges.
- Re-reads every expected range off the snapshot on disk: the file must exist, the range must be
  inside it, and the optional `contains` text must appear in it, so a stale range can't quietly
  turn citation scoring into nonsense.
- Reports review progress (reviewed: true) and the mix of questions per snapshot and kind.

Exits 1 on any problem. run.py calls check() and refuses to start on a problem, or while any
question is unreviewed unless --allow-unreviewed is passed (for dry runs only).
"""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from evaluation.gate_a.verify import SnippetError, read_span, snapshot_roots

HERE = Path(__file__).resolve().parent
DEFAULT_QUESTIONS = HERE / "questions.yaml"
KINDS = ("lookup", "how_it_works", "change_impact")
FIELDS = ("id", "snapshot", "kind", "question", "expected_facts", "expected_paths", "reviewed")
MIN_FACTS, MAX_FACTS = 2, 4


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    total: int = 0
    reviewed: int = 0
    unreviewed: list[str] = field(default_factory=list)
    mix: Counter = field(default_factory=Counter)  # (snapshot, kind) -> count


def load(path: Path = DEFAULT_QUESTIONS) -> list[dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    questions = (data or {}).get("questions")
    if not isinstance(questions, list):
        raise ValueError("no `questions:` list")
    return questions


def _schema_problems(q: dict) -> list[str]:
    qid = q.get("id", "?")
    missing = [f for f in FIELDS if f not in q]
    if missing:
        return [f"{qid}: missing {', '.join(missing)}"]
    out = []
    if not isinstance(q["id"], str) or not q["id"].strip():
        out.append(f"{qid}: id must be a non-empty string")
    if not isinstance(q["snapshot"], str) or not q["snapshot"].strip():
        out.append(f"{qid}: snapshot must be a snapshot id")
    if q["kind"] not in KINDS:
        out.append(f"{qid}: kind {q['kind']!r} is not one of {', '.join(KINDS)}")
    if not isinstance(q["question"], str) or not q["question"].strip():
        out.append(f"{qid}: question is empty")
    facts = q["expected_facts"]
    if (not isinstance(facts, list) or not MIN_FACTS <= len(facts) <= MAX_FACTS
            or not all(isinstance(f, str) and f.strip() for f in facts)):
        out.append(f"{qid}: expected_facts must be {MIN_FACTS}-{MAX_FACTS} non-empty strings")
    if not isinstance(q["reviewed"], bool):
        out.append(f"{qid}: reviewed must be true or false")
    paths = q["expected_paths"]
    if not isinstance(paths, list) or not paths:
        out.append(f"{qid}: expected_paths must list at least one range")
        return out
    for n, span in enumerate(paths, 1):
        if not isinstance(span, dict) or not {"path", "start", "end"} <= set(span):
            out.append(f"{qid}: expected_paths[{n}] needs path, start and end")
            continue
        start, end = span["start"], span["end"]
        if not (isinstance(start, int) and isinstance(end, int) and 1 <= start <= end):
            out.append(f"{qid}: expected_paths[{n}] {span['path']}:{start}-{end} must be "
                       "1-based with start <= end")
        if "contains" in span and not (isinstance(span["contains"], str) and span["contains"]):
            out.append(f"{qid}: expected_paths[{n}] contains must be non-empty text")
    return out


def check(path: Path = DEFAULT_QUESTIONS, roots: dict[str, Path] | None = None) -> Report:
    """Everything verify reports. `roots` maps snapshot id -> directory (default: the DB)."""
    report = Report()
    try:
        questions = load(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        report.problems.append(f"Can't read questions from {path}: {exc}")
        return report
    report.total = len(questions)
    if roots is None:
        roots = snapshot_roots(sorted({q["snapshot"] for q in questions if isinstance(q, dict)
                                       and isinstance(q.get("snapshot"), str)}))
    ids = Counter(q.get("id") for q in questions if isinstance(q, dict))
    report.problems += [f"Duplicate id {i!r} ({n} questions)" for i, n in ids.items() if n > 1]

    for q in questions:
        if not isinstance(q, dict):
            report.problems.append(f"A question isn't a mapping: {q!r}")
            continue
        schema = _schema_problems(q)
        report.problems += schema
        if schema:
            continue
        report.mix[(q["snapshot"], q["kind"])] += 1
        if q["reviewed"]:
            report.reviewed += 1
        else:
            report.unreviewed.append(q["id"])
        root = roots.get(q["snapshot"])
        if root is None:
            report.problems.append(f"{q['id']}: snapshot {q['snapshot']} is not on disk "
                                   "(analyse that repository first)")
            continue
        for span in q["expected_paths"]:
            where = f"{span['path']}:{span['start']}-{span['end']}"
            try:
                text = read_span(root, span["path"], span["start"], span["end"])
            except SnippetError as exc:
                report.problems.append(f"{q['id']}: {exc}")
                continue
            if not text.strip():
                report.problems.append(f"{q['id']}: {where} is blank")
            elif span.get("contains") and span["contains"] not in text:
                report.problems.append(f"{q['id']}: {where} doesn't contain "
                                       f"{span['contains']!r} (stale range?)")
    return report


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else DEFAULT_QUESTIONS
    report = check(path)
    print(f"{path}: {report.total} questions, {report.reviewed} reviewed, "
          f"{len(report.unreviewed)} to go")
    for snapshot in sorted({s for s, _ in report.mix}):
        counts = ", ".join(f"{k} {report.mix[(snapshot, k)]}" for k in KINDS)
        print(f"  {snapshot}: {counts}")
    if report.problems:
        print(f"\n{len(report.problems)} problem(s):")
        for line in report.problems:
            print(f"  - {line}")
        return 1
    print("\nOK: every expected range reads from the snapshot on disk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
