"""Gate tests for batch B129: the screen shows the two halves the API already carried.

B128 gave every infection rate a `parts` report and proved the API carried it. The row
said what was still wrong, in its own words: "the dashboard does not render `parts`
yet - the API carries it and no screen shows it, so the same `0.0` still reads as a rate
on the page."

The rules this batch exists to hold:

* **The halves are on the screen, not only in the payload.** A rate card renders
  "2 cases ÷ 1,240 ventilator-days" beside the quotient it came from.
* **A missing exposure is a sentence, not a zero.** `null` exposure ("the census was
  never kept") and `0` exposure ("nobody was on the device") are two different
  sentences, because they are two different problems - and neither is "no data",
  which is what the screen said before this batch.
* **The wording is a module with no DOM and no imports**, so it is proven by running
  it rather than by reading it. The behaviour tests below execute the real file.
* **Nothing else grows a `parts` line.** An indicator without halves renders exactly
  the card it rendered before.

WHY THE BEHAVIOUR TESTS SHELL OUT TO NODE. This repository's suite is pytest and the
screen is JavaScript, so the honest way to test the wording is to run it. The file is
copied to a `.mjs` so node reads it as a module (there is no `package.json` in
`frontend/`, so a `.js` copy would be parsed as CommonJS). When node is absent the
behaviour tests SKIP with that reason and the structural tests still hold; they ran
here, which is what makes them proof.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FORMAT = ROOT / "frontend" / "js" / "ui" / "indicator-format.js"
DASHBOARD = ROOT / "frontend" / "js" / "ui" / "indicator-dashboard.js"
CSS = ROOT / "frontend" / "css" / "ui.css"

NODE = shutil.which("node")


# ------------------------------------------------------------------ the module itself
def test_the_wording_is_its_own_module() -> None:
    assert FORMAT.is_file()


def test_the_wording_module_has_no_dom_and_no_imports() -> None:
    source = FORMAT.read_text(encoding="utf-8")
    for forbidden in ("document.", "window.", "localStorage", "fetch("):
        assert forbidden not in source, f"the formatter reached for {forbidden}"
    assert "\nimport " not in source, "the formatter must stay importable on its own"


def test_the_dashboard_asks_the_formatter_rather_than_wording_it_itself() -> None:
    source = DASHBOARD.read_text(encoding="utf-8")
    assert 'from "./indicator-format.js"' in source
    assert "partsSentence(" in source
    assert "noValueLabel(" in source


def test_a_rate_card_renders_its_parts() -> None:
    source = DASHBOARD.read_text(encoding="utf-8")
    card = source.split("function card(row, series)", 1)[1].split("/**", 1)[0]
    assert "ind-parts" in card, "the card must carry a parts line"
    assert "partsSentence(row.parts)" in card
    assert "escapeHtml(partsSentence(row.parts))" in card, "the sentence is user-visible text"


def test_the_parts_line_has_a_style() -> None:
    assert ".ind-parts" in CSS.read_text(encoding="utf-8")


# ------------------------------------------------------------------ what it says
def _run(rows: list[dict]) -> dict:
    """Copy the module to a .mjs and execute it in node, returning its answers."""
    if NODE is None:
        pytest.skip("node is not installed here, so the wording cannot be run")

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(FORMAT, work / "indicator-format.mjs")
        (work / "driver.mjs").write_text(
            "import { partsSentence, noValueLabel } from './indicator-format.mjs';\n"
            "const rows = JSON.parse(process.argv[2]);\n"
            "console.log(JSON.stringify(rows.map((row) => ({\n"
            "  sentence: partsSentence(row.parts),\n"
            "  label: noValueLabel(row),\n"
            "}))));\n",
            encoding="utf-8",
        )
        done = subprocess.run(  # noqa: S603 - a fixed argv, no shell
            [NODE, "driver.mjs", json.dumps(rows)],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)


def test_a_rate_with_both_halves_says_both_halves() -> None:
    out = _run(
        [
            {
                "available": True,
                "value": 2.0,
                "parts": {
                    "cases": 2,
                    "exposure": 1240,
                    "exposure_name": "ventilator_days",
                    "per": 1000,
                },
            }
        ]
    )
    assert out[0]["sentence"] == "2 cases ÷ 1,240 ventilator-days"


def test_one_case_is_a_case_not_cases() -> None:
    out = _run(
        [
            {
                "available": True,
                "value": 1.0,
                "parts": {
                    "cases": 1,
                    "exposure": 500,
                    "exposure_name": "procedures",
                    "per": 100,
                },
            }
        ]
    )
    assert out[0]["sentence"] == "1 case ÷ 500 procedures"


def test_an_exposure_that_was_never_kept_is_its_own_sentence() -> None:
    """`null` is not `0`, and neither is "no data"."""
    out = _run(
        [
            {
                "available": False,
                "value": None,
                "parts": {
                    "cases": 3,
                    "exposure": None,
                    "exposure_name": "ventilator_days",
                    "per": 1000,
                },
            }
        ]
    )
    assert out[0]["sentence"] == "3 cases ÷ no ventilator-days recorded"
    assert out[0]["label"] == "no ventilator-days recorded"
    assert out[0]["label"] != "no data"


def test_an_exposure_that_was_kept_and_was_empty_says_so() -> None:
    out = _run(
        [
            {
                "available": False,
                "value": None,
                "parts": {
                    "cases": 0,
                    "exposure": 0,
                    "exposure_name": "catheter_days",
                    "per": 1000,
                },
            }
        ]
    )
    assert out[0]["sentence"] == "0 cases ÷ 0 catheter-days"
    assert out[0]["label"] == "0 catheter-days"


def test_an_indicator_with_no_halves_is_untouched() -> None:
    out = _run(
        [
            {"available": False, "value": None, "parts": None},
            {"available": True, "value": 71.5, "unit": "percent"},
        ]
    )
    assert out[0]["sentence"] == ""
    assert out[0]["label"] == "no data"
    assert out[1]["sentence"] == ""


def test_an_unknown_exposure_name_is_still_readable() -> None:
    out = _run(
        [
            {
                "available": True,
                "value": 1.0,
                "parts": {"cases": 1, "exposure": 10, "exposure_name": "implant_count", "per": 100}
            }
        ]
    )
    assert out[0]["sentence"] == "1 case ÷ 10 implant count"
