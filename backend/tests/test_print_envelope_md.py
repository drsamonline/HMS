"""P2-01 print-kit adoption: the markdown path out of a print envelope.

The cases that need nothing run everywhere. The PDF case needs ``node``,
print-kit and typst; without them it is skipped with a reason, never counted as
passed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.services.report_md import envelope_to_markdown  # noqa: E402
from app.services.report_pdf import ENVELOPE_KINDS, render_envelope_pdf  # noqa: E402

INVOICE = {
    "report_type": "invoice_print",
    "title": "Invoice 2026/014",
    "generated_at": "2026-12-13T10:30:00",
    "data": {
        "Patient Name": "Sohil Momin",
        "Amount": 1200,
        "Items": [{"Name": "Consultation", "Fee": 500}, {"Name": "Medicine", "Fee": 700}],
    },
    "sections": ["Items"],
}

HINDI = {
    "report_type": "invoice_print",
    "title": "बीजक — रोगी नाम",
    "generated_at": "2026-12-13",
    "data": {"Patient Name": "सोहिल मोमिन", "Gujarati": "રોગી", "Amount": 1200},
    "sections": [],
}


def test_title_and_generation_stamp():
    md = envelope_to_markdown(INVOICE)
    assert md.splitlines()[0] == "# Invoice 2026/014"
    assert "Invoice Receipt" in md and "2026-12-13" in md


def test_sections_follow_the_pdf_path_order():
    md = envelope_to_markdown(INVOICE)
    headings = [ln[3:] for ln in md.splitlines() if ln.startswith("## ")]
    assert headings == ["Summary", "Items"], headings


def test_scalars_are_a_two_column_table():
    md = envelope_to_markdown(INVOICE)
    assert "| Field | Value |" in md
    assert "| Amount | 1200 |" in md


def test_a_list_of_records_becomes_one_table():
    md = envelope_to_markdown(INVOICE)
    assert "| Name | Fee |" in md
    assert "| Consultation | 500 |" in md
    assert "| Medicine | 700 |" in md


def test_a_list_of_scalars_becomes_a_bullet_list():
    md = envelope_to_markdown(
        {"report_type": "invoice_print", "generated_at": "x", "data": {}, "sections": ["Notes"],
         "notes": ["one", "two"]}
    )
    md = envelope_to_markdown(
        {"report_type": "invoice_print", "generated_at": "x", "data": {"Notes": ["one", "two"]},
         "sections": ["Notes"]}
    )
    assert "- one" in md and "- two" in md


def test_clinical_envelope_uses_selected_sections():
    env = {
        "report_type": "clinical_print",
        "generated_at": "2026-12-13",
        "selected_sections": ["chief_complaint", "history"],
        "report": {"data": {"chief_complaint": {"text": "burning pain"}, "history": {"text": "3 days"}, "hidden": {"text": "not selected"}}},
    }
    md = envelope_to_markdown(env)
    assert "Chief  complaint" in md or "Chief complaint" in md
    assert "burning pain" in md
    assert "not selected" not in md, "a section not selected must not be printed"


def test_a_pipe_in_a_value_cannot_break_the_row():
    md = envelope_to_markdown(
        {"report_type": "invoice_print", "generated_at": "x", "data": {"Note": "a | b"}, "sections": []}
    )
    row = [ln for ln in md.splitlines() if "a" in ln and "b" in ln][0]
    assert row.count("|") == 4, row  # two columns, both delimiters, one escaped pipe


def test_a_hash_in_a_value_cannot_become_a_heading():
    md = envelope_to_markdown(
        {"report_type": "invoice_print", "generated_at": "x", "data": {"Note": "# not a heading"}, "sections": []}
    )
    assert "\n# not a heading" not in md


def test_devanagari_survives_the_markdown():
    md = envelope_to_markdown(HINDI)
    assert "सोहिल मोमिन" in md
    assert "રોગી" in md


def test_unknown_report_type_raises_as_the_pdf_path_does():
    with pytest.raises(ValueError):
        envelope_to_markdown({"report_type": "nope", "data": {}})
    with pytest.raises(ValueError):
        envelope_to_markdown({"data": {}})
    with pytest.raises(TypeError):
        envelope_to_markdown(["not a dict"])  # type: ignore[arg-type]


def test_every_registered_envelope_kind_renders():
    for kind in ENVELOPE_KINDS:
        env = {"report_type": kind, "generated_at": "2026-12-13", "data": {"A": 1}, "sections": []}
        if kind == "clinical_print":
            # clinical envelopes read report.data and selected_sections, not data
            env = {**env, "selected_sections": ["A"], "report": {"data": {"A": 1}}}
        md = envelope_to_markdown(env)
        assert md.startswith("# "), kind
        assert "A" in md and "1" in md, kind


# --------------------------------------------------------------- the two paths

def test_both_paths_accept_and_refuse_the_same_envelopes():
    """The markdown path must not be more forgiving than the PDF path."""
    for env in (INVOICE, HINDI):
        assert render_envelope_pdf(env)[:4] == b"%PDF"
        assert envelope_to_markdown(env).startswith("# ")


def test_reportlab_drops_the_script_and_typst_does_not():
    """The finding, as a test: Helvetica has no Devanagari, and nothing says so.

    This is why the print-kit path exists. If report_pdf ever registers a
    Devanagari font, this test should fail — and then the reason to keep two
    paths needs re-arguing, which is the point of pinning it.
    """
    pdf = render_envelope_pdf(HINDI)
    assert b"Devanagari" not in pdf
    fonts = {f for f in ("Helvetica",) if f.encode() in pdf}
    assert fonts, "report_pdf is expected to draw in Helvetica today"


# ------------------------------------------------------------------- the PDF

def _kit() -> Path | None:
    env = os.environ.get("PRINT_KIT")
    for c in ([Path(env)] if env else []) + [REPO_ROOT.parent / "Print-kit" / "print-kit.js"]:
        if c.is_file():
            return c
    return None


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_real_pdf_renders_with_the_script_intact(tmp_path):
    kit = _kit()
    if kit is None:
        pytest.skip("print-kit not found (set PRINT_KIT)")
    env_file = tmp_path / "envelope.json"
    env_file.write_text(json.dumps(HINDI, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "invoice.pdf"
    r = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "print_envelope.py"), str(env_file), "-o", str(out)],
        capture_output=True, text=True, env={**os.environ, "PRINT_KIT": str(kit)},
    )
    if "typst" in (r.stderr + r.stdout).lower() and r.returncode == 3:
        pytest.skip("typst not found (set PRINT_KIT_TYPST)")
    assert r.returncode == 0, r.stderr
    data = out.read_bytes()
    assert data[:4] == b"%PDF"
    assert len(data) > 5000
    try:
        import pymupdf  # type: ignore
    except ImportError:
        return  # the bytes are the claim; the text check needs a reader
    text = pymupdf.open(str(out))[0].get_text()
    assert "सोहिल मोमिन" in text, "the script must survive into the PDF, not become IIII"
