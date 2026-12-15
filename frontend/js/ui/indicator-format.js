/* The two halves of a rate, said in words.
 *
 * B128 gave every infection rate a `parts` report - the cases, the exposure it is
 * divided by, what that exposure counts, and the per-N the quotient is scaled by -
 * and the screen kept showing the quotient alone. So `0.0` per 1,000 ventilator-days
 * still read as a rate on the page, whether the ward had no infection or nobody was
 * ever on the ventilator. That is the difference this file exists to put on screen.
 *
 * It is deliberately a module with no imports and no DOM: the wording can be tested
 * by running it, rather than by reading it.
 */

const EXPOSURE_WORDS = {
  ventilator_days: "ventilator-days",
  catheter_days: "catheter-days",
  line_days: "line-days",
  procedures: "procedures",
};

function isNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

/** The name of what the denominator counts, in words a reader uses. */
export function exposureWords(name) {
  if (!name) return "exposure";
  return EXPOSURE_WORDS[name] || String(name).replace(/_/g, " ");
}

/**
 * "2 cases ÷ 1,240 ventilator-days", or "" when the indicator has no halves to show.
 * A missing exposure says so rather than becoming a zero: `null` is "the census was
 * never kept", and only the sentence can carry that.
 */
export function partsSentence(parts) {
  if (!parts || !isNumber(parts.cases)) return "";
  const cases = parts.cases;
  const caseWord = cases === 1 ? "case" : "cases";
  const what = exposureWords(parts.exposure_name);
  if (!isNumber(parts.exposure)) return `${cases.toLocaleString()} ${caseWord} ÷ no ${what} recorded`;
  return `${cases.toLocaleString()} ${caseWord} ÷ ${parts.exposure.toLocaleString()} ${what}`;
}

/**
 * What the value cell says when there is no value. A rate whose exposure is missing
 * is not "no data" - it is a denominator that was never counted, or was counted and
 * was empty, and the two are different sentences because they are different problems.
 */
export function noValueLabel(row) {
  const parts = row && row.parts;
  if (parts && isNumber(parts.cases)) {
    const what = exposureWords(parts.exposure_name);
    if (!isNumber(parts.exposure)) return `no ${what} recorded`;
    if (parts.exposure === 0) return `0 ${what}`;
  }
  return "no data";
}
