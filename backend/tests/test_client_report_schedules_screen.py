"""The scheduled-reports screen: it must match the server, and its rules must run.

Row 5 of WORKLIST.md left one honest step open: *the schedule still has no screen —
``/maintenance/report-schedules`` is API-only, so an admin cannot create a job without
curl.* This file is the proof that the screen is there and that it is the server's
screen rather than a lookalike.

Three kinds of check, and they fail for different reasons:

* **Drift** — the report types and cadences the form offers are written in the module
  (a form has to be usable before its first request), so they are a copy of the server's
  ``ENVELOPE_KINDS`` and ``CADENCES``. A copy that nothing compares is how a new report
  type ships without a way to schedule it.
* **Routing** — every path the screen calls must be a route the server actually serves.
  A plausible-looking URL is a 404 an admin finds, not a test.
* **Behaviour** — ``scheduleDraft()`` is pure, so it is run for real under node. A
  validator that is only checked by reading the source is not checked: the period rules
  mirror the server's, including the exclusive end that makes a same-day period empty.

The run history is the second half of the same screen. The table showed only the LAST
run, so a job that had failed three months running read exactly like a job that failed
once; the API has always served ``GET /{id}/runs`` and the screen never asked. The
screen now asks, and ``summariseRuns()`` is pure, so it is run for real too: the
verdict is pinned to the shape of the list (a lone failure is a one-off, two or more
failures at the tail are a pattern, an earlier failure followed by a success is not).

A failed run recorded an error and nothing an administrator could act on. Each failed
row of the history now carries a Retry, which fires the job again through the same
``/run`` route Run now uses and then says what changed: ``compareRetry()`` is pure and
run for real too — filed, the same reason again, or a different reason.

The history is durable but unbounded in age: a job that has not run for a year still
shows its 50 old rows, every one of them filed, and the verdict counts them as clean.
The panel now says how old the newest run is and whether that is older than its cadence
allows — ``newestRunAge()`` is pure and run for real too, and ``STALE_AFTER_DAYS`` is
compared against the server's cadences so a cadence the server gains cannot go
without a limit.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from app.services.report_pdf import ENVELOPE_KINDS
from app.services.report_scheduler import CADENCES

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "frontend" / "js" / "report_schedules.js"
API = ROOT / "frontend" / "js" / "api.js"
APP = ROOT / "frontend" / "js" / "app.js"


def _module() -> str:
    return MODULE.read_text(encoding="utf-8")


def _js_list(source: str, name: str) -> list[str]:
    """The string items of one ``export const NAME = [...]`` in the module."""

    match = re.search(rf"export const {name} = \[(.*?)\];", source, re.S)
    assert match, f"{name} is not declared in report_schedules.js"
    return re.findall(r'"([^"]+)"', match.group(1))


# --------------------------------------------------------------- the drift checks
def test_the_screen_offers_exactly_the_report_types_the_server_renders() -> None:
    source = _module()
    assert _js_list(source, "ENVELOPE_TYPES") == list(ENVELOPE_KINDS)


def test_every_report_type_has_the_same_label_on_both_sides() -> None:
    source = _module()
    match = re.search(r"export const ENVELOPE_LABELS = \{(.*?)\n\};", source, re.S)
    assert match, "ENVELOPE_LABELS is not declared in report_schedules.js"
    labels = dict(re.findall(r'(\w+):\s*"([^"]*)"', match.group(1)))
    assert labels == ENVELOPE_KINDS


def test_the_screen_offers_exactly_the_cadences_the_scheduler_accepts() -> None:
    assert _js_list(_module(), "CADENCES") == list(CADENCES)


# ------------------------------------------------------------- the routing checks
def test_every_schedule_route_the_screen_calls_is_one_the_server_serves() -> None:
    from app.api.v1.endpoints.report_pdf import schedule_router

    served = {
        (route.path, method)
        for route in schedule_router.routes
        for method in route.methods
    }
    # The screen's own calls, read out of api.js: method + path, job id as {job_id}.
    api = API.read_text(encoding="utf-8")
    calls = set()
    for match in re.finditer(
        r"export async function (\w*ReportSchedule\w*)\([^)]*\)\{(.*?)\}\n", api
    ):
        body = match.group(2)
        method = re.search(r"method:'(\w+)'", body)
        verb = method.group(1) if method else "GET"
        path = re.search(r"request\((`[^`]+`|'[^']+')", body)
        assert path, f"{match.group(1)} calls nothing"
        raw = path.group(1).strip("`'")
        normalized = re.sub(r"\$\{encodeURIComponent\(\w+\)\}", "{job_id}", raw)
        normalized = normalized.replace("{job_id}/artifacts/{job_id}", "{job_id}/artifacts/{name}")
        calls.add((normalized, verb))

    assert calls, "no report-schedule call was found in api.js"
    missing = {call for call in calls if call not in served}
    assert not missing, f"the screen calls routes the server does not serve: {sorted(missing)}"


# --------------------------------------------------------------- the wiring checks
def test_the_reports_screen_opens_the_panel() -> None:
    app = APP.read_text(encoding="utf-8")
    assert 'from"./report_schedules.js"' in app
    assert "await openReportSchedulesPanel(gv)" in app


def test_no_server_value_reaches_markup_without_going_through_the_escaper() -> None:
    """The panel has exactly one markup string, and every hole in it is escaped.

    The shared gate (scripts/check_frontend_escaping.py) reads ``innerHTML`` assigned a
    template literal directly. It does not follow a row template that is mapped and
    joined first — so this module does not build rows that way at all: it builds them
    with ``createElement`` and ``textContent``, where escaping cannot be forgotten.
    This check holds both halves of that: one markup string, every hole escaped, and a
    row builder that never touches ``innerHTML``.
    """

    source = _module()
    shells = re.findall(r"\.innerHTML\s*=\s*`(.*?)`;", source, re.S)
    assert len(shells) == 1, f"expected one markup shell, found {len(shells)}"
    holes = re.findall(r"\$\{([^}]*)\}", shells[0])
    assert holes, "the shell interpolates nothing, so this check would prove nothing"
    for hole in holes:
        assert hole.lstrip().startswith(("esc(", "optionList(")), f"unescaped interpolation: {hole!r}"

    builder = re.search(r"const renderJobs = \(jobs\) => \{(.*?)\n  \};", source, re.S)
    assert builder, "renderJobs is not declared in report_schedules.js"
    assert "innerHTML" not in builder.group(1)
    assert "`" not in builder.group(1)
    assert "textContent" in builder.group(1)


def test_the_panel_is_not_stacked_twice() -> None:
    source = _module()
    assert 'host.querySelector("#rs-panel")?.remove()' in source


def test_the_screen_asks_the_server_for_the_run_history() -> None:
    """The table shows only the last run; the history is one click and one request away.

    ``api.getReportScheduleRuns`` has existed since the API did and nothing called it.
    This holds the call site, the function, and the place it renders into, so a screen
    that stops asking fails here rather than in front of an admin who sees one bad month.
    """
    source = _module()
    assert "api.getReportScheduleRuns(" in source, "the screen never asks for the run history"
    assert 'id="rs-history"' in source, "there is no place for the history to render"
    api = API.read_text(encoding="utf-8")
    assert "export async function getReportScheduleRuns(" in api


def test_the_history_is_built_with_the_dom_and_never_with_markup() -> None:
    """A failure message is server text; it must not be able to become markup."""

    source = _module()
    block = re.search(r"const showHistory = async \(jobId, jobName[^)]*\) => \{(.*?)\n  \};", source, re.S)
    assert block, "showHistory is not declared in report_schedules.js"
    body = block.group(1)
    assert "innerHTML" not in body
    assert "`" not in body
    assert "textContent" in body


def test_a_failed_run_carries_a_retry_that_says_what_changed() -> None:
    """A failed run recorded an error and nothing an admin could act on.

    The history offers a Retry on the failed rows only, it fires the job through the
    route that already exists (``api.fireReportSchedule``), and it compares the run it
    gets back with the failed run it replaces rather than printing the new run alone.
    """

    source = _module()
    assert "export function compareRetry(" in source, "compareRetry is not exported"
    history = re.search(r"const showHistory = async \(jobId, jobName[^)]*\) => \{(.*?)\n  \};", source, re.S)
    assert history, "showHistory is not declared in report_schedules.js"
    body = history.group(1)
    assert "rs-retry" in body, "the run history offers no Retry on a failed run"
    assert 'if (run?.status !== "success") {' in body, "the Retry is not kept to the failed rows"
    assert "actionCell.appendChild(retry)" in body, "the Retry is built and never put in the row"
    handler = re.search(r'historyHost\.addEventListener\("click", async \(event\) => \{(.*?)\n  \}\);', source, re.S)
    assert handler, "no click handler is bound to the history host"
    assert "api.fireReportSchedule(" in handler.group(1), "the Retry does not fire the job"
    assert "compareRetry(" in handler.group(1), "the Retry does not compare with the run it replaces"
    assert "setStatus(verdict.sentence" in handler.group(1), "the Retry does not say what changed"


def test_the_history_says_how_old_the_newest_run_is() -> None:
    """A job silent for a year still shows its 50 old rows, and the verdict calls them clean.

    ``summariseRuns`` counts the runs it was given; it cannot see that the newest of them
    is old. The panel now says the age of the newest run and whether that is older than
    the cadence allows, and the cadence comes from the row the History button was on.
    """

    source = _module()
    assert "export function newestRunAge(" in source, "newestRunAge is not exported"
    history = re.search(r"const showHistory = async \(jobId, jobName(?:, cadence = \"\")?\) => \{(.*?)\n  \};", source, re.S)
    assert history, "showHistory is not declared in report_schedules.js"
    body = history.group(1)
    assert "newestRunAge(runs" in body, "the history never asks how old the newest run is"
    assert "ageLine.textContent = age.sentence" in body, "the age is computed and never shown"
    assert "historyHost.appendChild(ageLine)" in body, "the age line is built and never put on the page"
    jobs = re.search(r'\$\("#rs-jobs"\)\.addEventListener\("click", async \(event\) => \{(.*?)\n  \}\);', source, re.S)
    assert jobs, "no click handler is bound to the schedule table"
    assert "showHistory(jobId, jobName, cadence)" in jobs.group(1), "the row's cadence is not passed to the history"


def test_the_list_row_says_how_old_its_last_run_is() -> None:
    """The age line was only in the History panel; the table row carried no age at all.

    A schedule that stopped filing last year read `Filed 2025-01-01 00:30 · 2.0 kB`
    exactly like one that filed this morning. The row now carries the same age the
    panel computes, in the phrase ``listRowAge()`` returns, and a stale row is marked.
    """

    source = _module()
    assert "export function listRowAge(" in source, "listRowAge is not exported"
    builder = re.search(r"const renderJobs = \(jobs\) => \{(.*?)\n  \};", source, re.S)
    assert builder, "renderJobs is not declared in report_schedules.js"
    body = builder.group(1)
    assert "listRowAge(last, new Date(), job.cadence)" in body, "the list row never asks how old its last run is"
    assert "describeRun(last) + (age.sentence" in body, "the age is computed and never put on the row"
    assert "lastCell.textContent" in body, "the last-run cell is not built"
    assert "row.appendChild(lastCell)" in body, "the last-run cell is built and never put in the row"
    assert 'if (age.stale) lastCell.className = "rs-last-stale"' in body, "a stale row is not marked"


def test_the_list_row_carries_the_failure_streak_the_server_sent() -> None:
    """The verdict lived only in the History panel, behind a click.

    The table row showed the last run alone, so a job that had failed fifty times in
    a row read exactly like one that failed once. The server counts the streak from
    the runs ``list_jobs()`` already reads and sends it as ``failure_streak``; the row
    now renders it and marks a standing failure.
    """

    source = _module()
    assert "export function listRowStreak(" in source, "listRowStreak is not exported"
    builder = re.search(r"const renderJobs = \(jobs\) => \{(.*?)\n  \};", source, re.S)
    assert builder, "renderJobs is not declared in report_schedules.js"
    body = builder.group(1)
    assert "listRowStreak(job.failure_streak)" in body, "the list row never reads the streak the server sent"
    assert "streak.sentence" in body, "the streak is computed and never put on the row"
    assert 'lastCell.classList.add("rs-last-failing")' in body, "a standing failure is not marked"
    assert "innerHTML" not in body, "the row must keep building cells with textContent"


def test_the_history_panel_follows_the_row_action_that_changed_it() -> None:
    """The row refreshes after Run now and Pause/Resume — the History panel did not.

    ``await refresh()`` after the row action has been there since the screen first
    shipped (e8b186e), so the table row already matches the run that just happened.
    What did not follow is the History panel: it is drawn from the runs read when it
    was opened, so a job that had just filed still showed the failure above it, and a
    deleted schedule left its panel on screen with Retry buttons that fire nothing.
    The panel now remembers the job it is showing and follows the action through
    ``afterRowAction()``.
    """

    source = _module()
    assert "export function afterRowAction(" in source, "afterRowAction is not exported"
    history = re.search(r"const showHistory = async \(jobId, jobName(?:, cadence = \"\")?\) => \{(.*?)\n  \};", source, re.S)
    assert history, "showHistory is not declared in report_schedules.js"
    assert "historyJob = String(jobId)" in history.group(1), "the panel does not remember the job it is showing"
    assert "const closeHistory = () => {" in source, "there is no way to close the history panel"
    jobs = re.search(r'\$\("#rs-jobs"\)\.addEventListener\("click", async \(event\) => \{(.*?)\n  \}\);', source, re.S)
    assert jobs, "no click handler is bound to the schedule table"
    body = jobs.group(1)
    assert 'afterRowAction("run", historyJob, jobId) === "refresh-history"' in body, "Run now never re-reads the history it opened"
    assert "await showHistory(jobId, jobName, historyCadence)" in body, "the history is asked for and never shown again"
    assert 'afterRowAction("delete", historyJob, jobId) === "close-history"' in body, "Delete leaves the panel of the deleted schedule behind"
    assert "closeHistory()" in body, "the close is decided and never done"
    assert "await refresh();" in body, "the row must still re-read the list after the action"


def test_run_now_and_pause_hold_their_button_while_the_request_is_in_flight() -> None:
    """A double-click on Run now fired the job twice and filed the same report twice.

    Only the Retry button disabled itself for its request. The row's Run now and
    Pause/Resume did not, so the second click of a double-click sent a second request —
    the job filed again, or the toggle went straight back. ``requestLock()`` says
    which buttons own a request that must be held; the handler disables the button
    for that request and gives it back in a ``finally``, as Retry already did.
    """

    source = _module()
    assert "export function requestLock(" in source, "requestLock is not exported"
    jobs = re.search(r'\$\("#rs-jobs"\)\.addEventListener\("click", async \(event\) => \{(.*?)\n  \}\);', source, re.S)
    assert jobs, "no click handler is bound to the schedule table"
    body = jobs.group(1)
    assert "requestLock(button.className)" in body, "the row handler never asks which buttons own a request"
    assert "if (holdsRequest) button.disabled = true;" in body, "the button is not disabled for its request"
    assert re.search(r"finally \{\s*if \(holdsRequest\) button\.disabled = false;\s*\}", body), (
        "the button is not given back in a finally"
    )
    assert body.index("button.disabled = true") < body.index("api.fireReportSchedule"), (
        "the button is disabled after the request has already been sent"
    )
    assert body.index("api.fireReportSchedule") < body.index("finally {"), "the finally does not wrap the request"
    assert body.index("api.updateReportSchedule") < body.index("finally {"), "the toggle is outside the finally"


def test_create_delete_and_download_hold_their_button_for_the_request() -> None:
    """Holding Run now left the other three request buttons free to be double-clicked.

    Create files a schedule, Delete asks and then deletes, Download reads the filed
    PDF. A double-click on Create filed the same schedule twice, one on Delete opened
    two confirm dialogs, and one on Download fetched the same PDF twice. ``requestLock()``
    now names all five buttons that own a request — ``REQUEST_LOCK_CLASSES`` is the one
    list — and the submit handler holds the Create button exactly as the row handler
    holds its own: disabled for the request, given back in a ``finally``.
    """

    source = _module()
    match = re.search(r"export const REQUEST_LOCK_CLASSES = \[(.*?)\];", source, re.S)
    assert match, "the classes that hold a request are not declared in one place"
    holders = re.findall(r'"([^"]+)"', match.group(1))
    assert set(holders) == {"rs-run", "rs-toggle", "rs-delete", "rs-download", "rs-create"}, holders

    assert 'class="primary rs-create"' in source, "the submit button does not carry the class requestLock reads"
    assert 'const createButton = $("#rs-create");' in source, "the submit button is not named once for its handler"

    form = re.search(
        r'\$\("#rs-create-form"\)\.addEventListener\("submit", async \(event\) => \{(.*?)\n  \}\);', source, re.S
    )
    assert form, "no submit handler is bound to the create form"
    body = form.group(1)
    assert "if (createButton.disabled) return;" in body, (
        "a submit while the button is held is not refused — Enter in a field still submits"
    )
    assert "requestLock(createButton.className)" in body, (
        "the submit handler never asks whether the button owns a request"
    )
    assert "if (holdsRequest) createButton.disabled = true;" in body, (
        "the create button is not disabled for its request"
    )
    assert re.search(r"finally \{\s*if \(holdsRequest\) createButton\.disabled = false;\s*\}", body), (
        "the create button is not given back in a finally"
    )
    assert body.index("createButton.disabled = true") < body.index("api.createReportSchedule"), (
        "the button is disabled after the schedule has already been sent"
    )
    assert body.index("api.createReportSchedule") < body.index("finally {"), "the finally does not wrap the request"


def test_every_cadence_has_a_stale_limit() -> None:
    """The stale limits are a copy of the cadence list, so a cadence the server gains cannot lack one."""

    source = _module()
    match = re.search(r"export const STALE_AFTER_DAYS = \{(.*?)\};", source, re.S)
    assert match, "STALE_AFTER_DAYS is not declared in report_schedules.js"
    limits = {name: int(days) for name, days in re.findall(r"(\w+):\s*(\d+)", match.group(1))}
    assert set(limits) == set(CADENCES)
    assert all(days > 0 for days in limits.values())


# ----------------------------------------------------------- the behaviour checks
NODE_HARNESS = r"""
const moduleUrl = new URL("./report_schedules.mjs", import.meta.url);
const m = await import(moduleUrl);
const out = [];
const check = (name, actual, expected) => {
  out.push({ name, ok: JSON.stringify(actual) === JSON.stringify(expected), actual, expected });
};
const err = (v) => (m.scheduleDraft(v).ok ? null : m.scheduleDraft(v).error);

check("blank name refused", err({ name: "   ", envelope_type: "clinical_print", cadence: "daily" }) !== null, true);
check("long name refused", err({ name: "x".repeat(121), envelope_type: "clinical_print", cadence: "daily" }) !== null, true);
check("unknown report refused", err({ name: "n", envelope_type: "made_up_print", cadence: "daily" }) !== null, true);
check("unknown cadence refused", err({ name: "n", envelope_type: "clinical_print", cadence: "hourly" }) !== null, true);

const ok = m.scheduleDraft({ name: "  NCH return  ", envelope_type: "nch_return_print", cadence: "monthly" });
check("name trimmed", ok.body.name, "NCH return");
check("no period means the server files the last complete month", ok.body.request_params, {});
check("enabled defaults true", ok.body.enabled, true);

const bounded = m.scheduleDraft({
  name: "n", envelope_type: "nch_return_print", cadence: "monthly",
  period_start: "2026-11-01", period_end: "2026-12-01",
});
check("both bounds are sent", bounded.body.request_params, { period_start: "2026-11-01", period_end: "2026-12-01" });

check("half a period names the missing bound",
  (err({ name: "n", envelope_type: "nch_return_print", cadence: "monthly", period_start: "2026-11-01" }) || "").includes("period_end"), true);
check("an empty period is refused",
  err({ name: "n", envelope_type: "nch_return_print", cadence: "monthly", period_start: "2026-12-01", period_end: "2026-12-01" }) !== null, true);
check("a non-date is refused",
  err({ name: "n", envelope_type: "nch_return_print", cadence: "monthly", period_start: "1 Nov", period_end: "2026-12-01" }) !== null, true);
check("a period on another report is ignored",
  m.scheduleDraft({ name: "n", envelope_type: "clinical_print", cadence: "daily", period_start: "2026-11-01", period_end: "2026-12-01" }).body.request_params, {});
check("enabled false is kept", m.scheduleDraft({ name: "n", envelope_type: "clinical_print", cadence: "daily", enabled: false }).body.enabled, false);

check("never run", m.describeRun(null), "Never run");
check("a success names its size",
  m.describeRun({ fired_at: "2026-12-23T00:30:00Z", status: "success", artifact: "a.pdf", bytes: 2048 }).includes("2.0 kB"), true);
check("a failure carries the reason",
  m.describeRun({ fired_at: "2026-12-23T00:30:00Z", status: "failed", error: "no rows" }).includes("no rows"), true);

const okRun = (at) => ({ fired_at: at, status: "success", artifact: "a.pdf", bytes: 1024 });
const badRun = (at) => ({ fired_at: at, status: "failed", error: "no rows" });

check("no runs is never run", m.summariseRuns([]).verdict, "never");
check("a run list that is not a list is never run", m.summariseRuns(null).verdict, "never");
check("all filed is clean", m.summariseRuns([okRun("2026-12-01T00:30:00Z"), okRun("2026-12-02T00:30:00Z")]).verdict, "clean");
check("one failure among successes is a one-off",
  m.summariseRuns([okRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), okRun("2026-12-03T00:30:00Z")]).verdict, "one-off");
check("two failures at the tail are a pattern",
  m.summariseRuns([okRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), badRun("2026-12-03T00:30:00Z")]).verdict, "pattern");
check("three failures in a row name the streak",
  m.summariseRuns([okRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), badRun("2026-12-03T00:30:00Z"), badRun("2026-12-04T00:30:00Z")]).streak, 3);
check("the streak counts only the tail, not every failure",
  m.summariseRuns([badRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), okRun("2026-12-03T00:30:00Z")]).streak, 0);
check("an old failure that has stopped is not a pattern",
  m.summariseRuns([badRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), okRun("2026-12-03T00:30:00Z")]).verdict, "intermittent");
check("the sentence names the count it is talking about",
  m.summariseRuns([badRun("2026-12-01T00:30:00Z"), badRun("2026-12-02T00:30:00Z"), badRun("2026-12-03T00:30:00Z")]).sentence.includes("3"), true);

check("a retry that files is filed",
  m.compareRetry(badRun("2026-12-23T00:30:00Z"), okRun("2026-12-24T00:30:00Z")).outcome, "filed");
check("a retry that files names the failure it replaced",
  m.compareRetry(badRun("2026-12-23T00:30:00Z"), okRun("2026-12-24T00:30:00Z")).sentence.includes("no rows"), true);
check("a retry that files names its own size",
  m.compareRetry(badRun("2026-12-23T00:30:00Z"), { fired_at: "2026-12-24T00:30:00Z", status: "success", artifact: "a.pdf", bytes: 2048 }).sentence.includes("2.0 kB"), true);
check("the same reason again is the same",
  m.compareRetry(badRun("2026-12-23T00:30:00Z"), badRun("2026-12-24T00:30:00Z")).outcome, "same");
check("a different reason is different",
  m.compareRetry(badRun("2026-12-23T00:30:00Z"), { fired_at: "2026-12-24T00:30:00Z", status: "failed", error: "database is locked" }).outcome, "different");
check("a different reason names both reasons",
  (() => { const s = m.compareRetry(badRun("2026-12-23T00:30:00Z"), { fired_at: "2026-12-24T00:30:00Z", status: "failed", error: "database is locked" }).sentence; return s.includes("database is locked") && s.includes("no rows"); })(), true);
check("a failure with no reason on either side is the same",
  m.compareRetry({ fired_at: "2026-12-23T00:30:00Z", status: "failed" }, { fired_at: "2026-12-24T00:30:00Z", status: "failed" }).outcome, "same");
check("a failure after a run that had filed is a new failure",
  m.compareRetry(okRun("2026-12-23T00:30:00Z"), badRun("2026-12-24T00:30:00Z")).outcome, "different");

const NOW = "2026-12-27T00:00:00Z";
const daysAgo = (n) => new Date(Date.parse(NOW) - n * 86400000).toISOString();

check("no runs has no age sentence", m.newestRunAge([], NOW, "daily").sentence, "");
check("no runs has no age", m.newestRunAge([], NOW, "daily").ageDays, null);
check("the newest run is the last one recorded",
  m.newestRunAge([okRun(daysAgo(30)), okRun(daysAgo(4))], NOW, "daily").ageDays, 4);
check("a run fired today is today",
  m.newestRunAge([okRun(daysAgo(0))], NOW, "daily").sentence.includes("today"), true);
check("a daily job run yesterday is not stale",
  m.newestRunAge([okRun(daysAgo(1))], NOW, "daily").stale, false);
check("a daily job silent for exactly 2 days is not stale",
  m.newestRunAge([okRun(daysAgo(2))], NOW, "daily").stale, false);
check("a daily job silent for 3 days is stale",
  m.newestRunAge([okRun(daysAgo(3))], NOW, "daily").stale, true);
check("a weekly job silent for 5 days is not stale",
  m.newestRunAge([okRun(daysAgo(5))], NOW, "weekly").stale, false);
check("a weekly job silent for 20 days is stale",
  m.newestRunAge([okRun(daysAgo(20))], NOW, "weekly").stale, true);
check("a monthly job silent for 40 days is not stale",
  m.newestRunAge([okRun(daysAgo(40))], NOW, "monthly").stale, false);
check("a monthly job silent for 100 days is stale",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "monthly").stale, true);
check("a schedule silent for a year says the days",
  m.newestRunAge([okRun(daysAgo(365))], NOW, "monthly").sentence.includes("365 days ago"), true);
check("the stale sentence names the limit it used",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "monthly").sentence.includes("62"), true);
check("the stale sentence names the cadence it was read for",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "monthly").sentence.includes("monthly"), true);
check("the stale sentence says the schedule is not filing",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "monthly").sentence.includes("not filing"), true);
check("an unknown cadence is never called stale",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "").stale, false);
check("an unknown cadence still says the age",
  m.newestRunAge([okRun(daysAgo(100))], NOW, "").sentence.includes("100 days ago"), true);
check("a run with no date cannot be aged",
  m.newestRunAge([{ status: "success" }], NOW, "daily").ageDays, null);
check("a run with no date says so",
  m.newestRunAge([{ status: "success" }], NOW, "daily").sentence.includes("no readable date"), true);

check("no last run has no age sentence", m.listRowAge(null, NOW, "daily").sentence, "");
check("a last run fired today is today", m.listRowAge(okRun(daysAgo(0)), NOW, "daily").sentence, "today");
check("a last run of one day says one day", m.listRowAge(okRun(daysAgo(1)), NOW, "daily").sentence, "1 day ago");
check("a last run of four days says four days",
  m.listRowAge(okRun(daysAgo(4)), NOW, "daily").sentence.includes("4 days ago"), true);
check("a daily row silent for exactly 2 days is not stale", m.listRowAge(okRun(daysAgo(2)), NOW, "daily").stale, false);
check("a daily row silent for 3 days is stale", m.listRowAge(okRun(daysAgo(3)), NOW, "daily").stale, true);
check("a weekly row silent for 20 days is stale", m.listRowAge(okRun(daysAgo(20)), NOW, "weekly").stale, true);
check("a monthly row silent for 40 days is not stale", m.listRowAge(okRun(daysAgo(40)), NOW, "monthly").stale, false);
check("the stale row names its cadence", m.listRowAge(okRun(daysAgo(100)), NOW, "monthly").sentence.includes("monthly"), true);
check("the stale row names its limit", m.listRowAge(okRun(daysAgo(100)), NOW, "monthly").sentence.includes("62"), true);
check("an unknown cadence is never called stale", m.listRowAge(okRun(daysAgo(100)), NOW, "").stale, false);
check("an unknown cadence still says the age",
  m.listRowAge(okRun(daysAgo(100)), NOW, "").sentence.includes("100 days ago"), true);
check("a run with no date cannot be aged", m.listRowAge({ status: "success" }, NOW, "daily").ageDays, null);
check("a run with no date says so", m.listRowAge({ status: "success" }, NOW, "daily").sentence.includes("unreadable"), true);
check("a failed last run is aged the same way", m.listRowAge(badRun(daysAgo(3)), NOW, "daily").stale, true);

check("a row whose last run filed carries no streak sentence", m.listRowStreak(0).sentence, "");
check("a missing streak is no streak", m.listRowStreak(undefined).sentence, "");
check("a streak of one says the last run failed", m.listRowStreak(1).sentence, "last run failed");
check("a streak of two says two in a row", m.listRowStreak(2).sentence, "failed 2 runs in a row");
check("a streak of fifty names the count", m.listRowStreak(50).sentence.includes("50"), true);
check("a streak of fifty is still a streak", m.listRowStreak(50).streak, 50);
check("a negative streak is no streak", m.listRowStreak(-3).streak, 0);
check("a streak that is not a number is no streak", m.listRowStreak("many").streak, 0);

check("a run on the job the panel is showing refreshes its history",
  m.afterRowAction("run", "7", "7"), "refresh-history");
check("a run on another job leaves the panel alone",
  m.afterRowAction("run", "7", "8"), "none");
check("a numeric job id matches its string",
  m.afterRowAction("run", 7, "7"), "refresh-history");
check("no open panel does nothing",
  m.afterRowAction("run", "", "7"), "none");
check("a missing shown job does nothing",
  m.afterRowAction("run", undefined, "7"), "none");
check("deleting the job the panel is showing closes its history",
  m.afterRowAction("delete", "7", "7"), "close-history");
check("deleting another job leaves the panel alone",
  m.afterRowAction("delete", "7", "8"), "none");
check("pause does not touch the history",
  m.afterRowAction("pause", "7", "7"), "none");
check("an unknown action does nothing",
  m.afterRowAction("", "7", "7"), "none");

check("Run now holds its button for the request", m.requestLock("rs-run"), true);
check("Pause/Resume holds its button for the request", m.requestLock("rs-toggle"), true);
check("a secondary Pause/Resume still holds its button", m.requestLock("rs-toggle secondary"), true);
check("Download holds its button for the request", m.requestLock("rs-download secondary"), true);
check("a secondary Delete still holds its button", m.requestLock("rs-delete secondary"), true);
check("Create holds its submit button for the request", m.requestLock("primary rs-create"), true);
check("a button that owns no request is not held", m.requestLock("primary"), false);
check("History is not a request-holder", m.requestLock("rs-history secondary"), false);
check("Retry is not a row button", m.requestLock("rs-retry secondary"), false);
check("no class holds nothing", m.requestLock(""), false);
check("a missing class holds nothing", m.requestLock(undefined), false);

check("a paused schedule says Paused instead of its next run date",
  m.nextRunCell({ enabled: false, next_run_at: "2026-12-01T00:30:00Z" }), "Paused");
check("a paused schedule says Paused even with no date on it",
  m.nextRunCell({ enabled: false }), "Paused");
check("an enabled schedule shows the date the server computed",
  m.nextRunCell({ enabled: true, next_run_at: "2026-12-01T00:30:00Z" }), "2026-12-01 00:30");
check("the date is cut to the minute",
  m.nextRunCell({ enabled: true, next_run_at: "2026-12-01T00:30:59Z" }).length, 16);
check("an enabled schedule with no date says nothing", m.nextRunCell({ enabled: true }), "");
check("a schedule with no enabled field is not called paused",
  m.nextRunCell({ next_run_at: "2026-12-01T00:30:00Z" }), "2026-12-01 00:30");
check("no job says nothing", m.nextRunCell(null), "");

const bad = out.filter((r) => !r.ok);
console.log(JSON.stringify({ total: out.length, failed: bad }));
"""


def test_a_paused_schedule_row_says_paused_instead_of_a_next_run_date() -> None:
    """A paused schedule keeps ``next_run_at``, so the Next run cell must read ``enabled``.

    ``enabled`` goes false and the server leaves ``next_run_at`` where it was — the
    scheduler only fires enabled jobs — so the row went on naming a date for a job
    that will not run. The row asks ``nextRunCell(job)``, which says Paused when the
    job is paused and otherwise prints the server's date cut to the minute.
    """

    source = _module()
    builder = re.search(r"const renderJobs = \(jobs\) => \{(.*?)\n  \};", source, re.S)
    assert builder, "renderJobs is not declared in report_schedules.js"
    body = builder.group(1)
    assert "nextRunCell(job)" in body
    assert "when(job.next_run_at)" not in body
    assert "export function nextRunCell(" in source


def test_the_draft_rules_hold_when_run(tmp_path: Path) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed, so the draft rules cannot be run here")
    # A .js module with `export` is ESM, and node decides that from the extension.
    shutil.copyfile(MODULE, tmp_path / "report_schedules.mjs")
    (tmp_path / "harness.mjs").write_text(NODE_HARNESS, encoding="utf-8")
    result = subprocess.run(
        [node, str(tmp_path / "harness.mjs")], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["failed"] == [], report["failed"]
    assert report["total"] == 102
