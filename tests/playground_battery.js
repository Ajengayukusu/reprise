"use strict";
/*
 * Differential battery runner for the playground port.
 * Reads a JSON battery on stdin:
 *   {"expand": [{dtstart, tzid, rrule, limit}...],
 *    "why":    [{dtstart, tzid, rrule, candidate}...],
 *    "reject": [{dtstart, tzid, rrule}...]}
 * Writes JSON results on stdout. Driven by tests/test_playground.py,
 * which computes the expected answers with the Python engine and
 * requires the JavaScript port to match exactly.
 */
const path = require("path");
const { expandPlayground, whyPlayground, comparePlayground } =
  require(
  path.join(__dirname, "..", "docs", "playground.js"));

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  const battery = JSON.parse(input);
  const output = { expand: [], why: [], reject: [], compare: [] };
  for (const item of battery.expand || []) {
    try {
      const result = expandPlayground(item);
      output.expand.push({
        occurrences: result.occurrences,
        trace_explanations: result.trace.map(
          (entry) => entry.explanation),
        generated: result.generated,
        end_reason: result.endReason,
        truncated: result.truncated,
      });
    } catch (err) {
      output.expand.push({ error: err.message });
    }
  }
  for (const item of battery.why || []) {
    try {
      const result = whyPlayground(item);
      output.why.push({
        status: result.status,
        reason: result.reason,
        explanation: result.explanation,
        instance: result.instance,
      });
    } catch (err) {
      output.why.push({ error: err.message });
    }
  }
  for (const item of battery.reject || []) {
    try {
      expandPlayground(item);
      output.reject.push({ error: null });
    } catch (err) {
      output.reject.push({ error: err.message });
    }
  }
  for (const item of battery.compare || []) {
    try {
      output.compare.push(comparePlayground(item.a, item.b));
    } catch (err) {
      output.compare.push({ error: err.message });
    }
  }
  process.stdout.write(JSON.stringify(output));
});
