"use strict";
/*
 * Shareable link checks for docs/playground.js.
 * Round trips, defaults, and hostile fragments. Driven by
 * tests/test_share_link.py; exits nonzero on the first failure and
 * prints a JSON summary on success.
 */
const assert = require("assert");
const path = require("path");
const {
  encodeShareState, decodeShareState, shareStateIssues,
  SHARE_DEFAULTS, expandPlayground, comparePlayground,
} = require(path.join(__dirname, "..", "docs", "playground.js"));

let checks = 0;
function eq(actual, expected, label) {
  checks += 1;
  assert.deepStrictEqual(actual, expected, label);
}
function ok(value, label) {
  checks += 1;
  assert.ok(value, label);
}

/* Defaults: clean URL, and every empty-ish fragment restores them. */
eq(encodeShareState(SHARE_DEFAULTS), "", "defaults encode to empty");
eq(encodeShareState({}), "", "missing fields encode to empty");
eq(encodeShareState(null), "", "null state encodes to empty");
for (const hash of ["", "#", "?", null, undefined, 123, {}]) {
  const { state, ignored } = decodeShareState(hash);
  eq(state, { ...SHARE_DEFAULTS }, "empty fragment gives defaults");
  eq(ignored, [], "empty fragment ignores nothing");
}

/* Only what differs from the defaults is carried. */
const oneChange = { ...SHARE_DEFAULTS,
  rrule: "FREQ=DAILY;INTERVAL=3;COUNT=12" };
const oneEncoded = encodeShareState(oneChange);
ok(oneEncoded.startsWith("rrule="), "single change is the rrule");
ok(!oneEncoded.includes("dtstart"), "default dtstart is omitted");
eq(decodeShareState("#" + oneEncoded).state, oneChange,
  "single change round trips");

/* Full case round trip: floating zone, exceptions, additions,
 * pasted .ics with newlines and special characters, why candidate,
 * and compare rule B. */
const full = {
  dtstart: "2026-03-06T02:30",
  tzid: "",
  rrule: "FREQ=DAILY;COUNT=4",
  exdate: "2026-03-07T02:30,2026-03-09T02:30",
  rdate: "2026-03-12T02:30",
  ics: "BEGIN:VEVENT\nSUMMARY:Payday #1 & more = yes; 100%\n" +
    "DTSTART;TZID=Asia/Jakarta:20260130T090000\n" +
    "RRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=4\nEND:VEVENT",
  candidate: "2026-03-08T02:30",
  dtstartB: "2026-01-25T09:00",
  rruleB: "FREQ=MONTHLY;BYMONTHDAY=25;COUNT=6",
};
const fullEncoded = encodeShareState(full);
ok(fullEncoded.includes("tz=&") || fullEncoded.endsWith("tz="),
  "floating zone is carried explicitly, not dropped to the default");
eq(decodeShareState(fullEncoded).state, full, "full case round trips");
eq(decodeShareState("#" + fullEncoded).state, full,
  "leading # is accepted");
eq(decodeShareState("https://example.test/reprise/#" + fullEncoded).state,
  full, "a whole pasted URL is accepted");
eq(decodeShareState(fullEncoded).ignored, [],
  "a clean link ignores nothing");

/* The restored case expands and compares identically to the typed
 * case, which is the point of sharing it. */
const restored = decodeShareState(fullEncoded).state;
const typed = { dtstart: full.dtstart, tzid: null, rrule: full.rrule,
  exdates: full.exdate.split(","), rdates: full.rdate.split(",") };
const fromLink = { dtstart: restored.dtstart,
  tzid: restored.tzid || null, rrule: restored.rrule,
  exdates: restored.exdate.split(","),
  rdates: restored.rdate.split(",") };
eq(expandPlayground(fromLink).occurrences,
  expandPlayground(typed).occurrences,
  "restored rule expands to the same occurrences");
eq(comparePlayground(fromLink,
    { dtstart: restored.dtstartB, tzid: null, rrule: restored.rruleB }),
  comparePlayground(typed,
    { dtstart: full.dtstartB, tzid: null, rrule: full.rruleB }),
  "restored compare rule B compares identically");

/* Hostile fragments: never throw, fall back or reject by name. */
let hostile = decodeShareState("#bogus=1&rrule=FREQ%3DDAILY%3BCOUNT%3D2");
eq(hostile.ignored, ["bogus"], "unknown parameter is named as ignored");
eq(hostile.state.rrule, "FREQ=DAILY;COUNT=2",
  "known parameters still restore beside an unknown one");

hostile = decodeShareState(
  "#rrule=FREQ%3DDAILY%3BCOUNT%3D2&rrule=FREQ%3DWEEKLY%3BCOUNT%3D9");
eq(hostile.state.rrule, "FREQ=DAILY;COUNT=2",
  "a repeated parameter keeps its first value");

for (const junk of ["#%%%=&&&", "#rrule=%E0%A4%A", "#=x&=", "####",
    "#" + "x".repeat(100000), "#rrule=" + "A".repeat(100000)]) {
  const result = decodeShareState(junk);
  ok(result && result.state && Array.isArray(result.ignored),
    "junk fragment decodes without throwing");
}
eq(decodeShareState("#rrule=" + "A".repeat(2001)).state.rrule,
  SHARE_DEFAULTS.rrule, "overlong rrule falls back to the default");
eq(decodeShareState("#rrule=" + "A".repeat(2001)).ignored, ["rrule"],
  "overlong rrule is named as ignored");
eq(decodeShareState("#ics=" + "A".repeat(8001)).state.ics, "",
  "overlong .ics falls back to empty");

hostile = decodeShareState(
  "#dtstart=2026-01-30T09%3A00%0A%00%1b%5B31m");
eq(hostile.state.dtstart, "2026-01-30T09:00[31m",
  "control characters are stripped from single line fields");
hostile = decodeShareState("#ics=BEGIN%3AVEVENT%0ADTSTART%3A20260130");
eq(hostile.state.ics, "BEGIN:VEVENT\nDTSTART:20260130",
  "newlines survive in the .ics field");

/* Values that fit but are invalid restore as typed and the engine
 * rejects them by name, exactly as if typed by hand. */
hostile = decodeShareState("#rrule=NOTARULE");
eq(hostile.state.rrule, "NOTARULE", "invalid rule restores as typed");
let named = null;
try {
  expandPlayground({ dtstart: hostile.state.dtstart,
    tzid: hostile.state.tzid, rrule: hostile.state.rrule });
} catch (err) {
  named = err.message;
}
ok(named && /^[A-Z]+:/.test(named),
  "invalid shared rule is rejected by name, got: " + named);

hostile = decodeShareState("#tz=Not%2FAZone");
eq(hostile.state.tzid, "Not/AZone", "unknown zone restores as typed");
named = null;
try {
  expandPlayground({ dtstart: hostile.state.dtstart,
    tzid: hostile.state.tzid, rrule: hostile.state.rrule });
} catch (err) {
  named = err.message;
}
ok(named && named.startsWith("TZID:"),
  "unknown shared zone is rejected by name, got: " + named);

/* Markup in a fragment stays a plain string value. The page assigns
 * it with .value and textContent only, never innerHTML. */
hostile = decodeShareState(
  "#rrule=" + encodeURIComponent("<script>alert(1)</script>"));
eq(hostile.state.rrule, "<script>alert(1)</script>",
  "markup restores as inert text");

/* Encoding a case too long for a link omits that field and says so,
 * instead of truncating it into a different case. */
const tooLong = { ...full, ics: "A".repeat(8001) };
eq(shareStateIssues(tooLong), ["ics"], "overlong field is reported");
const tooLongEncoded = encodeShareState(tooLong);
ok(!tooLongEncoded.includes("ics="), "overlong field is omitted");
eq(decodeShareState(tooLongEncoded).state.rrule, full.rrule,
  "the rest of the case still shares");
eq(shareStateIssues(full), [], "a normal case has no share issues");

process.stdout.write(JSON.stringify({ checks }) + "\n");
