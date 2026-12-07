"""The benchmark question set: schema checks, range re-reading and the review sheet (offline)."""

from pathlib import Path

import yaml

from evaluation.benchmark import label_sheet, verify

SNAP = "github:o/r@1"
CODE = "def add(a, b):\n    return a + b\n\n\ndef caller():\n    return add(1, 2)\n"


def question(**over) -> dict:
    q = {"id": "q1", "snapshot": SNAP, "kind": "how_it_works", "question": "How does add work?",
         "expected_facts": ["add returns a + b", "caller calls add"],
         "expected_paths": [{"path": "pkg/m.py", "start": 1, "end": 2, "contains": "a + b"}],
         "reviewed": False}
    q.update(over)
    return q


def write(tmp_path: Path, questions: list[dict]) -> tuple[Path, dict[str, Path]]:
    root = tmp_path / "snap"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "m.py").write_text(CODE, encoding="utf-8")
    path = tmp_path / "questions.yaml"
    path.write_text(yaml.safe_dump({"version": 1, "questions": questions}), encoding="utf-8")
    return path, {SNAP: root}


def test_a_good_question_passes_and_counts_as_unreviewed(tmp_path):
    path, roots = write(tmp_path, [question(), question(id="q2", reviewed=True)])
    report = verify.check(path, roots)
    assert report.problems == []
    assert (report.total, report.reviewed, report.unreviewed) == (2, 1, ["q1"])
    assert report.mix[(SNAP, "how_it_works")] == 2


def test_schema_problems_are_reported(tmp_path):
    bad = [
        question(id="dup"), question(id="dup"),
        question(id="kind", kind="trivia"),
        question(id="facts", expected_facts=["only one"]),
        question(id="toomany", expected_facts=["a", "b", "c", "d", "e"]),
        question(id="noq", question="  "),
        question(id="rev", reviewed="yes"),
        question(id="nopaths", expected_paths=[]),
        question(id="range", expected_paths=[{"path": "pkg/m.py", "start": 3, "end": 2}]),
    ]
    missing = question(id="missing")
    del missing["expected_facts"]
    path, roots = write(tmp_path, [*bad, missing])
    problems = "\n".join(verify.check(path, roots).problems)
    for expected in ("Duplicate id 'dup'", "kind: kind 'trivia'", "facts: expected_facts",
                     "toomany: expected_facts", "noq: question is empty", "rev: reviewed",
                     "nopaths: expected_paths must list", "range: expected_paths[1]",
                     "missing: missing expected_facts"):
        assert expected in problems


def test_ranges_are_read_from_disk(tmp_path):
    path, roots = write(tmp_path, [
        question(id="outside", expected_paths=[{"path": "pkg/m.py", "start": 5, "end": 99}]),
        question(id="nofile", expected_paths=[{"path": "pkg/gone.py", "start": 1, "end": 1}]),
        question(id="stale", expected_paths=[{"path": "pkg/m.py", "start": 5, "end": 6,
                                              "contains": "a + b"}]),
        question(id="blank", expected_paths=[{"path": "pkg/m.py", "start": 3, "end": 4}]),
        question(id="escape", expected_paths=[{"path": "../questions.yaml", "start": 1,
                                               "end": 1}]),
        question(id="nosnap", snapshot="github:o/other@2"),
    ])
    problems = "\n".join(verify.check(path, roots).problems)
    assert "outside: pkg/m.py:5-99 is outside the file" in problems
    assert "nofile: pkg/gone.py is not a file" in problems
    assert "stale: pkg/m.py:5-6 doesn't contain 'a + b'" in problems
    assert "blank: pkg/m.py:3-4 is blank" in problems
    assert "escape: ../questions.yaml is not a file" in problems
    assert "nosnap: snapshot github:o/other@2 is not on disk" in problems


def test_main_exits_1_on_a_problem(tmp_path, monkeypatch, capsys):
    path, roots = write(tmp_path, [question(kind="trivia")])
    monkeypatch.setattr(verify, "snapshot_roots", lambda snapshots: roots)
    assert verify.main([str(path)]) == 1
    assert "1 problem(s)" in capsys.readouterr().out


def test_the_label_sheet_shows_facts_and_numbered_code(tmp_path):
    path, roots = write(tmp_path, [question()])
    sheet = label_sheet.render(verify.load(path), roots)
    assert "## q1 · o/r · how it works" in sheet
    assert "1. add returns a + b" in sheet
    assert "1 | def add(a, b):" in sheet and "2 |     return a + b" in sheet
    assert "- [ ] reviewed" in sheet


def test_the_shipped_question_set_is_well_formed():
    """Schema only (the snapshots aren't on CI machines): 45 questions, 15 per repository."""
    questions = verify.load(verify.DEFAULT_QUESTIONS)
    assert len(questions) == 45
    for q in questions:
        assert verify._schema_problems(q) == [], q.get("id")
    per_repo: dict[str, list[str]] = {}
    for q in questions:
        per_repo.setdefault(q["snapshot"], []).append(q["kind"])
    assert len(per_repo) == 3
    for kinds in per_repo.values():
        assert (kinds.count("lookup"), kinds.count("how_it_works"),
                kinds.count("change_impact")) == (5, 6, 4)
