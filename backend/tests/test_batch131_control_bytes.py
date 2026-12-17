"""Batch 131 - the MRD screen's empty state is words, not a control byte.

`frontend/js/mrd.js` shipped with two literal C0 bytes where an empty-state class and
its sentence belonged: a patient with no medical documents and a patient file with no
archive rows both rendered `<div class="\\x01">\\x02</div>` - no class, no words, an
empty state that states nothing.

The bytes are fixed here. What makes the fix hold is the gate: `scripts/check_source_text.py`
fails a build that carries a C0 control character in shipped source, and this suite
proves the gate fails on the exact bytes that shipped (a check that has never failed is
not a check, D-097).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "scripts" / "check_source_text.py"
MRD = ROOT / "frontend" / "js" / "mrd.js"

# The two bytes that shipped, in the markup they shipped in.
SHIPPED_DEFECT = b'<div class="\x01">\x02</div>'


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHECKER), *args], capture_output=True, text=True, cwd=ROOT
    )


# ------------------------------------------------------------------ the fix itself
def test_the_mrd_module_carries_no_control_characters() -> None:
    data = MRD.read_bytes()
    offenders = [b for b in data if b < 0x20 and b not in (0x09, 0x0A, 0x0D)]
    assert not offenders, f"control characters in mrd.js: {[hex(b) for b in offenders]}"


def test_the_shipped_defect_is_gone() -> None:
    assert SHIPPED_DEFECT not in MRD.read_bytes()


def test_both_empty_states_say_what_is_missing() -> None:
    text = MRD.read_text(encoding="utf-8")
    assert '<div class="empty-state">No medical documents.</div>' in text
    assert '<div class="empty-state">No archive records.</div>' in text


def test_every_empty_state_carries_a_class_and_words() -> None:
    """The rule, not the two instances: an empty state is styled and it speaks."""

    text = MRD.read_text(encoding="utf-8")
    states = re.findall(r'<div class="([^"]*)">([^<]*)</div>`', text)
    empty_states = [(cls, words) for cls, words in states if "empty-state" in cls]
    assert len(empty_states) == 3, f"expected three empty states, found {len(empty_states)}"
    for cls, words in empty_states:
        assert cls == "empty-state", f"unexpected empty-state class: {cls!r}"
        assert words.strip(), "an empty state with no words tells the clerk nothing"
        assert all(ord(ch) >= 0x20 for ch in words), f"control character in {words!r}"


def test_the_module_still_parses() -> None:
    result = subprocess.run(
        ["node", "--check", str(MRD)], capture_output=True, text=True, cwd=ROOT
    )
    assert result.returncode == 0, result.stdout + result.stderr


# ------------------------------------------------------------------ the gate
def test_the_gate_passes_on_this_repository() -> None:
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "clean" in result.stdout


def test_the_gate_fails_on_the_bytes_that_shipped(tmp_path) -> None:
    """Plant the exact defect in a copy of the tree and the gate must name it."""

    target = tmp_path / "frontend" / "js"
    target.mkdir(parents=True)
    (target / "mrd.js").write_bytes(b"const x=`" + SHIPPED_DEFECT + b"`;")
    result = _run("--root", str(tmp_path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "mrd.js:1:22: 0x01" in result.stdout
    assert "0x02" in result.stdout


def test_the_gate_fails_on_any_c0_byte_not_on_text(tmp_path) -> None:
    target = tmp_path / "backend" / "app"
    target.mkdir(parents=True)
    (target / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (target / "bad.py").write_bytes(b"x = '\x1b[31m'\n")
    result = _run("--root", str(tmp_path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "bad.py:1:6: 0x1b" in result.stdout
    assert "ok.py" not in result.stdout


def test_the_gate_ignores_binaries_and_tabs(tmp_path) -> None:
    target = tmp_path / "frontend"
    target.mkdir(parents=True)
    (target / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02")
    (target / "ok.js").write_bytes(b"const x = '\t';\r\n")
    result = _run("--root", str(target))
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_gate_refuses_a_tree_it_cannot_read(tmp_path) -> None:
    result = _run("--root", str(tmp_path / "does-not-exist"))
    assert result.returncode == 2
    assert "cannot scan" in result.stderr
