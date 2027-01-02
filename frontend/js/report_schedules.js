/* HHMS scheduled reports — the screen the scheduler never had.
 *
 * The server has had recurring report jobs since Batch 116: create one, list
 * them, fire one now, download the PDF it wrote. Every one of those is behind
 * `/maintenance/report-schedules` and admin-gated, and none of it had a screen,
 * so an administrator could not schedule the NCH return without curl.
 *
 * Two things about this module are deliberate.
 *
 * 1. It has NO top-level imports. The network layer is imported inside
 *    `openReportSchedulesPanel`, where it is used, so `scheduleDraft()` and
 *    `describeRun()` are pure and can be run outside a browser at all — the
 *    draft rules are tested by backend/tests/test_client_report_schedules_screen.py
 *    under node, and a rule that is only checked by reading the source is not
 *    checked.
 *
 * 2. `CADENCES` and `ENVELOPE_TYPES` are written here, not fetched, because the
 *    form has to be usable before the first request. That is a copy, so it is a
 *    copy that can drift — and the same test compares both lists against the
 *    server's own `CADENCES` and `ENVELOPE_KINDS`, so a report type the server
 *    gains cannot go missing from the screen silently.
 */

export const CADENCES = ["daily", "weekly", "monthly"];

/* Keys of app.services.report_pdf.ENVELOPE_KINDS, in the order the server lists them. */
export const ENVELOPE_TYPES = [
  "clinical_print",
  "invoice_print",
  "collection_summary_print",
  "receivables_aging_print",
  "invoice_receipt_continuity_print",
  "receipt_numbering_continuity_print",
  "invoice_payment_reconciliation_print",
  "payment_method_summary_print",
  "payment_method_overpayment_print",
  "invoice_overpayment_print",
  "invoice_settlement_audit_print",
  "refund_audit_print",
  "discharge_audit_print",
  "opd_queue_summary_print",
  "ward_occupancy_print",
  "investigation_billing_reconciliation_print",
  "nch_return_print",
];

/* The server's labels, so the screen and the API name a report the same way. */
export const ENVELOPE_LABELS = {
  clinical_print: "Clinical Report",
  invoice_print: "Invoice Receipt",
  collection_summary_print: "Collection Summary",
  receivables_aging_print: "Receivables Aging Ledger",
  invoice_receipt_continuity_print: "Invoice Receipt Continuity Audit",
  receipt_numbering_continuity_print: "Receipt Numbering Continuity Audit",
  invoice_payment_reconciliation_print: "Invoice Payment Reconciliation Ledger",
  payment_method_summary_print: "Payment Method Collection Summary",
  payment_method_overpayment_print: "Payment Method Overpayment Breakdown",
  invoice_overpayment_print: "Invoice Overpayment Ledger",
  invoice_settlement_audit_print: "Invoice Settlement Audit",
  refund_audit_print: "Refund Processing Audit",
  discharge_audit_print: "Discharge Audit Ledger",
  opd_queue_summary_print: "OPD Queue Daily Summary",
  ward_occupancy_print: "Ward Occupancy Summary",
  investigation_billing_reconciliation_print: "Investigation Billing Reconciliation",
  nch_return_print: "NCH Monthly Return",
};

/* The one envelope whose builder takes a PERIOD instead of a request schema. */
export const PERIOD_ENVELOPE = "nch_return_print";

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

const esc = (value) =>
  String(value ?? "").replace(/[&<>'"]/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "'": "&#39;",
    '"': "&quot;",
  }[c]));

function label(envelopeType) {
  return ENVELOPE_LABELS[envelopeType] || envelopeType;
}

/**
 * Turn the form's raw values into the body `POST /maintenance/report-schedules` takes.
 *
 * Returns `{ok: true, body}` or `{ok: false, error}` — never throws, because the
 * caller's next move is to print the reason beside the form. The period rules
 * mirror the server's (`_period_bounds`): both bounds or neither, and the end is
 * exclusive, so an end on the start date is an empty period and is refused here
 * rather than by a 422 after the admin has waited for the round trip.
 */
export function scheduleDraft(values = {}) {
  const name = String(values.name ?? "").trim();
  if (!name) return { ok: false, error: "Give the schedule a name — it is what the run list shows." };
  if (name.length > 120) return { ok: false, error: "The name is longer than the 120 characters the server accepts." };

  const envelopeType = String(values.envelope_type ?? "").trim();
  if (!ENVELOPE_TYPES.includes(envelopeType)) {
    return { ok: false, error: "Choose the report this schedule should file." };
  }

  const cadence = String(values.cadence ?? "").trim();
  if (!CADENCES.includes(cadence)) {
    return { ok: false, error: `Cadence must be one of ${CADENCES.join(", ")}.` };
  }

  const requestParams = {};
  if (envelopeType === PERIOD_ENVELOPE) {
    const start = String(values.period_start ?? "").trim();
    const end = String(values.period_end ?? "").trim();
    if (!start && !end) {
      // Left blank is not a mistake: the server files the last complete month.
    } else if (!start || !end) {
      return { ok: false, error: `The NCH return needs both period bounds; ${start ? "period_end" : "period_start"} is missing.` };
    } else if (!DATE_ONLY.test(start) || !DATE_ONLY.test(end)) {
      return { ok: false, error: "Period bounds are calendar dates, written YYYY-MM-DD." };
    } else if (end <= start) {
      return { ok: false, error: `The period ends on ${end}, which is not after it starts on ${start}. The end is exclusive.` };
    } else {
      requestParams.period_start = start;
      requestParams.period_end = end;
    }
  }

  return {
    ok: true,
    body: {
      name,
      envelope_type: envelopeType,
      request_params: requestParams,
      cadence,
      enabled: values.enabled !== false,
    },
  };
}

/** One run as a sentence a clerk can read, not as a JSON object. */
export function describeRun(run) {
  if (!run) return "Never run";
  const when = String(run.fired_at ?? "").replace("T", " ").slice(0, 16);
  if (run.status === "success") {
    const size = Number(run.bytes || 0);
    const kb = size ? `${(size / 1024).toFixed(1)} kB` : "size not recorded";
    return `Filed ${when} · ${kb}${run.artifact ? " · download available" : ""}`;
  }
  return `Failed ${when} · ${run.error || "no reason recorded"}`;
}

/**
 * What a job's recorded runs say about it — a one-off failure, or a pattern.
 *
 * The table shows only the LAST run, so a job that has failed three months running
 * reads exactly like a job that failed once. The server keeps the last
 * MAX_RUN_HISTORY (50) runs and `GET /{id}/runs` returns them oldest-first, so the
 * tail of the list is where "still failing" lives. This counts what the server
 * recorded and names the shape; it does not guess a cause.
 */
export function summariseRuns(runs) {
  const list = Array.isArray(runs) ? runs : [];
  if (list.length === 0) {
    return {
      total: 0,
      successes: 0,
      failures: 0,
      streak: 0,
      verdict: "never",
      sentence: "No run has been recorded for this schedule yet.",
    };
  }
  const failures = list.filter((run) => run?.status !== "success").length;
  const successes = list.length - failures;
  let streak = 0;
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (list[i]?.status !== "success") streak += 1;
    else break;
  }
  if (failures === 0) {
    return {
      total: list.length,
      successes,
      failures,
      streak,
      verdict: "clean",
      sentence: `All ${list.length} recorded run${list.length === 1 ? "" : "s"} filed.`,
    };
  }
  if (streak >= 2) {
    return {
      total: list.length,
      successes,
      failures,
      streak,
      verdict: "pattern",
      sentence: `The last ${streak} runs failed — ${failures} of ${list.length} recorded runs failed. That is a pattern, not a one-off.`,
    };
  }
  if (failures === 1) {
    return {
      total: list.length,
      successes,
      failures,
      streak,
      verdict: "one-off",
      sentence: `One failure in ${list.length} recorded run${list.length === 1 ? "" : "s"} — a one-off.`,
    };
  }
  return {
    total: list.length,
    successes,
    failures,
    streak,
    verdict: "intermittent",
    sentence: `${failures} of ${list.length} recorded runs failed, but the latest one filed — not a standing failure.`,
  };
}

/**
 * What a retry changed — the run it replaces against the run it produced.
 *
 * A failed run records an error and nothing an administrator can act on. Retrying
 * it fires the same job again through the same route the server already serves, and
 * this says whether that changed anything: `filed` (the retry produced a PDF),
 * `same` (it failed with the same reason, so the fault is standing) or `different`
 * (it failed for another reason, which is itself information). Pure, so it runs
 * under node in backend/tests/test_client_report_schedules_screen.py.
 */
export function compareRetry(previous, fresh) {
  const before = String(previous?.error ?? "").trim();
  const hadFailed = !previous || previous.status !== "success";
  if (fresh?.status === "success") {
    const size = Number(fresh.bytes || 0);
    const kb = size ? `${(size / 1024).toFixed(1)} kB` : "size not recorded";
    return {
      outcome: "filed",
      sentence: `Retry filed (${kb}) — the run it replaces had failed: ${before || "no reason recorded"}.`,
    };
  }
  const now = String(fresh?.error ?? "").trim();
  if (!hadFailed) {
    return {
      outcome: "different",
      sentence: `Retry failed: ${now || "no reason recorded"}. The run before it had filed, so this is a new failure.`,
    };
  }
  if (now === before) {
    return {
      outcome: "same",
      sentence: `Retry failed with the same reason — nothing changed: ${now || "no reason recorded"}.`,
    };
  }
  return {
    outcome: "different",
    sentence: `Retry failed for a different reason: ${now || "no reason recorded"}. The run before it said: ${before || "no reason recorded"}.`,
  };
}

/* How old a schedule's newest recorded run may be before it is called stale, per
 * cadence — two of the cadence's own intervals. The history counts the runs it has
 * (50 of them, all filed) and cannot see that the newest of them is a year old, so a
 * job that stopped filing read as health. These are the limits `newestRunAge()` uses. */
export const STALE_AFTER_DAYS = { daily: 2, weekly: 14, monthly: 62 };

/**
 * How old the newest recorded run is, and whether that is too old for its cadence.
 *
 * The server returns the runs oldest-first, bounded at MAX_RUN_HISTORY (50), so the
 * newest is the LAST entry — the same end `summariseRuns()` counts the streak from.
 * Returns `{ newest, ageDays, stale, sentence }`; the sentence is "" when no run has
 * been recorded (the verdict already says "Never run"). `stale` is false when the
 * cadence is unknown or the run carries no readable date: this says what it can see,
 * and it does not call a schedule stale on a date it cannot read. Pure, so it runs
 * under node in backend/tests/test_client_report_schedules_screen.py.
 */
export function newestRunAge(runs, now = Date.now(), cadence = "") {
  const list = Array.isArray(runs) ? runs : [];
  if (list.length === 0) {
    return { newest: null, ageDays: null, stale: false, sentence: "" };
  }
  const newest = list[list.length - 1];
  const firedMs = Date.parse(String(newest?.fired_at ?? ""));
  const nowMs = now instanceof Date ? now.getTime() : typeof now === "number" ? now : Date.parse(String(now));
  if (!Number.isFinite(firedMs) || !Number.isFinite(nowMs)) {
    return {
      newest,
      ageDays: null,
      stale: false,
      sentence: "The newest recorded run carries no readable date, so how old it is cannot be said.",
    };
  }
  const ageDays = Math.max(0, Math.floor((nowMs - firedMs) / 86400000));
  const when = String(newest?.fired_at ?? "").replace("T", " ").slice(0, 16);
  const ago = ageDays === 0 ? "today" : ageDays === 1 ? "1 day ago" : `${ageDays} days ago`;
  const limit = Number(STALE_AFTER_DAYS[cadence] ?? 0);
  const stale = limit > 0 && ageDays > limit;
  if (stale) {
    return {
      newest,
      ageDays,
      stale,
      sentence: `Newest recorded run: ${when} — ${ago}. A ${cadence} schedule should have run in the last ${limit} days, so the runs below are old ones: this schedule is not filing.`,
    };
  }
  return { newest, ageDays, stale, sentence: `Newest recorded run: ${when} — ${ago}.` };
}

/**
 * How old the LIST row's last run is, in the few words a table cell can carry.
 *
 * The table row shows the server's `last_run` — one run, the last of the history —
 * and it read `Filed 2025-01-01 00:30 · 2.0 kB` with no age on it, so a daily
 * schedule that stopped filing last year read exactly like one that filed this
 * morning. `newestRunAge()` answers that question for the History panel, in a
 * sentence about "the runs below"; this is the same limit (`STALE_AFTER_DAYS`,
 * the cadence's own) and the same age in a phrase the row can hold.
 * Returns `{ ageDays, stale, sentence }`; the sentence is "" when there is no run.
 * Pure, so it runs under node in backend/tests/test_client_report_schedules_screen.py.
 */
export function listRowAge(run, now = Date.now(), cadence = "") {
  if (!run) return { ageDays: null, stale: false, sentence: "" };
  const firedMs = Date.parse(String(run?.fired_at ?? ""));
  const nowMs = now instanceof Date ? now.getTime() : typeof now === "number" ? now : Date.parse(String(now));
  if (!Number.isFinite(firedMs) || !Number.isFinite(nowMs)) {
    return { ageDays: null, stale: false, sentence: "last run date unreadable" };
  }
  const ageDays = Math.max(0, Math.floor((nowMs - firedMs) / 86400000));
  const ago = ageDays === 0 ? "today" : ageDays === 1 ? "1 day ago" : `${ageDays} days ago`;
  const limit = Number(STALE_AFTER_DAYS[cadence] ?? 0);
  const stale = limit > 0 && ageDays > limit;
  if (stale) {
    return { ageDays, stale, sentence: `${ago} — stale for a ${cadence} schedule (limit ${limit} days)` };
  }
  return { ageDays, stale, sentence: ago };
}

/**
 * What the LIST row's failure streak says, in the few words a table cell can carry.
 *
 * The verdict lived only in the History panel, behind a click: the table row showed
 * the last run alone, so a job that had failed fifty times in a row read exactly like
 * one that failed once. The server counts the streak from the runs `list_jobs()`
 * already reads and sends it on each job as `failure_streak`; this turns that number
 * into a phrase. Returns `{ streak, sentence }`; the sentence is "" when the last run
 * filed (or nothing is recorded), so a healthy row is unchanged. Pure, so it runs
 * under node in backend/tests/test_client_report_schedules_screen.py.
 */
export function listRowStreak(streak) {
  const n = Number(streak || 0);
  if (!Number.isFinite(n) || n <= 0) return { streak: 0, sentence: "" };
  if (n === 1) return { streak: 1, sentence: "last run failed" };
  return { streak: n, sentence: `failed ${n} runs in a row` };
}

/**
 * What the LIST row's Next run cell says.
 *
 * A paused schedule keeps the ``next_run_at`` it had when ``enabled`` went false —
 * the scheduler only fires enabled jobs — so the row went on naming a date for a job
 * that will not run: a paused monthly return read as if it would still file. When the
 * job is paused the cell says so; otherwise it is the date the server computed, cut
 * to the minute exactly as the row always showed it. Pure, so it runs under node in
 * backend/tests/test_client_report_schedules_screen.py.
 */
export const PAUSED_NEXT_RUN = "Paused";

export function nextRunCell(job) {
  if (!job) return "";
  if (job.enabled === false) return PAUSED_NEXT_RUN;
  return String(job.next_run_at ?? "").replace("T", " ").slice(0, 16);
}

/**
 * What the open History panel should do after a row action.
 *
 * The row already re-reads the list after Run now and after Pause/Resume, so the row
 * matches the run that just happened — but the History panel is drawn from the runs
 * read when it was opened, and nothing re-read it. A job that had just filed still
 * showed the failure above it, and a schedule that was deleted left its panel behind,
 * Retry buttons and all. `afterRowAction(action, shownJobId, jobId)` says what the
 * panel does next: "refresh-history" when a run lands on the job the panel is
 * showing, "close-history" when that job is deleted, "none" otherwise — no panel open
 * (""), a different job, or an action that does not touch the history. Pure, so it
 * runs under node in backend/tests/test_client_report_schedules_screen.py.
 */
export function afterRowAction(action, shownJobId, jobId) {
  if (shownJobId === "" || shownJobId === null || shownJobId === undefined) return "none";
  if (String(shownJobId) !== String(jobId)) return "none";
  if (action === "run") return "refresh-history";
  if (action === "delete") return "close-history";
  return "none";
}

/* One request at a time per button.
 *
 * Run now fires the job, Pause/Resume writes the schedule, Delete asks and then
 * deletes, Download reads the filed PDF, and Create files a new schedule. None of
 * them disabled its button while that request was in flight — only the history's
 * Retry did — so a double-click on Run now filed the same report twice, a second
 * click on Pause sent the opposite toggle, Delete opened two confirm dialogs and
 * Create filed the same schedule twice. `requestLock(className)` names the buttons
 * that own a request and must be held from the click until it settles; History is
 * not one of them — it opens a panel and writes nothing.
 * Pure, so it runs under node in backend/tests/test_client_report_schedules_screen.py.
 */
export const REQUEST_LOCK_CLASSES = ["rs-run", "rs-toggle", "rs-delete", "rs-download", "rs-create"];

export function requestLock(className) {
  const names = String(className ?? "").split(/\s+/);
  return REQUEST_LOCK_CLASSES.some((name) => names.includes(name));
}

function optionList(values, labels, selected) {
  return values
    .map((value) => {
      const text = labels ? labels[value] || value : value;
      const isSelected = value === selected ? " selected" : "";
      return `<option value="${esc(value)}"${isSelected}>${esc(text)}</option>`;
    })
    .join("");
}

/**
 * Draw the scheduled-reports panel into `host` and keep it current.
 *
 * The panel is idempotent: opening the Reports screen twice replaces the panel
 * instead of stacking a second one, so the buttons bound here are bound once.
 */
export async function openReportSchedulesPanel(host) {
  if (!host) return;
  const api = await import("./api.js");
  const { confirmDialog } = await import("./ui/dialog.js");

  host.querySelector("#rs-panel")?.remove();
  const panel = document.createElement("section");
  panel.id = "rs-panel";
  panel.className = "content-panel";
  panel.innerHTML = `
    <div class="module-head">
      <h3>Scheduled reports</h3>
      <p>File a report on its own cadence. The server renders it to PDF and keeps the
         file; nothing is sent anywhere. A monthly schedule keeps the day of the month
         it was created on, so a return filed on the 31st comes back to the 31st.</p>
    </div>
    <div id="rs-status" class="status-box" role="status" aria-live="polite"></div>
    <form id="rs-create-form">
      <div class="form-grid">
        <label>Schedule name<input id="rs-name" maxlength="120" required placeholder="NCH return — monthly"></label>
        <label>Report<select id="rs-type">${optionList(ENVELOPE_TYPES, ENVELOPE_LABELS)}</select></label>
        <label>Cadence<select id="rs-cadence">${optionList(CADENCES)}</select></label>
        <label>Period start (NCH return only)<input id="rs-start" type="date"></label>
        <label>Period end, exclusive (NCH return only)<input id="rs-end" type="date"></label>
        <label class="check-item"><input id="rs-enabled" type="checkbox" checked><span>Enabled</span></label>
      </div>
      <div class="button-row"><button id="rs-create" type="submit" class="primary rs-create">Create schedule</button></div>
    </form>
    <h4>Existing schedules</h4>
    <table class="data-table" id="rs-table">
      <thead><tr><th>Name</th><th>Report</th><th>Cadence</th><th>Next run</th><th>Last run</th><th>Actions</th></tr></thead>
      <tbody id="rs-jobs"><tr><td colspan="6">Loading…</td></tr></tbody>
    </table>
    <div id="rs-history" class="content-panel" hidden></div>`;

  host.appendChild(panel);

  const $ = (selector) => panel.querySelector(selector);
  const setStatus = (message, kind = "") => {
    const box = $("#rs-status");
    box.textContent = message;
    box.className = `status-box ${kind}`.trim();
  };

  /* Rows are built with the DOM, never with a template literal. A name, a report
   * label and a failure message all arrive from the server, and `textContent`
   * cannot turn any of them into markup — so there is no escaping rule to get
   * wrong here. The panel's own static shell above is the only markup string. */
  const when = (iso) => String(iso ?? "").replace("T", " ").slice(0, 16);

  const actionButton = (text, className, jobId, extra = {}) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = text;
    button.dataset.job = String(jobId);
    for (const [key, value] of Object.entries(extra)) button.dataset[key] = String(value);
    return button;
  };

  const emptyRow = (text) => {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.textContent = text;
    row.appendChild(cell);
    return row;
  };

  const renderJobs = (jobs) => {
    const body = $("#rs-jobs");
    body.replaceChildren();
    if (!Array.isArray(jobs) || jobs.length === 0) {
      body.appendChild(emptyRow("No schedule yet. Create one above — a monthly NCH return needs no period, it files the last complete month."));
      return;
    }
    for (const job of jobs) {
      const last = Array.isArray(job.last_run) && job.last_run.length ? job.last_run[job.last_run.length - 1] : null;
      const artifact = last && last.status === "success" && last.artifact ? last.artifact : "";
      const row = document.createElement("tr");
      row.dataset.job = String(job.id);
      for (const value of [job.name, label(job.envelope_type), job.cadence, nextRunCell(job)]) {
        const cell = document.createElement("td");
        cell.textContent = String(value ?? "");
        row.appendChild(cell);
      }
      // The last run carries its age: a schedule that stopped filing must read as
      // stale on the list, not only after someone opens its history.
      const age = listRowAge(last, new Date(), job.cadence);
      const streak = listRowStreak(job.failure_streak);
      const lastCell = document.createElement("td");
      lastCell.textContent = describeRun(last) + (age.sentence ? " · " + age.sentence : "");
      if (streak.sentence) lastCell.textContent += " · " + streak.sentence;
      if (age.stale) lastCell.className = "rs-last-stale";
      if (streak.streak >= 2) lastCell.classList.add("rs-last-failing");
      row.appendChild(lastCell);
      const actions = document.createElement("td");
      actions.className = "button-row";
      actions.appendChild(actionButton("Run now", "rs-run", job.id));
      actions.appendChild(actionButton("History", "rs-history secondary", job.id));
      const toggle = actionButton(job.enabled ? "Pause" : "Resume", "rs-toggle secondary", job.id, { enabled: job.enabled ? "1" : "0" });
      actions.appendChild(toggle);
      if (artifact) actions.appendChild(actionButton("Download", "rs-download secondary", job.id, { artifact }));
      actions.appendChild(actionButton("Delete", "rs-delete secondary", job.id));
      row.appendChild(actions);
      body.appendChild(row);
    }
  };

  const refresh = async () => {
    try {
      const jobs = await api.listReportSchedules();
      renderJobs(jobs);
    } catch (error) {
      $("#rs-jobs").replaceChildren(emptyRow("Schedules could not be read."));
      setStatus(error?.message || "Schedules could not be read.", "error");
    }
  };

  /* The Create button is held for its request the same way a row button is: a
   * second click on a disabled button dispatches nothing, so a double-click files
   * one schedule and not two. It is given back in a finally, so a refused create
   * leaves the form usable. */
  const createButton = $("#rs-create");
  $("#rs-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (createButton.disabled) return;
    const draft = scheduleDraft({
      name: $("#rs-name").value,
      envelope_type: $("#rs-type").value,
      cadence: $("#rs-cadence").value,
      period_start: $("#rs-start").value,
      period_end: $("#rs-end").value,
      enabled: $("#rs-enabled").checked,
    });
    if (!draft.ok) {
      setStatus(draft.error, "error");
      return;
    }
    const holdsRequest = requestLock(createButton.className);
    if (holdsRequest) createButton.disabled = true;
    try {
      const job = await api.createReportSchedule(draft.body);
      $("#rs-name").value = "";
      setStatus(`"${job.name}" is scheduled ${job.cadence}; first run ${String(job.next_run_at ?? "").replace("T", " ").slice(0, 16)}.`, "success");
      await refresh();
    } catch (error) {
      setStatus(error?.message || "The schedule could not be created.", "error");
    } finally {
      if (holdsRequest) createButton.disabled = false;
    }
  });

  /* Run history. The list is asked for only when someone opens it — one request per
   * click, not one per row on every refresh — and every cell is textContent, so a
   * failure message from the server is text and never markup. */
  const historyHost = $("#rs-history");
  let historyRuns = [];
  let historyCadence = "";
  let historyJob = "";

  const showHistory = async (jobId, jobName, cadence = "") => {
    historyCadence = cadence;
    historyJob = String(jobId);
    try {
      const runs = await api.getReportScheduleRuns(jobId);
      historyRuns = Array.isArray(runs) ? runs : [];
      const summary = summariseRuns(runs);
      historyHost.replaceChildren();
      historyHost.hidden = false;

      const heading = document.createElement("h4");
      heading.textContent = "Run history — " + jobName;
      historyHost.appendChild(heading);

      const sentence = document.createElement("p");
      sentence.className = "rs-verdict rs-" + summary.verdict;
      sentence.textContent = summary.sentence;
      historyHost.appendChild(sentence);

      const age = newestRunAge(runs, new Date(), historyCadence);
      if (age.sentence) {
        const ageLine = document.createElement("p");
        ageLine.className = age.stale ? "rs-age rs-age-stale" : "rs-age";
        ageLine.textContent = age.sentence;
        historyHost.appendChild(ageLine);
      }

      if (summary.total === 0) return;

      const table = document.createElement("table");
      table.className = "data-table";
      const head = document.createElement("thead");
      const headRow = document.createElement("tr");
      for (const heading of ["Run", "Action"]) {
        const headCell = document.createElement("th");
        headCell.textContent = heading;
        headRow.appendChild(headCell);
      }
      head.appendChild(headRow);
      table.appendChild(head);

      const body = document.createElement("tbody");
      // Newest first: the run a reader is asking about is the one at the top.
      const shown = historyRuns.map((run, index) => ({ run, index })).reverse().slice(0, 10);
      for (const { run, index } of shown) {
        const row = document.createElement("tr");
        row.className = run?.status === "success" ? "rs-run-ok" : "rs-run-failed";
        const cell = document.createElement("td");
        cell.textContent = describeRun(run);
        row.appendChild(cell);
        const actionCell = document.createElement("td");
        if (run?.status !== "success") {
          const retry = document.createElement("button");
          retry.type = "button";
          retry.className = "rs-retry secondary";
          retry.textContent = "Retry";
          retry.dataset.job = String(jobId);
          retry.dataset.run = String(index);
          retry.dataset.name = jobName;
          actionCell.appendChild(retry);
        }
        row.appendChild(actionCell);
        body.appendChild(row);
      }
      table.appendChild(body);
      historyHost.appendChild(table);

      if (summary.total > 10) {
        const more = document.createElement("p");
        more.textContent = "Showing the newest 10 of " + summary.total + " recorded runs.";
        historyHost.appendChild(more);
      }
    } catch (error) {
      historyHost.replaceChildren();
      historyHost.hidden = false;
      const failure = document.createElement("p");
      failure.className = "status-box error";
      failure.textContent = error?.message || "The run history could not be read.";
      historyHost.appendChild(failure);
    }
  };

  /* Close the History panel and forget the runs it was holding — a deleted
   * schedule must not leave a panel behind whose Retry buttons fire nothing. */
  const closeHistory = () => {
    historyHost.hidden = true;
    historyHost.replaceChildren();
    historyRuns = [];
    historyJob = "";
  };

  /* Retry a failed run. It fires the same job through the same route Run now
   * uses, then says what changed against the run it replaces — a failure that
   * recurs with the same reason is a standing fault, not a new one. */
  historyHost.addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button || !button.classList.contains("rs-retry")) return;
    const jobId = button.dataset.job;
    const jobName = button.dataset.name || "this report";
    const previous = historyRuns[Number(button.dataset.run)];
    button.disabled = true;
    try {
      const fresh = await api.fireReportSchedule(jobId);
      const verdict = compareRetry(previous, fresh);
      setStatus(verdict.sentence, verdict.outcome === "filed" ? "success" : "error");
      await showHistory(jobId, jobName, historyCadence);
      await refresh();
    } catch (error) {
      setStatus(error?.message || "The retry failed.", "error");
    } finally {
      button.disabled = false;
    }
  });

  $("#rs-jobs").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const jobId = button.dataset.job;
    const jobName = button.closest("tr")?.querySelector("td")?.textContent || "this report";
    // A button that fires a request is held for as long as that request is in
    // flight, as the Retry button already was: a second click on a disabled
    // button dispatches nothing, so Run now cannot file the same report twice.
    const holdsRequest = requestLock(button.className);
    if (holdsRequest) button.disabled = true;
    try {
      if (button.classList.contains("rs-history")) {
        const cadence = button.closest("tr")?.querySelectorAll("td")?.[2]?.textContent || "";
        await showHistory(jobId, jobName, cadence);
        return;
      } else if (button.classList.contains("rs-run")) {
        const run = await api.fireReportSchedule(jobId);
        setStatus(describeRun(run), run.status === "success" ? "success" : "error");
        if (afterRowAction("run", historyJob, jobId) === "refresh-history") {
          await showHistory(jobId, jobName, historyCadence);
        }
      } else if (button.classList.contains("rs-toggle")) {
        const enabled = button.dataset.enabled !== "1";
        await api.updateReportSchedule(jobId, { enabled });
        setStatus(enabled ? "Schedule resumed." : "Schedule paused — the file it already wrote stays.", "success");
      } else if (button.classList.contains("rs-download")) {
        const blob = await api.downloadReportScheduleArtifact(jobId, button.dataset.artifact);
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = button.dataset.artifact;
        link.click();
        URL.revokeObjectURL(link.href);
        setStatus("Downloaded.", "success");
      } else if (button.classList.contains("rs-delete")) {
        const confirmed = await confirmDialog({
          title: "Delete this schedule",
          message: `Delete the schedule for "${jobName}"? The PDFs it has already filed are kept.`,
          confirmLabel: "Delete",
          danger: true,
        });
        if (!confirmed) return;
        await api.deleteReportSchedule(jobId);
        setStatus("Schedule deleted.", "success");
        if (afterRowAction("delete", historyJob, jobId) === "close-history") closeHistory();
      } else {
        return;
      }
      await refresh();
    } catch (error) {
      setStatus(error?.message || "The action failed.", "error");
    } finally {
      if (holdsRequest) button.disabled = false;
    }
  });

  await refresh();
}
