"""Check candidates.yaml before anything is scored against it.

    python -m evaluation.gate_a.verify [path/to/candidates.yaml]

- Re-reads every evidence snippet off the snapshot on disk and compares it with the stored text,
  so a stale line range can't silently turn a case into nonsense.
- Checks the fields, unique ids and the spelling of every label.
- Reports labelling progress, and lists cases where human_label differs from suggested_label
  (how the case was built; your label is what scores the evaluators, so a difference is
  information, not an error).

Exits 1 on any problem. run.py calls check() and refuses to start on a problem or while any case
is unlabelled.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core.textio import decode_text
from evaluation.gate_a.metrics import LABELS
from storage import database

HERE = Path(__file__).resolve().parent
DEFAULT_CASES = HERE / "candidates.yaml"
FIELDS = ("id", "repo", "snapshot", "claim", "evidence", "suggested_label", "human_label")
EVIDENCE_FIELDS = ("path", "start", "end", "text")


class SnippetError(Exception):
    """An evidence span that can't be read from the snapshot."""


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    total: int = 0
    labelled: int = 0
    label_counts: Counter = field(default_factory=Counter)
    suggested_counts: Counter = field(default_factory=Counter)
    unlabelled: list[str] = field(default_factory=list)
    disagreements: list[str] = field(default_factory=list)


def load(path: Path) -> list[dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cases = (data or {}).get("cases")
    if not isinstance(cases, list):
        raise ValueError("no `cases:` list")
    return cases


def snapshot_roots(snapshots: Iterable[str]) -> dict[str, Path]:
    """Each snapshot's directory on disk (found through the DB). Missing ones are left out."""
    roots: dict[str, Path] = {}
    database.initialize_database()
    with database.get_connection() as connection:
        for sid in snapshots:
            row = connection.execute("SELECT * FROM snapshots WHERE snapshot_id = ?",
                                     (sid,)).fetchone()
            root = database.snapshot_root(row) if row is not None else None
            if root is not None:
                roots[sid] = root
    return roots


def read_span(root: Path, path: str, start: int, end: int) -> str:
    """Lines start..end (1-based, inclusive) exactly as they are on disk."""
    root = Path(root).resolve()
    full = (root / path).resolve()
    if not full.is_relative_to(root) or not full.is_file():
        raise SnippetError(f"{path} is not a file in the snapshot")
    text = decode_text(full.read_bytes())
    if text is None:
        raise SnippetError(f"{path} is binary")
    lines = text.splitlines()
    if not 1 <= start <= end <= len(lines):
        raise SnippetError(f"{path}:{start}-{end} is outside the file ({len(lines)} lines)")
    return "\n".join(lines[start - 1:end])


def check(path: Path = DEFAULT_CASES, roots: dict[str, Path] | None = None) -> Report:
    """Everything verify reports. `roots` maps snapshot id -> directory (default: the DB)."""
    report = Report()
    try:
        cases = load(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        report.problems.append(f"Can't read cases from {path}: {exc}")
        return report
    report.total = len(cases)
    if roots is None:
        roots = snapshot_roots(sorted({c.get("snapshot") for c in cases
                                       if isinstance(c, dict) and isinstance(c.get("snapshot"),
                                                                             str)}))
    ids = Counter(c.get("id") for c in cases if isinstance(c, dict))
    report.problems += [f"Duplicate id {i!r} ({n} cases)" for i, n in ids.items() if n > 1]

    for case in cases:
        if not isinstance(case, dict):
            report.problems.append(f"A case isn't a mapping: {case!r}")
            continue
        cid = case.get("id", "?")
        evidence = case.get("evidence") if isinstance(case.get("evidence"), dict) else {}
        missing = [f for f in FIELDS if f not in case]
        missing += [f"evidence.{f}" for f in EVIDENCE_FIELDS if f not in evidence]
        if missing:
            report.problems.append(f"{cid}: missing {', '.join(missing)}")
            continue
        suggested = case["suggested_label"]
        if suggested not in LABELS:
            report.problems.append(f"{cid}: suggested_label {suggested!r} is not one of "
                                   f"{', '.join(LABELS)}")
        report.suggested_counts[suggested] += 1
        label = case["human_label"]
        if label is None or label == "":
            report.unlabelled.append(cid)
        elif label not in LABELS:
            report.problems.append(f"{cid}: human_label {label!r} is not one of "
                                   f"{', '.join(LABELS)} (or empty for not labelled yet)")
        else:
            report.labelled += 1
            report.label_counts[label] += 1
            if label != suggested:
                report.disagreements.append(
                    f"{cid}: labelled {label}, built as {suggested}. Claim: {case['claim']} "
                    f"Why it was built that way: {case.get('reason', '')}")

        root = roots.get(case["snapshot"])
        if root is None:
            report.problems.append(f"{cid}: snapshot {case['snapshot']} is not on disk "
                                   "(analyse that repository first)")
            continue
        try:
            on_disk = read_span(root, evidence["path"], int(evidence["start"]),
                                int(evidence["end"]))
        except (SnippetError, ValueError, TypeError) as exc:
            report.problems.append(f"{cid}: {exc}")
            continue
        if on_disk != evidence["text"]:
            report.problems.append(
                f"{cid}: evidence text no longer matches {evidence['path']}:"
                f"{evidence['start']}-{evidence['end']} on disk (stale range or edited text)")
    return report


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else DEFAULT_CASES
    report = check(path)
    print(f"{path}: {report.total} cases, {report.labelled} labelled, "
          f"{len(report.unlabelled)} to go")
    if report.suggested_counts:
        print("Built as: " + ", ".join(f"{k} {report.suggested_counts[k]}" for k in LABELS))
    if report.label_counts:
        print("Labelled: " + ", ".join(f"{k} {report.label_counts[k]}" for k in LABELS))
    if report.disagreements:
        print(f"\n{len(report.disagreements)} labels differ from how the case was built "
              "(your label is what counts; check these were deliberate):")
        for line in report.disagreements:
            print(f"  - {line}")
    if report.problems:
        print(f"\n{len(report.problems)} problem(s):")
        for line in report.problems:
            print(f"  - {line}")
        return 1
    print("\nOK: every snippet matches the snapshot on disk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
