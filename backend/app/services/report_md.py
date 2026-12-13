"""Print envelopes as markdown, for the print-kit (typst) PDF path.

P2-01 print-kit adoption. ``report_pdf`` renders these envelopes through
ReportLab; this module renders the same envelopes as markdown so
``scripts/print_envelope.py`` can hand them to print-kit and typst.

Why both paths exist, measured rather than assumed (2026-12-13):

``report_pdf`` registers no font — it imports ``TTFont`` and never calls it —
so every string is drawn in Helvetica, which has no Devanagari glyphs. An
envelope carrying ``रोगी नाम`` comes out of the PDF as ``IIII III``: silent
corruption, no error, no warning. typst renders Devanagari and Gujarati
(P0-09 measured it in this fleet), so a Hindi invoice has one working path and
this is it.

The two paths therefore differ in purpose, not in seniority:

* ``report_pdf`` — byte-deterministic archival PDF for English data, no
  external binary, runs inside the API process.
* this module — a PDF for anything carrying an Indian script, or a document a
  human will read. Needs ``node``, print-kit and a ``typst`` binary.

Structure mirrors ``render_envelope_pdf`` section for section, so the same
envelope gives the same order of sections in both outputs: title, generated
stamp, then one section per ``selected_sections`` (clinical) or per
``sections``/``data`` key (ledger), with flat scalars collected under
``Summary`` first.
"""
from __future__ import annotations

import re
from typing import Any

from app.services.report_pdf import ENVELOPE_KINDS, _fmt, _humanize

__all__ = ["envelope_to_markdown"]

_META = "\\`*_[\\]<>|"


_LINE_START = re.compile(r"(?m)^([ \t]*)([#>+\-]|\d+\.)")


def _esc(text: Any) -> str:
    """Escape the characters that would change the markdown structure.

    Inline markers are escaped anywhere; block markers only at the start of a
    line, because a value such as ``# not a heading`` must not become one.
    """
    s = str(text if text is not None else "")
    s = s.replace("\\", "\\\\")
    for ch in _META:
        s = s.replace(ch, "\\" + ch)
    s = s.replace("\r\n", "\n").replace("\r", "\n").strip()
    return _LINE_START.sub(r"\1\\\2", s)


def _cell(value: Any) -> str:
    """One table cell: a pipe or a newline would break the row."""
    return str(_fmt(value)).replace("\n", " ").replace("|", "\\|").strip()


def _scalar_block(value: Any) -> list[str]:
    """A dict of scalars as a two-column table; anything else as markdown."""
    out: list[str] = []
    if isinstance(value, dict):
        scalars = {k: v for k, v in value.items() if not isinstance(v, (dict, list))}
        nested = {k: v for k, v in value.items() if isinstance(v, (dict, list))}
        if scalars:
            rows = ["| Field | Value |", "| --- | --- |"]
            rows += [f"| {_esc(_humanize(str(k)))} | {_cell(v)} |" for k, v in scalars.items()]
            out.append("\n".join(rows))
        for k, v in nested.items():
            out.append(f"### {_esc(_humanize(str(k)))}")
            out.extend(_scalar_block(v))
        if not scalars and not nested:
            out.append("*Empty.*")
        return out
    if isinstance(value, list):
        if not value:
            return ["*Empty.*"]
        if all(not isinstance(v, (dict, list)) for v in value):
            return ["\n".join(f"- {_esc(_fmt(v))}" for v in value)]
        if all(isinstance(v, dict) for v in value):
            # A list of records: one table, columns in first-seen order.
            cols: list[str] = []
            for row in value:
                for k in row:
                    if k not in cols:
                        cols.append(str(k))
            lines = ["| " + " | ".join(_esc(_humanize(c)) for c in cols) + " |",
                     "| " + " | ".join("---" for _ in cols) + " |"]
            for row in value:
                lines.append("| " + " | ".join(_cell(row.get(c, "")) for c in cols) + " |")
            return ["\n".join(lines)]
        return [_esc(_fmt(v)) for v in value]
    return [_esc(_fmt(value))]


def _sections(envelope: dict) -> list[tuple[str, Any]]:
    """The same section list ``render_envelope_pdf`` builds, in the same order."""
    report_type = envelope.get("report_type")
    sections: list[tuple[str, Any]] = []
    if report_type == "clinical_print":
        report = envelope.get("report") or {}
        data = report.get("data") or {}
        order = envelope.get("selected_sections") or list(data.keys())
        sections = [(s, data.get(s)) for s in order]
    else:
        data = envelope.get("data") or {}
        order = envelope.get("sections") or list(data.keys())
        scalars = {k: v for k, v in data.items() if not isinstance(v, (dict, list))}
        if scalars:
            sections.append(("Summary", scalars))
        sections.extend((s, data.get(s)) for s in order if s in data)
    if not sections:
        sections.append(("Content", {}))
    return sections


def envelope_to_markdown(envelope: dict) -> str:
    """One print envelope as markdown. Raises on the same input the PDF path does."""
    if not isinstance(envelope, dict):
        raise TypeError("envelope must be a dict")
    report_type = envelope.get("report_type")
    if not report_type:
        raise ValueError("envelope is missing report_type")
    if report_type not in ENVELOPE_KINDS:
        raise ValueError(f"unknown report_type: {report_type!r}")

    title = envelope.get("title") or ENVELOPE_KINDS[report_type]
    generated_at = _fmt(envelope.get("generated_at"))  # "-" when absent, as the PDF path does

    parts = [
        f"# {_esc(title)}",
        # print-kit's emphasis is *…*, not _…_: an underscore prints literally.
        f"*HHMS · {_esc(ENVELOPE_KINDS[report_type])} · generated {_esc(generated_at)}*",
    ]
    for name, payload in _sections(envelope):
        parts.append(f"## {_esc(_humanize(str(name)))}")
        parts.extend(_scalar_block(payload))
    return "\n\n".join(parts) + "\n"
