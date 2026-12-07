"""Shared pieces of the interactive review tools (gate_a.review and benchmark.review).

- YamlDoc edits a YAML file in place with ruamel.yaml and writes back only the lines that
  changed: comments, key order, quoting and block-scalar headers stay exactly as they were.
- require_terminal() refuses to run in CI or without a terminal.
- read_key() reads one key press without waiting for Enter.
- open_in_editor() opens a file in $EDITOR, falling back to `code --wait`, then notepad.
"""

from __future__ import annotations

import difflib
import io
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from ruamel.yaml import YAML

CI_VARIABLES = ("CI", "GITHUB_ACTIONS", "BUILD_NUMBER", "TF_BUILD")


class ExternalChange(Exception):
    """The file changed on disk since it was loaded, so saving would overwrite someone's edit."""


class Unformattable(Exception):
    """ruamel can't round-trip the file line for line, so an edit could reformat it."""


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 4096  # never re-wrap long strings
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _dump(data) -> str:
    buffer = io.StringIO()
    _yaml().dump(data, buffer)
    return buffer.getvalue()


def merge_lines(original: str, baseline: str, edited: str) -> str:
    """Apply the change from baseline to edited onto original.

    baseline is ruamel's dump of the unchanged file and matches original line for line, apart from
    cosmetic differences (ruamel drops a redundant `|2-` indicator, for instance). Unchanged lines
    are copied from original, so those differences never reach the file.
    """
    old, base, new = (t.splitlines(keepends=True) for t in (original, baseline, edited))
    if len(old) != len(base):
        raise Unformattable("the file doesn't round-trip line for line")
    out: list[str] = []
    matcher = difflib.SequenceMatcher(None, base, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        out += old[i1:i2] if tag == "equal" else new[j1:j2]
    return "".join(out)


class YamlDoc:
    """A YAML file loaded for editing. Change `data`, then call save()."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.reload()

    def reload(self) -> None:
        raw = self.path.read_bytes().decode("utf-8")
        text = raw.replace("\r\n", "\n")
        data = _yaml().load(text)
        baseline = _dump(_yaml().load(text))
        if len(baseline.splitlines()) != len(text.splitlines()):
            raise Unformattable(f"{self.path} can't be edited without reformatting it")
        self._raw, self._text, self._baseline = raw, text, baseline
        self.newline = "\r\n" if "\r\n" in raw else "\n"
        self.data = data

    def save(self) -> None:
        if self.path.read_bytes().decode("utf-8") != self._raw:
            raise ExternalChange(f"{self.path} changed on disk since it was loaded; "
                                 "nothing was saved. Run the tool again to pick up the change.")
        edited = _dump(self.data)
        text = merge_lines(self._text, self._baseline, edited)
        if yaml.safe_load(text) != yaml.safe_load(edited):  # belt and braces
            raise Unformattable("merging the edit into the file changed its meaning; not saved")
        raw = text.replace("\n", self.newline) if self.newline != "\n" else text
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(raw.encode("utf-8"))
        os.replace(tmp, self.path)
        self._raw, self._text, self._baseline = raw, text, edited


def require_terminal(tool: str) -> None:
    """Exit unless a person is at a terminal: never in CI, never with stdin or stdout redirected."""
    if any(os.environ.get(name, "").strip() not in ("", "0", "false") for name in CI_VARIABLES):
        raise SystemExit(f"{tool} is interactive and doesn't run in CI.")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit(f"{tool} is interactive: run it in a terminal.")


def read_key() -> str:
    """One key press: 'enter', or the character typed, lower-cased. Ctrl+C raises."""
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):  # arrows and function keys come as two codes
            msvcrt.getwch()
            return ""
    else:
        import termios
        import tty

        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch in ("\r", "\n"):
        return "enter"
    return ch.lower()


def editor_command(path: Path, line: int | None = None) -> list[str]:
    """$EDITOR, else `code --wait` (at the line), else notepad."""
    editor = os.environ.get("EDITOR", "").strip()
    if editor:
        return [*shlex.split(editor, posix=os.name != "nt"), str(path)]
    code = shutil.which("code")
    if code:
        target = f"{path}:{line}" if line else str(path)
        return [code, "--wait", "--goto", target]
    return ["notepad", str(path)]


def open_in_editor(path: Path, line: int | None = None) -> None:
    """Open the file and wait until the editor closes."""
    command = editor_command(path, line)
    try:
        subprocess.run(command, check=False)
    except OSError as exc:
        raise RuntimeError(f"Couldn't start {command[0]}: {exc}. Set EDITOR.") from exc
