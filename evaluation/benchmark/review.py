"""Review the benchmark questions one screen at a time.

    python -m evaluation.benchmark.review [path/to/questions.yaml]

Shows each question not yet reviewed: the question, its expected facts, and for each expected
path the real code read from the snapshot, with the range highlighted. Keys:

    Enter  mark it reviewed: true (on one already reviewed: move on)
    e      open questions.yaml at this question in $EDITOR (else `code --wait`, else notepad);
           when the editor closes the file is re-read and checked again
    s      skip it for now
    b      back one question
    q      quit

Saved after every question, so quitting never loses work and the next run starts at the first
question still unreviewed. Only `reviewed` is written; the rest of the file stays exactly as it
is. A question is only marked for a key you pressed, and never while verify reports a problem
with it. Refuses to run in CI or without a terminal.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from evaluation.benchmark.verify import DEFAULT_QUESTIONS, check
from evaluation.gate_a.verify import SnippetError, read_span, snapshot_roots
from evaluation.review_tui import YamlDoc, open_in_editor, read_key, require_terminal

CONTEXT_LINES = 3
MAX_RANGE_LINES = 40


class ReviewSession:
    """Which question is on screen, and what each key does to questions.yaml."""

    def __init__(self, doc: YamlDoc, roots: dict[str, Path]):
        self.doc = doc
        self.roots = roots
        self.message = ""
        self.broken = ""  # set while the file on disk can't be read after an edit
        self.problems: list[str] = []
        self._validate()
        self.index: int | None = self._next_open(0, include_start=True)

    @property
    def questions(self):
        return self.doc.data["questions"]

    @property
    def done(self) -> bool:
        return self.index is None

    @property
    def question(self):
        return self.questions[self.index]

    def reviewed(self) -> int:
        return sum(1 for q in self.questions if q.get("reviewed") is True)

    def problems_for(self, qid: str) -> list[str]:
        return [p for p in self.problems if p.startswith(f"{qid}:")]

    def _validate(self) -> None:
        self.problems = check(self.doc.path, self.roots).problems

    def _open(self, i: int) -> bool:
        return self.questions[i].get("reviewed") is not True

    def _next_open(self, start: int, include_start: bool = False) -> int | None:
        """The first unreviewed question from start onwards, wrapping round to the top."""
        n, first = len(self.questions), 0 if include_start else 1
        for step in range(first, n + first):
            if self._open((start + step) % n):
                return (start + step) % n
        return None

    def edit(self, editor: Callable[[Path, int], None]) -> None:
        qid = self.question.get("id")
        line = self.question.lc.line + 1
        try:
            editor(self.doc.path, line)
        except RuntimeError as exc:
            self.message = str(exc)
            return
        try:
            self.doc.reload()
        except Exception as exc:  # a YAML error, most likely
            self.broken = f"Can't read {self.doc.path.name} after the edit: {exc}"
            return
        self.broken = ""
        self._validate()
        ids = [q.get("id") for q in self.questions]
        if qid in ids:
            self.index = ids.index(qid)
        else:
            self.index = min(self.index, len(self.questions) - 1) if self.questions else None
        mine = self.problems_for(self.question.get("id")) if not self.done else []
        self.message = (f"Re-read the file: {len(mine)} problem(s) with this question."
                        if mine else "Re-read the file: this question checks out.")

    def handle(self, key: str, editor: Callable[[Path, int], None] = open_in_editor) -> bool:
        """Act on one key press. False means stop (quit, or nothing left to review)."""
        self.message = ""
        if key == "q":
            return False
        if key == "e":
            self.edit(editor)
            return not self.done
        if self.broken:
            self.message = "Fix the file first: press e to edit it again, or q to quit."
            return True
        if key == "b":
            self.index = max(0, self.index - 1)
            return True
        if key == "s":
            nxt = self._next_open(self.index)
            if nxt is None or nxt == self.index:
                self.message = "That's the only question left to review."
            else:
                self.index = nxt
            return True
        if key == "enter":
            q = self.question
            if q.get("reviewed") is not True:
                if self.problems_for(q.get("id")):
                    self.message = "verify reports a problem with this question: press e to fix it."
                    return True
                q["reviewed"] = True
                self.doc.save()
            self.index = self._next_open(self.index)
            return not self.done
        if key:
            self.message = f"{key!r} does nothing here."
        return True


def _code_block(root: Path | None, span) -> tuple[str, int, str | None]:
    """(code, first line number, error) around the span, with a few lines of context."""
    if root is None:
        return "", 0, "snapshot not on disk (analyse that repository first)"
    start, end = int(span["start"]), int(span["end"])
    shown_end = min(end, start + MAX_RANGE_LINES - 1)
    lo = max(1, start - CONTEXT_LINES)
    try:
        read_span(root, span["path"], start, end)  # the range itself must be readable
    except SnippetError as exc:
        return "", 0, str(exc)
    for hi in range(shown_end + CONTEXT_LINES, shown_end - 1, -1):
        try:
            return read_span(root, span["path"], lo, hi), lo, None
        except SnippetError:
            continue
    return "", 0, "couldn't read the range"


def render(console, session: ReviewSession) -> None:
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.text import Text

    console.clear()
    if session.broken:
        console.print(Text(session.broken, style="bold red"))
        console.print(Text("e edit again   q quit", style="cyan"))
        return
    q, total = session.question, len(session.questions)
    console.print(Text.assemble((f"{session.index + 1} / {total}", "bold cyan"),
                                f"   {q.get('id')}  ·  {q.get('kind')}  ·  {q.get('snapshot')}   ",
                                (f"{session.reviewed()} reviewed", "dim")))
    console.print()
    console.print(Panel(Text(str(q.get("question")), style="bold bright_white"), padding=(1, 2),
                        title="question", title_align="left"))
    console.print(Text("Expected facts", style="bold"))
    for n, fact in enumerate(q.get("expected_facts") or [], 1):
        console.print(f"  {n}. {fact}")
    console.print()
    root = session.roots.get(q.get("snapshot"))
    for span in q.get("expected_paths") or []:
        path = str(span.get("path"))
        start, end = int(span.get("start", 0)), int(span.get("end", 0))
        header = Text(f"{path}:{start}-{end}", style="bold")
        if span.get("contains"):
            header.append(f"   contains {span['contains']!r}", style="dim")
        console.print(header)
        code, first, error = _code_block(root, span)
        if error:
            console.print(Text(f"  ({error})", style="red"))
        else:
            console.print(Syntax(code, Syntax.guess_lexer(path, code), line_numbers=True,
                                 start_line=first, highlight_lines=set(range(start, end + 1)),
                                 word_wrap=True, background_color="default"))
            if end - start + 1 > MAX_RANGE_LINES:
                console.print(Text(f"  … {end - start + 1 - MAX_RANGE_LINES} more lines to {end}",
                                   style="dim"))
        console.print()
    mine = session.problems_for(q.get("id"))
    for problem in mine:
        console.print(Text(f"! {problem}", style="bold red"))
    if q.get("reviewed") is True:
        console.print(Text("Reviewed.", style="bold green"))
    enter = "next" if q.get("reviewed") is True else "mark reviewed"
    console.print(Text(f"Enter {enter}   e edit   s skip   b back   q quit", style="cyan"))
    if session.message:
        console.print(Text(session.message, style="yellow"))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    require_terminal("evaluation.benchmark.review")
    from rich.console import Console

    path = Path(args[0]) if args else DEFAULT_QUESTIONS
    doc = YamlDoc(path)
    snapshots = sorted({str(q["snapshot"]) for q in doc.data["questions"] if q.get("snapshot")})
    session = ReviewSession(doc, snapshot_roots(snapshots))
    console = Console()
    while not session.done:
        render(console, session)
        try:
            key = read_key()
        except KeyboardInterrupt:
            break
        if not session.handle(key):
            break
    console.clear()
    left = len(session.questions) - session.reviewed()
    console.print(f"{session.reviewed()} of {len(session.questions)} questions reviewed"
                  + (f"; {left} to go. Run this again to continue." if left else
                     ". Next: python -m evaluation.benchmark.verify"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
