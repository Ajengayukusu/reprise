"use strict";
/*
 * Runner for tests/test_attack.py: executes the playground hostile
 * battery exactly as the page button does, and exports a few
 * schedules through the browser ICS exporter so the Python test
 * can read them back with the Python parser and compare
 * occurrences. Writes JSON on stdout.
 */
const path = require("path");
const { runAttackBattery, scheduleToIcs, buildSchedule } = require(
  path.join(__dirname, "..", "docs", "playground.js"));

const battery = runAttackBattery();
const exports_ = [
  buildSchedule("2026-03-06T02:30", "FREQ=DAILY;COUNT=6",
    "America/New_York",
    { exdates: ["2026-03-09T02:30"], rdates: ["2026-03-12T02:30"] }),
  buildSchedule("2026-01-30T09:00", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
    "Asia/Jakarta", {}),
  buildSchedule("2024-02-29", "FREQ=YEARLY;COUNT=3", null, {}),
  buildSchedule("2026-11-01T00:00", "FREQ=HOURLY;COUNT=5",
    "America/New_York",
    { rdates: [{ text: "2026-11-01T01:30", tzid: "America/New_York" }] }),
].map(scheduleToIcs);

process.stdout.write(JSON.stringify({ battery, exports: exports_ }));
