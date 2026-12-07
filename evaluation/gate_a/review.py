"""Label the Gate A cases one screen at a time.

    python -m evaluation.gate_a.review [path/to/candidates.yaml]

Shows each case without a human_label: the claim, the evidence code with line numbers, and the
suggested label with its reason. Keys:

    Enter  accept the suggested label (on a case already labelled: keep its label, move on)
    1-4    supports, not_supported, related_not_supporting, ambiguous
    n      add a short note (human_note)
    b      back one case
    q      quit

Every label is saved to candidates.yaml as soon as you press its key, so quitting never loses
work and the next run starts at the first case still unlabelled. Only human_label and human_note
are written; the rest of the file stays exactly as it is. A label is only ever written for a key
you pressed. Refuses to run in CI or without a terminal.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from evaluation.gate_a.metrics import LABELS
from evaluation.review_tui import YamlDoc, read_key, require_terminal

DEFAULT_CANDIDATES = Path(__file__).resolve().parent / "candidates.yaml"
LABEL_KEYS = {"1": "supports", "2": "not_supported", "3": "related_not_supporting",
              "4": "ambiguous"}
assert set(LABEL_KEYS.values()) == set(LABELS)


class LabelSession:
    """Which case is on screen, and what each key does to candidates.yaml."""

    def __init__(self, doc: YamlDoc):
        self.doc = doc
        self.cases = doc.data["cases"]
        self.index: int | None = self._next_open(0, include_start=True)
        self.message = ""

    @property
    def done(self) -> bool:
        return self.index is None

    @property
    def case(self):
        return self.cases[self.index]

    def labelled(self) -> int:
        return sum(1 for c in self.cases if c.get("human_label"))

    def _open(self, i: int) -> bool:
        return not self.cases[i].get("human_label")

    def _next_open(self, start: int, include_start: bool = False) -> int | None:
        """The first unlabelled case from start onwards, wrapping round to the top."""
        n, first = len(self.cases), 0 if include_start else 1
        for step in range(first, n + first):
            if self._open((start + step) % n):
                return (start + step) % n
        return None

    def set_label(self, label: str) -> None:
        self.case["human_label"] = label
        self.doc.save()

    def set_note(self, note: str) -> None:
        case = self.case
        if "human_note" in case:
            case["human_note"] = note
        else:
            case.insert(list(case).index("human_label") + 1, "human_note", note)
        self.doc.save()

    def handle(self, key: str, ask_note: Callable[[], str] = lambda: "") -> bool:
        """Act on one key press. False means stop (quit, or nothing left to label)."""
        self.message = ""
        if key == "q":
            return False
        if key == "b":
            self.index = max(0, self.index - 1)
            return True
        if key == "n":
            note = ask_note().strip()
            if note:
                self.set_note(note)
                self.message = "Note saved."
            return True
        if key == "enter":
            if self.case.get("human_label"):
                label = None  # revisiting a labelled case: keep it
            elif self.case.get("suggested_label") in LABELS:
                label = self.case["suggested_label"]
            else:
                self.message = "This case has no suggestion: press 1-4."
                return True
        elif key in LABEL_KEYS:
            label = LABEL_KEYS[key]
        else:
            if key:
                self.message = f"{key!r} does nothing here."
            return True
        if label:
            self.set_label(label)
        self.index = self._next_open(self.index)
        return not self.done


def render(console, session: LabelSession) -> None:
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.text import Text

    case, total = session.case, len(session.cases)
    console.clear()
    console.print(Text.assemble((f"{session.index + 1} / {total}", "bold cyan"),
                                f"   {case['id']}  ·  {case.get('repo', '')}   ",
                                (f"{session.labelled()} labelled", "dim")))
    console.print()
    console.print(Panel(Text(str(case["claim"]), style="bold bright_white"), padding=(1, 2),
                        title="claim", title_align="left"))
    evidence = case["evidence"]
    path = str(evidence["path"])
    console.print(Text(f"{path}:{evidence['start']}-{evidence['end']}", style="bold"))
    code = str(evidence["text"])
    console.print(Syntax(code, Syntax.guess_lexer(path, code), line_numbers=True,
                         start_line=int(evidence["start"]), word_wrap=True,
                         background_color="default"))
    console.print()
    console.print(Text(f"Suggested: {case.get('suggested_label')}", style="dim bold"))
    if case.get("reason"):
        console.print(Text(str(case["reason"]), style="dim"))
    if case.get("human_label"):
        console.print(Text(f"Your label: {case['human_label']}", style="bold green"))
    if case.get("human_note"):
        console.print(Text(f"Your note: {case['human_note']}", style="green"))
    console.print()
    enter = "keep" if case.get("human_label") else "accept"
    console.print(Text(f"Enter {enter}   1 supports   2 not_supported   "
                       "3 related_not_supporting   4 ambiguous   n note   b back   q quit",
                       style="cyan"))
    if session.message:
        console.print(Text(session.message, style="yellow"))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    require_terminal("evaluation.gate_a.review")
    from rich.console import Console

    path = Path(args[0]) if args else DEFAULT_CANDIDATES
    session = LabelSession(YamlDoc(path))
    console = Console()
    while not session.done:
        render(console, session)
        try:
            key = read_key()
        except KeyboardInterrupt:
            break
        if not session.handle(key, ask_note=lambda: console.input("Note: ")):
            break
    console.clear()
    left = len(session.cases) - session.labelled()
    console.print(f"{session.labelled()} of {len(session.cases)} cases labelled"
                  + (f"; {left} to go. Run this again to continue." if left else
                     ". Next: python -m evaluation.gate_a.verify"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
