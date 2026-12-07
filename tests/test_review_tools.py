"""Save/resume logic of the interactive review tools, driven with key presses on temp YAML."""

import difflib
from pathlib import Path

import pytest
import yaml

from evaluation.benchmark import review as bench_review
from evaluation.gate_a import review as gate_review
from evaluation.review_tui import ExternalChange, YamlDoc, editor_command, require_terminal

REPO = Path(__file__).resolve().parents[1]

CANDIDATES = '''\
# Gate A cases. Fill in human_label.
version: 1
suggested_counts: {supports: 2, ambiguous: 1}
cases:
  - id: c-1
    repo: o/r
    snapshot: "github:o/r@abc"
    claim: "f returns one."
    evidence:
      path: m.py
      start: 3
      end: 4
      text: |2-
            def f():
                return 1
    suggested_label: supports
    reason: "Line 4 returns 1."
    human_label:
  - id: c-2
    repo: o/r
    snapshot: "github:o/r@abc"
    claim: 'g is "fast".'
    evidence:
      path: m.py
      start: 6
      end: 6
      text: |2-
        def g(): pass
    suggested_label: ambiguous
    reason: "Nothing about speed."
    human_label:
  - id: c-3
    repo: o/r
    snapshot: "github:o/r@abc"
    claim: "h exists."
    evidence:
      path: m.py
      start: 8
      end: 8
      text: |2-
        def h(): pass
    suggested_label: supports
    reason: "Line 8."
    human_label:
'''


def write(tmp_path, text, name="candidates.yaml", crlf=False):
    path = tmp_path / name
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
    return path


def changed_lines(before: str, after: str) -> list[str]:
    return [line for line in difflib.ndiff(before.splitlines(), after.splitlines())
            if line[:1] in "+-"]


def gate_session(path):
    return gate_review.LabelSession(YamlDoc(path))


def press(session, *keys, **kwargs):
    for key in keys:
        if not session.handle(key, **kwargs):
            return False
    return True


# ------------------------------------------------------------------------------- YamlDoc


@pytest.mark.parametrize("crlf", [False, True])
def test_a_label_changes_only_its_own_line(tmp_path, crlf):
    path = write(tmp_path, CANDIDATES, crlf=crlf)
    press(gate_session(path), "1")
    after = path.read_bytes().decode("utf-8")
    assert ("\r\n" in after) == crlf
    assert changed_lines(CANDIDATES, after.replace("\r\n", "\n")) == [
        "-     human_label:", "+     human_label: supports"]


def test_the_real_files_round_trip_unchanged(tmp_path):
    for source in (REPO / "evaluation/gate_a/candidates.yaml",
                   REPO / "evaluation/benchmark/questions.yaml"):
        original = source.read_bytes()
        copy = tmp_path / source.name
        copy.write_bytes(original)
        YamlDoc(copy).save()
        assert copy.read_bytes() == original, source.name


def test_save_refuses_when_the_file_changed_on_disk(tmp_path):
    path = write(tmp_path, CANDIDATES)
    session = gate_session(path)
    path.write_text(CANDIDATES.replace("h exists.", "h is gone."), encoding="utf-8")
    with pytest.raises(ExternalChange):
        session.handle("1")
    assert "h is gone." in path.read_text(encoding="utf-8")  # the outside edit survives


# ------------------------------------------------------------------------------- Gate A


def test_enter_accepts_the_suggestion_and_numbers_pick_a_label(tmp_path):
    path = write(tmp_path, CANDIDATES)
    session = gate_session(path)
    assert session.index == 0
    press(session, "enter", "3")
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    assert [c["human_label"] for c in cases] == ["supports", "related_not_supporting", None]
    assert session.index == 2


def test_quitting_keeps_saved_labels_and_a_rerun_resumes(tmp_path):
    path = write(tmp_path, CANDIDATES)
    assert press(gate_session(path), "2", "q") is False
    session = gate_session(path)
    assert session.index == 1 and session.labelled() == 1
    assert press(session, "enter", "4") is False  # nothing left
    assert session.done
    assert gate_session(path).done


def test_keys_that_are_not_labels_write_nothing(tmp_path):
    path = write(tmp_path, CANDIDATES)
    session = gate_session(path)
    press(session, "x", "", "5", " ", "b", "n")  # n with an empty note
    assert path.read_text(encoding="utf-8") == CANDIDATES
    assert session.index == 0


def test_back_then_relabel_and_enter_keeps_an_existing_label(tmp_path):
    path = write(tmp_path, CANDIDATES)
    session = gate_session(path)
    press(session, "2", "b")
    assert session.index == 0 and session.case["human_label"] == "not_supported"
    press(session, "enter")  # keeps not_supported, doesn't switch to the suggestion
    assert session.index == 1
    press(session, "b", "1")
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    assert cases[0]["human_label"] == "supports" and cases[1]["human_label"] is None


def test_a_note_is_saved_under_human_label(tmp_path):
    path = write(tmp_path, CANDIDATES)
    session = gate_session(path)
    press(session, "n", ask_note=lambda: "  check the caller  ")
    press(session, "n", ask_note=lambda: "check the caller: it's 'f'")
    text = path.read_text(encoding="utf-8")
    assert changed_lines(CANDIDATES, text) == [
        "+     human_note: \"check the caller: it's 'f'\""]
    assert text.index("human_note") > text.index("human_label")
    assert yaml.safe_load(text)["cases"][0]["human_label"] is None  # a note isn't a label


# ------------------------------------------------------------------------------- benchmark

QUESTIONS = '''\
# Benchmark questions.
version: 1

questions:
  # ---- o/r
  - id: q-1
    snapshot: "github:o/r@abc"
    kind: lookup
    question: "where is f defined"
    expected_facts:
      - "f is a function"
      - "It is in m.py"
    expected_paths:
      - {path: m.py, start: 1, end: 2, contains: "def f"}
    reviewed: false

  - id: q-2
    snapshot: "github:o/r@abc"
    kind: lookup
    question: "where is g defined"
    expected_facts:
      - "g is a function"
      - "It is in m.py"
    expected_paths:
      - {path: m.py, start: 4, end: 4, contains: "def g"}
    reviewed: false

  - id: q-3
    snapshot: "github:o/r@abc"
    kind: lookup
    question: "where is h defined"
    expected_facts:
      - "h is a function"
      - "It is in m.py"
    expected_paths:
      - {path: m.py, start: 6, end: 6, contains: "def h"}
    reviewed: false
'''


@pytest.fixture
def snapshot(tmp_path):
    root = tmp_path / "snap"
    root.mkdir()
    (root / "m.py").write_text("def f():\n    return 1\n\ndef g(): pass\n\ndef h(): pass\n",
                               encoding="utf-8")
    return {"github:o/r@abc": root}


def bench_session(path, roots):
    return bench_review.ReviewSession(YamlDoc(path), roots)


def reviewed(path):
    return [q["reviewed"] for q in yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]]


def test_enter_marks_reviewed_and_skip_writes_nothing(tmp_path, snapshot):
    path = write(tmp_path, QUESTIONS, "questions.yaml")
    session = bench_session(path, snapshot)
    press(session, "s")
    assert path.read_text(encoding="utf-8") == QUESTIONS and session.index == 1
    press(session, "enter")
    assert reviewed(path) == [False, True, False]
    assert changed_lines(QUESTIONS, path.read_text(encoding="utf-8")) == [
        "-     reviewed: false", "+     reviewed: true"]
    assert session.index == 2


def test_benchmark_resumes_at_the_first_unreviewed(tmp_path, snapshot):
    path = write(tmp_path, QUESTIONS, "questions.yaml")
    press(bench_session(path, snapshot), "enter", "q")
    session = bench_session(path, snapshot)
    assert session.index == 1
    assert press(session, "enter", "enter") is False and session.done
    assert reviewed(path) == [True, True, True]


def test_skip_on_the_last_one_stays_put(tmp_path, snapshot):
    path = write(tmp_path, QUESTIONS, "questions.yaml")
    session = bench_session(path, snapshot)
    press(session, "enter", "enter", "s")
    assert session.index == 2 and "only question" in session.message


def test_edit_rereads_and_revalidates(tmp_path, snapshot):
    path = write(tmp_path, QUESTIONS.replace('contains: "def f"', 'contains: "def zz"'),
                 "questions.yaml")
    session = bench_session(path, snapshot)
    assert session.problems_for("q-1")
    press(session, "enter")  # refused: verify reports a stale range
    assert reviewed(path) == [False, False, False] and session.index == 0

    seen = {}

    def fix(p, line):
        seen["line"] = line
        p.write_text(p.read_text(encoding="utf-8").replace("def zz", "def f"), encoding="utf-8")

    press(session, "e", editor=fix)
    assert seen["line"] == 6  # the `- id: q-1` line
    assert not session.problems_for("q-1") and session.index == 0
    press(session, "enter")
    assert reviewed(path) == [True, False, False]


def test_a_broken_edit_blocks_everything_but_edit_and_quit(tmp_path, snapshot):
    path = write(tmp_path, QUESTIONS, "questions.yaml")
    session = bench_session(path, snapshot)
    press(session, "e", editor=lambda p, line: p.write_text("questions: [\n", encoding="utf-8"))
    assert session.broken
    press(session, "enter", "s", "b")
    assert path.read_text(encoding="utf-8") == "questions: [\n"
    press(session, "e", editor=lambda p, line: p.write_text(QUESTIONS, encoding="utf-8"))
    assert not session.broken
    press(session, "enter")
    assert reviewed(path) == [True, False, False]


def test_code_block_highlights_with_context(snapshot):
    code, first, error = bench_review._code_block(snapshot["github:o/r@abc"],
                                                  {"path": "m.py", "start": 4, "end": 4})
    assert error is None and first == 1 and code.splitlines()[3] == "def g(): pass"
    _, _, error = bench_review._code_block(None, {"path": "m.py", "start": 1, "end": 1})
    assert "not on disk" in error


# ------------------------------------------------------------------------------- terminal guard


def test_refuses_in_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")
    with pytest.raises(SystemExit, match="CI"):
        require_terminal("tool")
    with pytest.raises(SystemExit):
        gate_review.main([])
    with pytest.raises(SystemExit):
        bench_review.main([])


def test_refuses_without_a_terminal(monkeypatch):
    for name in ("CI", "GITHUB_ACTIONS", "BUILD_NUMBER", "TF_BUILD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit, match="terminal"):
        require_terminal("tool")


def test_editor_falls_back_from_editor_to_code_to_notepad(monkeypatch, tmp_path):
    target = tmp_path / "q.yaml"
    monkeypatch.setenv("EDITOR", "vim -n")
    assert editor_command(target, 7) == ["vim", "-n", str(target)]
    monkeypatch.delenv("EDITOR")
    monkeypatch.setattr("shutil.which", lambda name: "/bin/code")
    assert editor_command(target, 7) == ["/bin/code", "--wait", "--goto", f"{target}:7"]
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert editor_command(target, 7) == ["notepad", str(target)]
