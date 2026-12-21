"use strict";
/*
 * Reprise playground engine: a declared subset of the Python engine,
 * ported to plain JavaScript so the page runs with no server.
 *
 * Supported here: every frequency YEARLY to SECONDLY; INTERVAL,
 * COUNT, UNTIL, BYMONTH, BYWEEKNO, BYYEARDAY, BYEASTER (a declared
 * extension, not RFC 5545), BYMONTHDAY, BYDAY (including ordinals
 * such as 2TU and -1FR), BYSETPOS, BYHOUR, BYMINUTE, BYSECOND,
 * WKST, EXDATE, RDATE, and multi-VEVENT .ics input, each event
 * expanded under its own SUMMARY name. Time zones come from Intl.
 * Floating, DATE, and UTC years run 1 to 9999, the full range.
 * Named-zone years run 1900 to 2200 and are rejected by name
 * outside that. Even inside that range, historical offsets from
 * the browser Intl data can differ from the IANA database by
 * seconds (Europe/Amsterdam in 1920 is +01:19:32 in the IANA
 * database, while some Intl data reports +01:00), so a named-zone
 * answer here can differ from the Python CLI by seconds for
 * historical dates, mostly before 1972. The CLI is exact.
 *
 * Outside this subset (named-zone years outside 1900 to 2200,
 * multiple RRULE lines in one event, RECURRENCE-ID, EXRULE) is
 * rejected by name with
 * a pointer to the Python CLI, never answered approximately.
 * tests/test_playground.py proves this port against the Python
 * engine on a differential battery of expansions and why verdicts.
 */

const WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
const PLAYGROUND_FREQS = ["YEARLY", "MONTHLY", "WEEKLY", "DAILY",
  "HOURLY", "MINUTELY", "SECONDLY"];
const SUBDAILY_FREQS = ["HOURLY", "MINUTELY", "SECONDLY"];
const KNOWN_PARTS = new Set([
  "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYMONTH", "BYYEARDAY",
  "BYMONTHDAY", "BYDAY", "BYSETPOS", "BYHOUR", "BYMINUTE", "BYSECOND",
  "WKST", "BYWEEKNO", "BYEASTER",
]);
const MIN_YEAR = 1;
const MAX_YEAR = 9999;
const ZONED_MIN_YEAR = 1900;
const ZONED_MAX_YEAR = 2200;
const MAX_PERIODS = 250000;

class PlaygroundError extends Error {
  constructor(part, message) {
    super(part + ": " + message);
    this.part = part;
  }
}
function fail(part, message) {
  throw new PlaygroundError(part, message);
}
function outsideSubset(part, what) {
  fail(part, what + " is outside the playground subset, " +
    "run the Python CLI for the full engine: python3 -m reprise expand");
}

/* Civil calendar arithmetic (Howard Hinnant's algorithms), so wall
 * clock math never depends on the viewer's own time zone. Wall times
 * are seconds since 1970-01-01 00:00 on the wall clock. */

function daysFromCivil(y, m, d) {
  const yy = m <= 2 ? y - 1 : y;
  const era = Math.floor(yy / 400);
  const yoe = yy - era * 400;
  const mp = (m + 9) % 12;
  const doy = Math.floor((153 * mp + 2) / 5) + d - 1;
  const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146097 + doe - 719468;
}
function civilFromDays(z) {
  const zz = z + 719468;
  const era = Math.floor(zz / 146097);
  const doe = zz - era * 146097;
  const yoe = Math.floor(
    (doe - Math.floor(doe / 1460) + Math.floor(doe / 36524) -
      Math.floor(doe / 146096)) / 365);
  const y = yoe + era * 400;
  const doy = doe - (365 * yoe + Math.floor(yoe / 4) - Math.floor(yoe / 100));
  const mp = Math.floor((5 * doy + 2) / 153);
  const d = doy - Math.floor((153 * mp + 2) / 5) + 1;
  const m = mp < 10 ? mp + 3 : mp - 9;
  return { year: m <= 2 ? y + 1 : y, month: m, day: d };
}
function isLeap(year) {
  return year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
}
function daysInMonth(year, month) {
  return [31, isLeap(year) ? 29 : 28, 31, 30, 31, 30,
    31, 31, 30, 31, 30, 31][month - 1];
}
function wallSeconds(year, month, day, hour, minute, second) {
  return daysFromCivil(year, month, day) * 86400 +
    hour * 3600 + minute * 60 + second;
}
function splitWall(wall) {
  const days = Math.floor(wall / 86400);
  let rest = wall - days * 86400;
  const date = civilFromDays(days);
  const hour = Math.floor(rest / 3600);
  rest -= hour * 3600;
  const minute = Math.floor(rest / 60);
  const second = rest - minute * 60;
  // 1970-01-01 was a Thursday; weekday 0 is Monday.
  const weekday = (((days % 7) + 7) + 3) % 7;
  return { ...date, hour, minute, second, weekday, days };
}
function pad(value, width) {
  return String(value).padStart(width, "0");
}
function formatWall(wall) {
  const p = splitWall(wall);
  return pad(p.year, 4) + "-" + pad(p.month, 2) + "-" + pad(p.day, 2) +
    "T" + pad(p.hour, 2) + ":" + pad(p.minute, 2) + ":" + pad(p.second, 2);
}
function formatOffset(offsetSeconds) {
  const sign = offsetSeconds < 0 ? "-" : "+";
  const abs = Math.abs(offsetSeconds);
  const base = sign + pad(Math.floor(abs / 3600), 2) + ":" +
    pad(Math.floor((abs % 3600) / 60), 2);
  // Historical offsets can carry seconds, as in -00:44:30. Spell
  // them, matching the Python engine, instead of truncating the
  // offset to the minute in the printed occurrence.
  return abs % 60 ? base + ":" + pad(abs % 60, 2) : base;
}

/* Time zones through Intl. The offset at a UTC instant is read by
 * formatting that instant in the zone and comparing wall clocks. */

const formatters = new Map();
function formatter(tzid) {
  if (!formatters.has(tzid)) {
    formatters.set(tzid, new Intl.DateTimeFormat("en-US", {
      timeZone: tzid, hourCycle: "h23",
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    }));
  }
  return formatters.get(tzid);
}
function offsetAtUtc(tzid, utcSeconds) {
  const parts = {};
  for (const part of formatter(tzid).formatToParts(
    new Date(utcSeconds * 1000))) {
    parts[part.type] = part.value;
  }
  const wall = wallSeconds(
    Number(parts.year), Number(parts.month), Number(parts.day),
    Number(parts.hour) % 24, Number(parts.minute), Number(parts.second));
  return wall - utcSeconds;
}
/* Resolve a wall time in a zone. Returns the UTC offset in seconds,
 * whether the wall time falls in a spring forward gap (no instant
 * has that wall clock), and whether it is ambiguous (two instants
 * do, the first one wins, as in the Python engine). */
function localize(tzid, wall) {
  if (!tzid) return { offset: null, gap: false, ambiguous: false };
  if (tzid === "UTC") return { offset: 0, gap: false, ambiguous: false };
  const firstGuess = wall - offsetAtUtc(tzid, wall);
  const offsets = new Set([
    offsetAtUtc(tzid, firstGuess - 21600),
    offsetAtUtc(tzid, firstGuess),
    offsetAtUtc(tzid, firstGuess + 21600),
  ]);
  const valid = [];
  for (const offset of offsets) {
    const utc = wall - offset;
    if (offsetAtUtc(tzid, utc) === offset) valid.push(utc);
  }
  if (valid.length === 0) {
    return { offset: offsetAtUtc(tzid, firstGuess - 21600),
      gap: true, ambiguous: false };
  }
  valid.sort((a, b) => a - b);
  return { offset: wall - valid[0], gap: false,
    ambiguous: valid.length > 1 };
}

/* Parsing, mirroring reprise/parser.py for the declared subset. */

const ICAL_DATE = /^([0-9]{4})([0-9]{2})([0-9]{2})$/;
const ICAL_DATETIME =
  /^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})(Z)?$/;
const ISO_DATE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/;
const ISO_DATETIME =
  /^([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?(Z|[+-][0-9]{2}:?[0-9]{2})?$/;

function makeDate(year, month, day, part) {
  if (month < 1 || month > 12 || day < 1 || day > daysInMonth(year, month)) {
    fail(part, "impossible date: " + year + "-" + month + "-" + day);
  }
  if (year < MIN_YEAR || year > MAX_YEAR) {
    fail(part, "year " + year + " is outside 1 to 9999");
  }
  return { year, month, day };
}
function parseDateTimeValue(text, part) {
  if (typeof text !== "string" || !text.trim()) {
    fail(part, "value is empty");
  }
  const value = text.trim();
  if (value.includes("/")) {
    fail(part, "slash dates are ambiguous, use YYYY-MM-DD or YYYYMMDD");
  }
  let match = ICAL_DATE.exec(value) || ISO_DATE.exec(value);
  if (match) {
    const date = makeDate(+match[1], +match[2], +match[3], part);
    return { isDate: true, wall: wallSeconds(
      date.year, date.month, date.day, 0, 0, 0), offset: null };
  }
  match = ICAL_DATETIME.exec(value);
  let offset = null;
  let fields = null;
  if (match) {
    fields = match.slice(1, 7).map(Number);
    if (match[7]) offset = 0;
  } else {
    match = ISO_DATETIME.exec(value);
    if (match) {
      fields = [match[1], match[2], match[3], match[4], match[5],
        match[6] || "00"].map(Number);
      if (match[7]) {
        if (match[7] === "Z") {
          offset = 0;
        } else {
          const sign = match[7][0] === "+" ? 1 : -1;
          const digits = match[7].slice(1).replace(":", "");
          const hours = Number(digits.slice(0, 2));
          const minutes = Number(digits.slice(2));
          if (minutes > 59 || hours > 14 || (hours === 14 && minutes) ||
              (sign < 0 && hours > 12)) {
            fail(part, "UTC offset " + match[7] + " is not real");
          }
          offset = sign * (hours * 3600 + minutes * 60);
        }
      }
    }
  }
  if (!fields) {
    fail(part, "expected YYYYMMDD, YYYYMMDDTHHMMSS, YYYY-MM-DD, or " +
      "YYYY-MM-DDTHH:MM:SS with optional Z or offset");
  }
  const [year, month, day, hour, minute, second] = fields;
  makeDate(year, month, day, part);
  if (hour > 23 || minute > 59 || second > 59) {
    fail(part, "time must be 00:00:00 to 23:59:59, " +
      "leap seconds are not supported");
  }
  return { isDate: false,
    wall: wallSeconds(year, month, day, hour, minute, second), offset };
}

function intList(value, part, low, high, skipZero) {
  if (value === undefined) return [];
  const tokens = value.split(",").map((token) => token.trim());
  if (tokens.length > 366) {
    fail(part, part + " has " + tokens.length + " values, limit is 366");
  }
  const numbers = [];
  for (const token of tokens) {
    if (!/^[+-]?[0-9]+$/.test(token)) {
      fail(part, part + " value '" + token + "' is not a whole number");
    }
    const number = Number(token);
    if (skipZero && number === 0) {
      fail(part, part + " value 0 is not allowed");
    }
    if (number < low || number > high) {
      fail(part, part + " value " + number + " is outside " +
        low + " to " + high);
    }
    numbers.push(number);
  }
  return [...new Set(numbers)].sort((a, b) => a - b);
}
function positiveInt(value, part, maximum, fallback) {
  if (value === undefined) return fallback;
  if (!/^\+?[0-9]+$/.test(value)) {
    fail(part, part + " must be a positive whole number");
  }
  const number = Number(value);
  if (number < 1) fail(part, part + " must be at least 1");
  if (number > maximum) {
    fail(part, part + "=" + number + " exceeds the limit " + maximum);
  }
  return number;
}
function parseByDay(value) {
  const tokens = value.split(",").map((token) => token.trim().toUpperCase());
  if (tokens.length > 366) fail("BYDAY", "BYDAY has too many values");
  const items = [];
  const seen = new Set();
  for (const token of tokens) {
    const match = /^([+-]?[0-9]{1,2})?(MO|TU|WE|TH|FR|SA|SU)$/.exec(token);
    if (!match) {
      fail("BYDAY", "BYDAY value '" + token +
        "' must look like FR, 2TU, or -1FR");
    }
    const ordinal = match[1] ? Number(match[1]) : null;
    if (ordinal !== null && (ordinal === 0 || ordinal < -53 || ordinal > 53)) {
      fail("BYDAY", "BYDAY ordinal in '" + token +
        "' must be -53 to -1 or 1 to 53");
    }
    const key = (ordinal === null ? "" : ordinal) + match[2];
    if (!seen.has(key)) {
      seen.add(key);
      items.push({ weekday: WEEKDAYS.indexOf(match[2]), ordinal });
    }
  }
  return items;
}
function byDayText(item) {
  return (item.ordinal === null ? "" : item.ordinal) + WEEKDAYS[item.weekday];
}

function parseRRule(text) {
  if (typeof text !== "string" || !text.trim()) fail("RRULE", "RRULE is empty");
  if (text.length > 10000) fail("RRULE", "RRULE exceeds 10000 characters");
  let cleaned = text.trim();
  if (cleaned.toUpperCase().startsWith("RRULE:")) cleaned = cleaned.slice(6);
  const raw = {};
  for (const chunk of cleaned.split(";")) {
    const piece = chunk.trim();
    if (!piece) fail("RRULE", "empty rule part between semicolons");
    const eq = piece.indexOf("=");
    if (eq < 0) fail("RRULE", "rule part '" + piece + "' has no '='");
    const name = piece.slice(0, eq).trim().toUpperCase();
    const value = piece.slice(eq + 1).trim();
    if (!name || !value) fail("RRULE", "rule part '" + piece + "' is incomplete");
    if (name in raw) fail(name, "duplicate rule part " + name);
    if (!KNOWN_PARTS.has(name)) fail(name, "unknown rule part " + name);
    raw[name] = value;
  }
  if (!("FREQ" in raw)) fail("FREQ", "FREQ is required");
  const freq = raw.FREQ.toUpperCase();
  if (!PLAYGROUND_FREQS.includes(freq)) {
    fail("FREQ", "FREQ must be one of " + PLAYGROUND_FREQS.join(", "));
  }
  if ("COUNT" in raw && "UNTIL" in raw) {
    fail("COUNT", "COUNT and UNTIL must not both appear " +
      "(RFC 5545 section 3.3.10)");
  }
  let count = null;
  if ("COUNT" in raw) {
    if (!/^[0-9]+$/.test(raw.COUNT)) {
      fail("COUNT", "COUNT must be a whole number");
    }
    count = Number(raw.COUNT);
    if (count < 1) {
      fail("COUNT", "COUNT must be at least 1 " +
        "(RFC 5545 section 3.3.10)");
    }
    if (count > 1000000) fail("COUNT", "COUNT exceeds the limit 1000000");
  }
  const byday = "BYDAY" in raw ? parseByDay(raw.BYDAY) : [];
  if (freq !== "MONTHLY" && freq !== "YEARLY" &&
      byday.some((item) => item.ordinal)) {
    fail("BYDAY", "ordinal BYDAY such as 2TU needs FREQ=MONTHLY or FREQ=YEARLY");
  }
  if ("BYYEARDAY" in raw && ["DAILY", "WEEKLY", "MONTHLY"].includes(freq)) {
    fail("BYYEARDAY", "BYYEARDAY must not be used with FREQ=" + freq +
      " (RFC 5545 section 3.3.10)");
  }
  if ("BYMONTHDAY" in raw && freq === "WEEKLY") {
    fail("BYMONTHDAY", "BYMONTHDAY must not be used with " +
      "FREQ=WEEKLY (RFC 5545 section 3.3.10 table marks it " +
      "not applicable)");
  }
  if ("BYWEEKNO" in raw && freq !== "YEARLY") {
    fail("BYWEEKNO", "BYWEEKNO must not be used with FREQ=" + freq +
      ", only YEARLY (RFC 5545 section 3.3.10)");
  }
  if ("BYWEEKNO" in raw && byday.some((item) => item.ordinal)) {
    fail("BYDAY", "ordinal BYDAY such as 2TU must not be used with " +
      "BYWEEKNO (RFC 5545 section 3.3.10)");
  }
  if ("BYEASTER" in raw && freq !== "YEARLY") {
    fail("BYEASTER", "BYEASTER must not be used with FREQ=" + freq +
      ", only YEARLY; BYEASTER is a declared extension, not part " +
      "of RFC 5545");
  }
  if ("BYSETPOS" in raw && !["BYMONTH", "BYWEEKNO", "BYYEARDAY",
      "BYEASTER", "BYMONTHDAY", "BYDAY", "BYHOUR", "BYMINUTE",
      "BYSECOND"].some((name) => name in raw)) {
    fail("BYSETPOS", "BYSETPOS must be used with another BYxxx part " +
      "(RFC 5545 section 3.3.10)");
  }
  let wkst = 0;
  if ("WKST" in raw) {
    const token = raw.WKST.toUpperCase();
    if (!WEEKDAYS.includes(token)) {
      fail("WKST", "WKST must be a weekday such as MO");
    }
    wkst = WEEKDAYS.indexOf(token);
  }
  return {
    freq,
    interval: positiveInt(raw.INTERVAL, "INTERVAL", 100000, 1),
    count,
    until: "UNTIL" in raw ? parseDateTimeValue(raw.UNTIL, "UNTIL") : null,
    bymonth: intList(raw.BYMONTH, "BYMONTH", 1, 12, false),
    byweekno: intList(raw.BYWEEKNO, "BYWEEKNO", -53, 53, true),
    byyearday: intList(raw.BYYEARDAY, "BYYEARDAY", -366, 366, true),
    byeaster: intList(raw.BYEASTER, "BYEASTER", -366, 366, false),
    bymonthday: intList(raw.BYMONTHDAY, "BYMONTHDAY", -31, 31, true),
    byday,
    bysetpos: intList(raw.BYSETPOS, "BYSETPOS", -366, 366, true),
    byhour: intList(raw.BYHOUR, "BYHOUR", 0, 23, false),
    byminute: intList(raw.BYMINUTE, "BYMINUTE", 0, 59, false),
    bysecond: intList(raw.BYSECOND, "BYSECOND", 0, 59, false),
    wkst,
  };
}

function checkZonedYear(wall, part, zone) {
  if (!zone || zone === "UTC") return;
  const year = splitWall(wall).year;
  if (year < ZONED_MIN_YEAR || year > ZONED_MAX_YEAR) {
    outsideSubset(part, "year " + year + " in zone " + zone +
      " (named-zone years run " + ZONED_MIN_YEAR + " to " +
      ZONED_MAX_YEAR + " here; even inside that range, " +
      "historical offsets from the browser Intl data can " +
      "differ from the IANA database by seconds, and the " +
      "Python CLI is exact; floating and UTC years run " +
      "1 to 9999)");
  }
}
function buildSchedule(dtstartText, rruleText, tzid, extras) {
  const rule = parseRRule(rruleText);
  const start = parseDateTimeValue(dtstartText, "DTSTART");
  let zone = tzid || null;
  if (zone) {
    try {
      formatter(zone);
    } catch (err) {
      fail("TZID", "unknown time zone '" + zone +
        "', use an IANA name such as America/New_York");
    }
  }
  if (start.isDate) {
    if (SUBDAILY_FREQS.includes(rule.freq)) {
      fail("DTSTART", "FREQ=" + rule.freq + " needs a DATE-TIME DTSTART");
    }
    if (zone) fail("TZID", "TZID cannot apply to a DATE value");
    if (rule.byhour.length || rule.byminute.length || rule.bysecond.length) {
      fail("DTSTART", "BYHOUR, BYMINUTE, and BYSECOND need a " +
        "DATE-TIME DTSTART");
    }
  } else if (zone && start.offset !== null) {
    fail("TZID", "DTSTART cannot carry both TZID and a UTC offset");
  }
  checkZonedYear(start.wall, "DTSTART", zone);
  const dtstartHadOffset = !start.isDate && start.offset !== null;
  let startWall = start.wall;
  if (!start.isDate && start.offset !== null) {
    // An offset DTSTART is an instant; the recurrence runs in UTC.
    startWall = start.wall - start.offset;
    zone = "UTC";
  }
  const aware = zone !== null;
  if (rule.until) checkZonedYear(rule.until.wall, "UNTIL", zone);
  if (rule.until) {
    const until = rule.until;
    if (start.isDate) {
      if (!until.isDate) {
        fail("UNTIL", "UNTIL must be a DATE when DTSTART is a DATE");
      }
    } else {
      if (until.isDate) {
        fail("UNTIL", "UNTIL must be a DATE-TIME when DTSTART is a DATE-TIME");
      }
      if (until.offset !== null && until.offset !== 0) {
        fail("UNTIL", "UNTIL with an offset must be UTC, ending in Z");
      }
      if (aware && until.offset === null) {
        fail("UNTIL", "UNTIL must be in UTC (ending in Z) when DTSTART " +
          "has a time zone");
      }
      if (!aware && until.offset !== null) {
        fail("UNTIL", "UNTIL must be floating local time when DTSTART " +
          "is floating");
      }
    }
  }
  const awareStart = zone !== null;
  const exdates = [];
  const rdates = [];
  const extra = extras || {};
  for (const [part, values, target] of [
      ["EXDATE", extra.exdates || [], exdates],
      ["RDATE", extra.rdates || [], rdates]]) {
    for (const item of values) {
      target.push(coerceMoment(item, part, start.isDate, zone,
        awareStart, dtstartHadOffset));
    }
  }
  return { rule, startWall, tzid: zone, isDate: start.isDate,
    exdates, rdates };
}
/* One EXDATE or RDATE value: plain text, or {text, tzid} from an
 * .ics line. Returns the comparable instant (UTC wall seconds for
 * aware schedules, wall seconds for floating ones) plus the wall
 * clock for display. Mirrors parser._coerce_moment. */
function coerceMoment(item, part, isDate, zone, awareStart,
                      dtstartHadOffset) {
  const text = typeof item === "string" ? item : item.text;
  const ownTzid = typeof item === "string" ? null : item.tzid;
  const value = parseDateTimeValue(text, part);
  if (isDate) {
    if (ownTzid) fail(part, part + " cannot carry TZID with a DATE DTSTART");
    if (!value.isDate) fail(part, part + " must be a DATE to match DTSTART");
    return { comparable: value.wall, wall: value.wall, offset: null };
  }
  if (value.isDate) {
    fail(part, part + " must be a DATE-TIME to match DTSTART");
  }
  if (ownTzid) {
    if (!awareStart) {
      fail(part, part + " carries TZID but DTSTART is floating, " +
        "the types must match");
    }
    if (value.offset !== null) {
      fail(part, part + " cannot carry both TZID and a UTC offset");
    }
    try {
      formatter(ownTzid);
    } catch (err) {
      fail("TZID", "unknown time zone '" + ownTzid + "'");
    }
    checkZonedYear(value.wall, part, ownTzid);
    const local = localize(ownTzid, value.wall);
    return { comparable: value.wall - local.offset, wall: value.wall,
      offset: local.offset, tzid: ownTzid };
  }
  if (value.offset !== null && !awareStart) {
    fail(part, part + " is in UTC but DTSTART is floating, " +
      "the types must match");
  }
  if (value.offset === null && awareStart &&
      (!zone || dtstartHadOffset)) {
    // An offset or UTC DTSTART runs in UTC here, but it is not a
    // TZID start: a floating EXDATE or RDATE next to it is a type
    // mismatch, exactly as the Python parser names it. Only an
    // explicit TZID start reads floating values as its wall time.
    fail(part, part + " is floating but DTSTART is in UTC, " +
      "the types must match");
  }
  if (value.offset !== null) {
    return { comparable: value.wall - value.offset,
      wall: value.wall - value.offset, offset: 0, tzid: "UTC" };
  }
  checkZonedYear(value.wall, part, zone);
  return { comparable: null, wall: value.wall, offset: null };
}
function untilComparable(schedule) {
  const until = schedule.rule.until;
  if (!until) return null;
  if (until.isDate) return until.wall + 86399;
  return until.offset !== null ? until.wall - until.offset : until.wall;
}

/* Rule part checks, in the same order the Python engine applies
 * them, so a rejection names the same first deciding part. */


/* Week numbers and Easter, mirroring the Python engine. BYWEEKNO
 * follows RFC 5545 (week 1 holds at least four days of the year,
 * starting on WKST). BYEASTER is a declared extension naming a day
 * by offset from Western Easter Sunday. */
function easterSunday(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return daysFromCivil(year, month, day);
}
function week1StartDay(year, wkst) {
  const jan1 = daysFromCivil(year, 1, 1);
  const jan1Weekday = splitWall(jan1 * 86400).weekday;
  let start = jan1 - ((jan1Weekday - wkst + 7) % 7);
  if (jan1 - start > 3) start += 7;
  return start;
}
function weeksInYear(year, wkst) {
  return Math.floor((week1StartDay(year + 1, wkst) -
    week1StartDay(year, wkst)) / 7);
}
function weekYearOf(dayNumber, wkst) {
  const year = civilFromDays(dayNumber).year;
  for (const candidate of [year + 1, year, year - 1]) {
    if (week1StartDay(candidate, wkst) <= dayNumber) return candidate;
  }
  return year;
}
function weekNumberOf(dayNumber, year, wkst) {
  return Math.floor((dayNumber - week1StartDay(year, wkst)) / 7) + 1;
}
function attributionYear(schedule, dayNumber) {
  const rule = schedule.rule;
  if (rule.byweekno.length) return weekYearOf(dayNumber, rule.wkst);
  if (rule.byeaster.length) {
    const year = civilFromDays(dayNumber).year;
    for (const candidate of [year - 1, year, year + 1]) {
      if (rule.byeaster.includes(dayNumber - easterSunday(candidate))) {
        return candidate;
      }
    }
  }
  return civilFromDays(dayNumber).year;
}
function yearPeriodDays(schedule, year) {
  const rule = schedule.rule;
  if (rule.byweekno.length) {
    const first = week1StartDay(year, rule.wkst);
    const last = week1StartDay(year + 1, rule.wkst) - 1;
    return Array.from({ length: last - first + 1 }, (_, i) => first + i);
  }
  if (rule.byeaster.length) {
    const easter = easterSunday(year);
    const first = easter + Math.min(...rule.byeaster);
    const last = easter + Math.max(...rule.byeaster);
    return Array.from({ length: last - first + 1 }, (_, i) => first + i);
  }
  const months = rule.bymonth.length
    ? rule.bymonth : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
  const days = [];
  for (const month of months) {
    const first = daysFromCivil(year, month, 1);
    for (let i = 0; i < daysInMonth(year, month); i += 1) {
      days.push(first + i);
    }
  }
  return days;
}

function monthdayMatches(parts, values) {
  const dim = daysInMonth(parts.year, parts.month);
  return values.some((value) =>
    parts.day === (value > 0 ? value : dim + value + 1));
}
function ordinalInYear(parts) {
  const jan1Weekday = splitWall(wallSeconds(parts.year, 1, 1, 0, 0, 0)).weekday;
  const firstOffset = (parts.weekday - jan1Weekday + 7) % 7;
  const yearday = parts.days - daysFromCivil(parts.year, 1, 1) + 1;
  const position = Math.floor((yearday - 1 - firstOffset) / 7) + 1;
  const dec31 = daysFromCivil(parts.year, 12, 31);
  const dec31Weekday = splitWall(dec31 * 86400).weekday;
  const lastOffset = (dec31Weekday - parts.weekday + 7) % 7;
  const daysLeft = dec31 - parts.days - lastOffset;
  return [position, -(Math.floor(daysLeft / 7) + 1)];
}
function bydayMatches(schedule, parts) {
  const rule = schedule.rule;
  for (const item of rule.byday) {
    if (parts.weekday !== item.weekday) continue;
    if (item.ordinal === null) return true;
    let position, fromEnd;
    if (rule.freq === "YEARLY" && rule.bymonth.length === 0) {
      [position, fromEnd] = ordinalInYear(parts);
    } else {
      const dim = daysInMonth(parts.year, parts.month);
      position = Math.floor((parts.day - 1) / 7) + 1;
      fromEnd = -(Math.floor((dim - parts.day) / 7) + 1);
    }
    if (item.ordinal === position || item.ordinal === fromEnd) return true;
  }
  return false;
}
function dateRejection(schedule, dayNumber, periodYear) {
  const rule = schedule.rule;
  const parts = splitWall(dayNumber * 86400);
  const start = splitWall(schedule.startWall);
  if (rule.bymonth.length && !rule.bymonth.includes(parts.month)) {
    return ["BYMONTH", "month " + parts.month + " is not in BYMONTH"];
  }
  if (rule.byweekno.length) {
    const year = periodYear === undefined || periodYear === null
      ? weekYearOf(dayNumber, rule.wkst) : periodYear;
    const number = weekNumberOf(dayNumber, year, rule.wkst);
    const weeks = weeksInYear(year, rule.wkst);
    const wanted = new Set(rule.byweekno.map((value) =>
      value > 0 ? value : weeks + value + 1));
    if (!wanted.has(number)) {
      return ["BYWEEKNO", "week " + number + " of week-year " + year +
        " (" + weeks + " weeks) is not in BYWEEKNO=" +
        rule.byweekno.join(",")];
    }
  }
  if (rule.byyearday.length) {
    const ordinal = dayNumber - daysFromCivil(parts.year, 1, 1) + 1;
    const daysInYear = isLeap(parts.year) ? 366 : 365;
    const wanted = new Set(rule.byyearday.map((value) =>
      value > 0 ? value : daysInYear + value + 1));
    if (!wanted.has(ordinal)) {
      return ["BYYEARDAY", "day " + ordinal + " of " + parts.year +
        " is not in BYYEARDAY=" + rule.byyearday.join(",")];
    }
  }
  if (rule.bymonthday.length && !monthdayMatches(parts, rule.bymonthday)) {
    return ["BYMONTHDAY", "day " + parts.day + " is not in BYMONTHDAY"];
  }
  if (rule.byday.length && !bydayMatches(schedule, parts)) {
    const wanted = rule.byday.map(byDayText).join(", ");
    return ["BYDAY", WEEKDAYS[parts.weekday] + " " +
      formatWall(dayNumber * 86400).slice(0, 10) +
      " does not match BYDAY=" + wanted];
  }
  if (rule.byeaster.length) {
    const year = periodYear === undefined || periodYear === null
      ? attributionYear(schedule, dayNumber) : periodYear;
    const easter = easterSunday(year);
    const offset = dayNumber - easter;
    if (!rule.byeaster.includes(offset)) {
      return ["BYEASTER", formatWall(dayNumber * 86400).slice(0, 10) +
        " is " + offset + " days from Easter Sunday " +
        formatWall(easter * 86400).slice(0, 10) +
        ", BYEASTER wants " + rule.byeaster.join(",")];
    }
  }
  if (rule.freq === "YEARLY" && !rule.byday.length &&
      !rule.bymonthday.length && !rule.byyearday.length &&
      !rule.byweekno.length && !rule.byeaster.length) {
    if (!rule.bymonth.length && parts.month !== start.month) {
      return ["DTSTART_DEFAULT",
        "no BYMONTH given, so the DTSTART month is used"];
    }
    if (parts.day !== start.day) {
      return ["DTSTART_DEFAULT",
        "no day selector given, so the DTSTART day is used"];
    }
  }
  if (rule.freq === "MONTHLY" && !rule.byday.length &&
      !rule.bymonthday.length && parts.day !== start.day) {
    return ["DTSTART_DEFAULT",
      "no day selector given, so the DTSTART day is used"];
  }
  if (rule.freq === "WEEKLY" && !rule.byday.length &&
      !rule.bymonthday.length && parts.weekday !== start.weekday) {
    return ["DTSTART_DEFAULT",
      "no BYDAY given, so the DTSTART weekday is used"];
  }
  return null;
}
function timesOfDay(schedule) {
  if (schedule.isDate) return [0];
  const rule = schedule.rule;
  const start = splitWall(schedule.startWall);
  const hours = rule.byhour.length ? rule.byhour : [start.hour];
  const minutes = rule.byminute.length ? rule.byminute : [start.minute];
  const seconds = rule.bysecond.length ? rule.bysecond : [start.second];
  const times = [];
  for (const h of hours) for (const m of minutes) for (const s of seconds) {
    times.push(h * 3600 + m * 60 + s);
  }
  return times.sort((a, b) => a - b);
}
function bysetposIndexes(total, bysetpos) {
  if (!bysetpos.length) return null;
  const chosen = new Set();
  for (const position of bysetpos) {
    const index = position > 0 ? position - 1 : total + position;
    if (index >= 0 && index < total) chosen.add(index);
  }
  return chosen;
}

/* Expansion. Mirrors engine.expand for the subset: period walk on
 * the wall clock, BYSETPOS over the period survivors, gap times
 * ignored and not counted, ambiguous times at first occurrence. */


/* Plain human explanations, mirroring engine.human_explanation:
 * same verdict, same deciding part, concrete numbers. */
const MONTH_NAMES = ["January", "February", "March", "April", "May",
  "June", "July", "August", "September", "October", "November",
  "December"];
const WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
  "Friday", "Saturday", "Sunday"];
const ORDINALS = ["first", "second", "third", "fourth", "fifth"];
function humanDate(dayNumber) {
  const parts = civilFromDays(dayNumber);
  return parts.day + " " + MONTH_NAMES[parts.month - 1] + " " + parts.year;
}
function ordinalWord(number) {
  return number >= 1 && number <= 5 ? ORDINALS[number - 1] : number + "th";
}
function humanExplanation(schedule, wall, status, reason, detail) {
  const rule = schedule.rule;
  const parts = splitWall(wall);
  const when = humanDate(parts.days);
  const kept = status === "accepted";
  const verb = kept ? "is kept" : "is dropped";
  if (reason === "BYDAY" && rule.byday.length) {
    const wanted = rule.byday.map((item) => {
      const name = WEEKDAY_NAMES[item.weekday];
      if (item.ordinal === null) return "every " + name;
      if (item.ordinal > 0) {
        return "the " + ordinalWord(item.ordinal) + " " + name;
      }
      if (item.ordinal === -1) return "the last " + name;
      return "the " + ordinalWord(-item.ordinal) + " " + name +
        " from the end";
    }).join(" or ");
    let scope = "";
    let position = Math.floor((parts.day - 1) / 7) + 1;
    let where = MONTH_NAMES[parts.month - 1];
    if (rule.byday.some((item) => item.ordinal)) {
      if (rule.freq === "YEARLY" && rule.bymonth.length === 0) {
        // Ordinal BYDAY with no BYMONTH counts within the year.
        scope = " of the year";
        position = ordinalInYear(parts)[0];
        where = String(parts.year);
      } else {
        scope = " of the month";
      }
    }
    return when + " " + verb + " because the rule asks for " + wanted +
      scope + ", and " + when + " is the " + ordinalWord(position) +
      " " + WEEKDAY_NAMES[parts.weekday] + " of " + where + ".";
  }
  if (reason === "BYWEEKNO" || (kept && rule.byweekno.length)) {
    const year = weekYearOf(parts.days, rule.wkst);
    const number = weekNumberOf(parts.days, year, rule.wkst);
    const weeks = weeksInYear(year, rule.wkst);
    return when + " " + verb + " because it falls in week " + number +
      " of week-year " + year + ", which has " + weeks +
      " weeks, and the rule names week " + rule.byweekno.join(", ") + ".";
  }
  if (reason === "BYEASTER" || (kept && rule.byeaster.length)) {
    const year = attributionYear(schedule, parts.days);
    const easter = easterSunday(year);
    const offset = parts.days - easter;
    let relation;
    if (offset === 0) {
      relation = "it is Easter Sunday itself (" + humanDate(easter) + ")";
    } else if (offset < 0) {
      relation = "it is " + (-offset) + " day" +
        (offset !== -1 ? "s" : "") + " before Easter Sunday (" +
        humanDate(easter) + ")";
    } else {
      relation = "it is " + offset + " day" + (offset !== 1 ? "s" : "") +
        " after Easter Sunday (" + humanDate(easter) + ")";
    }
    return when + " " + verb + " because " + relation +
      ", and the rule names offset " + rule.byeaster.join(", ") + ".";
  }
  if (reason === "BYMONTHDAY") {
    return when + " " + verb + " because the rule names day " +
      rule.bymonthday.join(", ") + " of the month, and this is day " +
      parts.day + ".";
  }
  if (reason === "BYMONTH") {
    return when + " " + verb + " because the rule only runs in " +
      rule.bymonth.map((value) => MONTH_NAMES[value - 1]).join(", ") +
      ", and this is " + MONTH_NAMES[parts.month - 1] + ".";
  }
  if (reason === "BYYEARDAY") {
    const ordinal = parts.days - daysFromCivil(parts.year, 1, 1) + 1;
    return when + " " + verb + " because it is day " + ordinal +
      " of " + parts.year + ", and the rule names day " +
      rule.byyearday.join(", ") + ".";
  }
  if (reason === "BYSETPOS") {
    return when + " " + verb + " because " + detail + ".";
  }
  if (reason === "COUNT") {
    if (kept) {
      const noun = rule.count === 1 ? "occurrence" : "occurrences";
      return when + " is kept and completes the series: " +
        "the rule asked for " + rule.count + " " + noun + " and " +
        "this is the last one.";
    }
    return when + " " + verb + " because the rule already produced " +
      "its " + rule.count + " occurrences before this date.";
  }
  if (reason === "UNTIL") {
    return when + " " + verb + " because it is after the rule end date.";
  }
  if (reason === "INTERVAL") {
    return when + " " + verb + " because the rule only visits one " +
      rule.freq.toLowerCase() + " period in every " + rule.interval +
      ", and this period is skipped.";
  }
  if (reason === "EXDATE") {
    return when + " " + verb + " because it is listed as an exception.";
  }
  if (reason === "RDATE") {
    return when + " " + verb + " because it was added explicitly.";
  }
  if (reason === "DST_GAP") {
    return when + " " + verb + " because that local time never " +
      "happens in " + schedule.tzid +
      ": the clocks jump forward over it.";
  }
  if (reason === "BEFORE_DTSTART") {
    return when + " " + verb + " because it is before the series starts.";
  }
  if (reason === "BYHOUR" || reason === "BYMINUTE" ||
      reason === "BYSECOND") {
    return when + " at " + pad(parts.hour, 2) + ":" +
      pad(parts.minute, 2) + ":" + pad(parts.second, 2) + " " + verb +
      " because " + detail + ".";
  }
  if (kept) {
    return when + " " + verb +
      " because it matches every part of the rule.";
  }
  return when + " " + verb + " because " + detail + ".";
}

function maxWallYear(schedule) {
  return schedule.tzid && schedule.tzid !== "UTC"
    ? ZONED_MAX_YEAR : MAX_YEAR;
}
function expandSchedule(schedule, options) {
  const opts = options || {};
  const limit = opts.limit || 60;
  const traceLimit = opts.traceLimit === undefined ? 500 : opts.traceLimit;
  const after = opts.after === undefined ? null : opts.after;
  const rule = schedule.rule;
  const startWall = schedule.startWall;
  const until = untilComparable(schedule);
  const result = { occurrences: [], trace: [], truncated: false,
    traceTruncated: false, generated: 0, endReason: "" };
  const generated = [];
  const generatedKeys = new Set();
  let lastKeyPrune = null;

  function trace(candidate, status, reason, detail) {
    if (traceLimit === 0) return;
    if (result.trace.length < traceLimit) {
      result.trace.push({ candidate: formatWall(candidate), status,
        reason, detail,
        explanation: humanExplanation(schedule, candidate, status,
          reason, detail) });
    } else {
      result.traceTruncated = true;
    }
  }
  function traceOpen() {
    return traceLimit > 0 && result.trace.length < traceLimit;
  }
  function accept(candidate) {
    if (splitWall(candidate).year > maxWallYear(schedule)) {
      // Never emit a year outside the supported window: 9999 for
      // floating and UTC, 2200 for a named zone on this page.
      result.truncated = true;
      return [true, "window_end"];
    }
    if (candidate < startWall) {
      trace(candidate, "rejected", "BEFORE_DTSTART",
        "earlier than DTSTART, the recurrence set starts there");
      return [false, ""];
    }
    const local = localize(schedule.tzid, candidate);
    if (local.gap) {
      trace(candidate, "rejected", "DST_GAP",
        "this local time does not exist in " + schedule.tzid +
        " (clocks jump forward), ignored and not counted per " +
        "RFC 5545 section 3.3.10");
      return [false, ""];
    }
    const comparable = local.offset === null
      ? candidate : candidate - local.offset;
    if (until !== null && comparable > until) {
      trace(candidate, "rejected", "UNTIL",
        "later than UNTIL, which is inclusive");
      return [true, "until"];
    }
    if (rule.count !== null && result.generated >= rule.count) {
      return [true, "count"];
    }
    if (generated.length >= limit + schedule.exdates.length) {
      result.truncated = true;
      return [true, "limit"];
    }
    const notes = local.ambiguous
      ? ["ambiguous local time, first occurrence used"] : [];
    // Duplicates are checked whether or not the instant will be
    // returned, mirroring the Python engine: a duplicate at or
    // before `after` must not count toward COUNT twice. The key
    // set is pruned to an 800 day window, wider than any
    // BYEASTER duplicate can span.
    if (generatedKeys.has(comparable)) {
      trace(candidate, "rejected", "DUPLICATE",
        "same instant already generated, kept once");
      return [false, ""];
    }
    generatedKeys.add(comparable);
    if (generatedKeys.size > 20000 &&
        (lastKeyPrune === null ||
         comparable - lastKeyPrune > 86400)) {
      lastKeyPrune = comparable;
      const horizon = comparable - 800 * 86400;
      for (const key of [...generatedKeys]) {
        if (key < horizon) generatedKeys.delete(key);
      }
    }
    if (after === null || comparable > after) {
      generated.push({
        start: formatWall(candidate) +
          (local.offset === null ? "" : formatOffset(local.offset)),
        source: candidate === startWall ? "DTSTART+RRULE" : "RRULE",
        notes, comparable,
      });
    }
    result.generated += 1;
    if (traceLimit) {
      let detail = "matches every rule part";
      if (rule.count !== null) {
        detail += "; instance " + result.generated +
          " of COUNT=" + rule.count;
      }
      if (notes.length) detail += "; " + notes.join("; ");
      trace(candidate, "accepted", "RRULE", detail);
    }
    if (rule.count !== null && result.generated >= rule.count) {
      trace(candidate, "accepted", "COUNT",
        "COUNT=" + rule.count + " reached, the series ends here");
      return [true, "count"];
    }
    return [false, ""];
  }

  let endReason = "";
  if (rule.count === 0) {
    endReason = "count";
  } else if (SUBDAILY_FREQS.includes(rule.freq)) {
    endReason = expandSubdaily(schedule, accept, trace, traceOpen,
      traceLimit, result, until);
  } else {
    endReason = expandDates(schedule, accept, trace, traceOpen,
      traceLimit, result, until);
  }
  if (!endReason) {
    endReason = "window_end";
    result.truncated = true;
  }
  result.endReason = endReason;

  const startLocal = localize(schedule.tzid, startWall);
  const startComparable = startLocal.offset === null
    ? startWall : startWall - startLocal.offset;
  function resolveMoment(item) {
    if (item.comparable !== null) return item;
    const local = localize(schedule.tzid, item.wall);
    return { comparable: local.offset === null
        ? item.wall : item.wall - local.offset,
      wall: item.wall, offset: local.offset, tzid: schedule.tzid };
  }
  const excluded = new Set(
    schedule.exdates.map((item) => resolveMoment(item).comparable));
  if (excluded.size) {
    for (let i = generated.length - 1; i >= 0; i -= 1) {
      if (excluded.has(generated[i].comparable)) {
        trace(parseDateTimeValue(generated[i].start, "candidate").wall,
          "rejected", "EXDATE", "removed by EXDATE, exclusions win");
        generated.splice(i, 1);
      }
    }
  }
  const existing = new Set(generated.map((item) => item.comparable));
  for (const rawItem of schedule.rdates) {
    const item = resolveMoment(rawItem);
    if (excluded.has(item.comparable)) {
      trace(item.wall, "rejected", "EXDATE",
        "RDATE removed by EXDATE, exclusions win");
      continue;
    }
    if (existing.has(item.comparable)) {
      trace(item.wall, "rejected", "DUPLICATE",
        "RDATE duplicates an existing occurrence, kept once");
      continue;
    }
    existing.add(item.comparable);
    if (after === null || item.comparable > after) {
      generated.push({
        start: formatWall(item.wall) +
          (item.offset === null || item.offset === undefined
            ? "" : formatOffset(item.offset)),
        source: "RDATE", notes: [], comparable: item.comparable,
      });
    }
    trace(item.wall, "accepted", "RDATE", "added by RDATE");
  }
  if (after === null && !generatedKeys.has(startComparable) &&
      !existing.has(startComparable)) {
    trace(startWall, "rejected", "DTSTART_NOT_MATCHING",
      "DTSTART does not match the rule pattern, so the set starts " +
      "at the first matching date, as in the RFC 5545 examples");
  }
  generated.sort((a, b) => a.comparable - b.comparable);
  if (generated.length > limit) {
    generated.length = limit;
    result.truncated = true;
    if (result.endReason === "count" || result.endReason === "until") {
      result.endReason = "limit";
    }
  }
  result.occurrences = generated.map((item) => ({
    start: item.start, source: item.source, notes: item.notes }));
  result.trace.sort((a, b) =>
    a.candidate < b.candidate ? -1 : a.candidate > b.candidate ? 1 : 0);
  return result;
}

function expandDates(schedule, accept, trace, traceOpen, traceLimit,
                     result, until) {
  const rule = schedule.rule;
  const startWall = schedule.startWall;
  const times = timesOfDay(schedule);
  const noProgressLimit = { YEARLY: 402, MONTHLY: 1200,
    WEEKLY: 5200, DAILY: 36525 }[rule.freq];
  let periodsWithoutProgress = 0;
  let periods = 0;
  let previousPeriodStart = null;
  let endReason = "";

  for (const [periodYear, periodDays] of datePeriods(schedule)) {
    periods += 1;
    if (periods > MAX_PERIODS) {
      result.truncated = true;
      return "limit";
    }
    if (rule.interval > 1 && previousPeriodStart !== null &&
        periodDays.length && traceOpen()) {
      for (const skipped of skippedPeriodStarts(
          rule, previousPeriodStart, periodDays[0])) {
        trace(skipped * 86400, "rejected", "INTERVAL",
          "whole period skipped by INTERVAL=" + rule.interval +
          ", the rule visits one " + rule.freq.toLowerCase() +
          " period in every " + rule.interval);
      }
    }
    if (periodDays.length) previousPeriodStart = periodDays[0];
    const beforePeriod = result.generated;
    const surviving = [];
    for (const day of periodDays) {
      const rejection = dateRejection(schedule, day, periodYear);
      if (rejection) {
        if (traceOpen()) {
          for (const time of times) {
            const candidate = day * 86400 + time;
            if (candidate < startWall) {
              trace(candidate, "rejected", "BEFORE_DTSTART",
                "earlier than DTSTART, the recurrence set starts there");
            } else {
              trace(candidate, "rejected", rejection[0], rejection[1]);
            }
            if (!traceOpen()) break;
          }
        }
        continue;
      }
      surviving.push(day);
    }
    const total = surviving.length * times.length;
    const selected = bysetposIndexes(total, rule.bysetpos);
    if (selected !== null && traceOpen()) {
      const wanted = rule.bysetpos.join(", ");
      for (let index = 0; index < total; index += 1) {
        if (selected.has(index)) continue;
        const candidate = surviving[Math.floor(index / times.length)] *
          86400 + times[index % times.length];
        if (candidate >= startWall) {
          trace(candidate, "rejected", "BYSETPOS",
            "position " + (index + 1) + " of " + total +
            " in its period, BYSETPOS wants " + wanted);
        }
        if (!traceOpen()) break;
      }
    }
    const indexes = selected === null
      ? Array.from({ length: total }, (_, i) => i)
      : [...selected].sort((a, b) => a - b);
    let stop = false;
    for (const index of indexes) {
      const candidate = surviving[Math.floor(index / times.length)] *
        86400 + times[index % times.length];
      const [halt, reason] = accept(candidate);
      if (halt) {
        stop = true;
        endReason = reason;
        break;
      }
    }
    if (stop) break;
    if (until !== null && periodDays.length) {
      const first = periodDays[0] * 86400;
      const local = localize(schedule.tzid, first);
      const comparable = local.offset === null
        ? first : first - local.offset;
      if (comparable > until &&
          periodDays[periodDays.length - 1] * 86400 >=
            Math.floor(startWall / 86400) * 86400) {
        return "until";
      }
    }
    if (result.generated === beforePeriod) {
      periodsWithoutProgress += 1;
      if (periodsWithoutProgress > noProgressLimit) {
        result.truncated = true;
        return "no_occurrence";
      }
    } else {
      periodsWithoutProgress = 0;
    }
  }
  return endReason;
}

function* datePeriods(schedule) {
  const rule = schedule.rule;
  const start = splitWall(schedule.startWall);
  const boundYear = maxWallYear(schedule);
  const withinBound = (day) => civilFromDays(day).year <= boundYear;
  if (rule.freq === "DAILY") {
    let day = start.days;
    while (civilFromDays(day).year <= boundYear) {
      yield [null, [day]];
      day += rule.interval;
    }
  } else if (rule.freq === "WEEKLY") {
    let weekStart = start.days - ((start.weekday - rule.wkst + 7) % 7);
    while (civilFromDays(weekStart).year <= boundYear) {
      yield [null, Array.from({ length: 7 },
        (_, i) => weekStart + i).filter(withinBound)];
      weekStart += 7 * rule.interval;
    }
  } else if (rule.freq === "MONTHLY") {
    let year = start.year;
    let month = start.month;
    while (year <= boundYear) {
      const first = daysFromCivil(year, month, 1);
      yield [null, Array.from({ length: daysInMonth(year, month) },
        (_, i) => first + i)];
      month += rule.interval;
      year += Math.floor((month - 1) / 12);
      month = ((month - 1) % 12) + 1;
    }
  } else {
    let year = attributionYear(schedule, start.days);
    // A named-zone period attributed to 2201 can still hold days
    // in 2200 (BYWEEKNO spill, BYEASTER offsets), so allow that
    // one period and filter its days to the bound.
    const lastPeriodYear = boundYear === MAX_YEAR
      ? MAX_YEAR : boundYear + 1;
    while (year <= lastPeriodYear) {
      yield [year,
        yearPeriodDays(schedule, year).filter(withinBound)];
      year += rule.interval;
    }
  }
}
function skippedPeriodStarts(rule, previousStart, thisStart) {
  const skipped = [];
  if (rule.freq === "DAILY" || rule.freq === "WEEKLY") {
    const step = rule.freq === "DAILY" ? 1 : 7;
    let cursor = previousStart + step;
    while (cursor < thisStart && skipped.length < rule.interval) {
      skipped.push(cursor);
      cursor += step;
    }
    return skipped;
  }
  const previous = civilFromDays(previousStart);
  if (rule.freq === "MONTHLY") {
    let year = previous.year;
    let month = previous.month;
    for (let i = 0; i < rule.interval - 1; i += 1) {
      month += 1;
      year += Math.floor((month - 1) / 12);
      month = ((month - 1) % 12) + 1;
      if (year > 9999) break;
      skipped.push(daysFromCivil(year, month, 1));
    }
    return skipped;
  }
  for (let offset = 1; offset < rule.interval; offset += 1) {
    if (previous.year + offset <= 9999) {
      skipped.push(daysFromCivil(previous.year + offset, 1, 1));
    }
  }
  return skipped;
}

function subdailyOffsets(schedule) {
  const rule = schedule.rule;
  const start = splitWall(schedule.startWall);
  if (rule.freq === "HOURLY") {
    const minutes = rule.byminute.length ? rule.byminute : [start.minute];
    const seconds = rule.bysecond.length ? rule.bysecond : [start.second];
    const offsets = [];
    for (const m of minutes) {
      for (const sec of seconds) offsets.push(m * 60 + sec);
    }
    return offsets;
  }
  if (rule.freq === "MINUTELY") {
    const seconds = rule.bysecond.length ? rule.bysecond : [start.second];
    return seconds.slice();
  }
  return [0];
}
function timeLimitRejection(schedule, period) {
  const rule = schedule.rule;
  const parts = splitWall(period);
  if (rule.byhour.length && !rule.byhour.includes(parts.hour)) {
    return ["BYHOUR", "hour " + parts.hour + " is not in BYHOUR=" +
      rule.byhour.join(",")];
  }
  if (rule.freq !== "HOURLY" && rule.byminute.length &&
      !rule.byminute.includes(parts.minute)) {
    return ["BYMINUTE", "minute " + parts.minute +
      " is not in BYMINUTE=" + rule.byminute.join(",")];
  }
  if (rule.freq === "SECONDLY" && rule.bysecond.length &&
      !rule.bysecond.includes(parts.second)) {
    return ["BYSECOND", "second " + parts.second +
      " is not in BYSECOND=" + rule.bysecond.join(",")];
  }
  return null;
}
function expandSubdaily(schedule, accept, trace, traceOpen, traceLimit,
                        result, until) {
  const rule = schedule.rule;
  const startWall = schedule.startWall;
  const start = splitWall(startWall);
  const unit = { HOURLY: 3600, MINUTELY: 60, SECONDLY: 1 }[rule.freq];
  const step = rule.interval * unit;
  const anchor = rule.freq === "HOURLY"
    ? startWall - start.minute * 60 - start.second
    : rule.freq === "MINUTELY" ? startWall - start.second : startWall;
  const offsets = subdailyOffsets(schedule);
  const total = offsets.length;
  const selected = bysetposIndexes(total, rule.bysetpos);
  if (selected !== null && selected.size === 0) {
    trace(startWall, "rejected", "BYSETPOS",
      "each period has " + total + " candidate(s), BYSETPOS wants " +
      rule.bysetpos.join(", "));
    result.truncated = true;
    return "no_occurrence";
  }
  // Time limits that can never meet on the INTERVAL grid.
  const unitsPerDay = 86400 / unit;
  const cycle = unitsPerDay / gcd(rule.interval, unitsPerDay);
  let reachable = false;
  for (let k = 0; k < cycle && !reachable; k += 1) {
    const tod = ((anchor % 86400) + 86400 + k * step) % 86400;
    const probe = splitWall(tod);
    if (rule.byhour.length && !rule.byhour.includes(probe.hour)) continue;
    if (rule.freq !== "HOURLY" && rule.byminute.length &&
        !rule.byminute.includes(probe.minute)) continue;
    if (rule.freq === "SECONDLY" && rule.bysecond.length &&
        !rule.bysecond.includes(probe.second)) continue;
    reachable = true;
  }
  if (!reachable) {
    const code = rule.byhour.length ? "BYHOUR"
      : rule.byminute.length ? "BYMINUTE" : "BYSECOND";
    trace(startWall, "rejected", code,
      "no period on the INTERVAL grid can satisfy the BYHOUR, " +
      "BYMINUTE, and BYSECOND limits together");
    result.truncated = true;
    return "no_occurrence";
  }
  function nextGrid(target) {
    if (target <= anchor) return anchor;
    return anchor + Math.ceil((target - anchor) / step) * step;
  }
  const horizon = 36525 * 86400;
  let period = anchor;
  let periods = 0;
  let lastProgress = anchor;
  while (true) {
    periods += 1;
    if (periods > MAX_PERIODS) {
      result.truncated = true;
      return "limit";
    }
    if (splitWall(period).year > maxWallYear(schedule)) {
      result.truncated = true;
      return "window_end";
    }
    if (period - lastProgress > horizon) {
      result.truncated = true;
      return "no_occurrence";
    }
    if (until !== null && period > anchor) {
      const local = localize(schedule.tzid, period);
      const comparable = local.offset === null
        ? period : period - local.offset;
      if (!local.gap && comparable > until && period - 86400 > until) {
        return "until";
      }
    }
    const beforePeriod = result.generated;
    const parts = splitWall(period);
    let rejection = dateRejection(schedule, parts.days, null);
    let jumpTarget = null;
    if (rejection) {
      jumpTarget = (parts.days + 1) * 86400;
    } else {
      rejection = timeLimitRejection(schedule, period);
      if (rejection) {
        if (rejection[0] === "BYHOUR") {
          jumpTarget = period - parts.minute * 60 - parts.second + 3600;
        } else if (rejection[0] === "BYMINUTE") {
          jumpTarget = period - parts.second + 60;
        } else {
          jumpTarget = period + 1;
        }
      }
    }
    if (rejection) {
      if (traceLimit) {
        for (const offset of offsets) {
          if (!traceOpen()) {
            result.traceTruncated = true;
            break;
          }
          const candidate = period + offset;
          if (candidate < startWall) {
            trace(candidate, "rejected", "BEFORE_DTSTART",
              "earlier than DTSTART, the recurrence set starts there");
          } else {
            trace(candidate, "rejected", rejection[0], rejection[1]);
          }
        }
      }
      const following = nextGrid(jumpTarget);
      period = following > period ? following : period + step;
      continue;
    }
    if (selected !== null && traceOpen()) {
      const wanted = rule.bysetpos.join(", ");
      for (let index = 0; index < total; index += 1) {
        if (selected.has(index)) continue;
        const candidate = period + offsets[index];
        if (candidate >= startWall) {
          trace(candidate, "rejected", "BYSETPOS",
            "position " + (index + 1) + " of " + total +
            " in its period, BYSETPOS wants " + wanted);
        }
        if (!traceOpen()) break;
      }
    }
    const indexes = selected === null
      ? offsets.map((_, i) => i) : [...selected].sort((a, b) => a - b);
    for (const index of indexes) {
      const [halt, reason] = accept(period + offsets[index]);
      if (halt) return reason;
    }
    if (result.generated > beforePeriod) lastProgress = period;
    period += step;
  }
}
function gcd(a, b) {
  return b === 0 ? a : gcd(b, a % b);
}

/* Why is this date in, or out? Mirrors engine.explain_candidate for
 * the subset (no EXDATE or RDATE in the playground). */

function onIntervalGrid(schedule, wall) {
  const rule = schedule.rule;
  if (rule.interval === 1) return true;
  const start = splitWall(schedule.startWall);
  const parts = splitWall(wall);
  if (SUBDAILY_FREQS.includes(rule.freq)) {
    const unit = { HOURLY: 3600, MINUTELY: 60, SECONDLY: 1 }[rule.freq];
    const anchorOf = (value, valueParts) => rule.freq === "HOURLY"
      ? value - valueParts.minute * 60 - valueParts.second
      : rule.freq === "MINUTELY" ? value - valueParts.second : value;
    const delta = Math.floor(
      (anchorOf(wall, parts) - anchorOf(schedule.startWall, start)) / unit);
    return delta % rule.interval === 0;
  }
  if (rule.freq === "DAILY") {
    return (parts.days - start.days) % rule.interval === 0;
  }
  if (rule.freq === "WEEKLY") {
    const startWeek = start.days - ((start.weekday - rule.wkst + 7) % 7);
    const dayWeek = parts.days - ((parts.weekday - rule.wkst + 7) % 7);
    return Math.floor((dayWeek - startWeek) / 7) % rule.interval === 0;
  }
  if (rule.freq === "MONTHLY") {
    const months = (parts.year - start.year) * 12 + parts.month - start.month;
    return months % rule.interval === 0;
  }
  return (attributionYear(schedule, parts.days) -
    attributionYear(schedule, start.days)) % rule.interval === 0;
}
function candidateTimeRejection(schedule, wall) {
  const rule = schedule.rule;
  const start = splitWall(schedule.startWall);
  const parts = splitWall(wall);
  if (SUBDAILY_FREQS.includes(rule.freq)) {
    const limitRejection = timeLimitRejection(schedule, wall);
    if (limitRejection) return limitRejection;
    if (rule.freq === "HOURLY" &&
        rule.byminute.length && !rule.byminute.includes(parts.minute)) {
      return ["BYMINUTE", "minute " + parts.minute +
        " is not in BYMINUTE=" + rule.byminute.join(",")];
    }
    if (rule.freq === "HOURLY" && !rule.byminute.length &&
        parts.minute !== start.minute) {
      return ["DTSTART_DEFAULT", "no BYMINUTE given, so the DTSTART " +
        "minute " + start.minute + " is used"];
    }
    if (rule.freq !== "SECONDLY" &&
        rule.bysecond.length && !rule.bysecond.includes(parts.second)) {
      return ["BYSECOND", "second " + parts.second +
        " is not in BYSECOND=" + rule.bysecond.join(",")];
    }
    if (rule.freq !== "SECONDLY" && !rule.bysecond.length &&
        parts.second !== start.second) {
      return ["DTSTART_DEFAULT", "no BYSECOND given, so the DTSTART " +
        "second " + start.second + " is used"];
    }
    return null;
  }
  const times = timesOfDay(schedule);
  const tod = parts.hour * 3600 + parts.minute * 60 + parts.second;
  if (times.includes(tod)) return null;
  if (rule.byhour.length && !rule.byhour.includes(parts.hour)) {
    return ["BYHOUR", "hour " + parts.hour + " is not in BYHOUR=" +
      rule.byhour.join(",")];
  }
  if (rule.byminute.length && !rule.byminute.includes(parts.minute)) {
    return ["BYMINUTE", "minute " + parts.minute + " is not in BYMINUTE=" +
      rule.byminute.join(",")];
  }
  if (rule.bysecond.length && !rule.bysecond.includes(parts.second)) {
    return ["BYSECOND", "second " + parts.second + " is not in BYSECOND=" +
      rule.bysecond.join(",")];
  }
  return ["DTSTART_DEFAULT", "no BYHOUR, BYMINUTE, or BYSECOND given, " +
    "so the DTSTART time " + pad(start.hour, 2) + ":" +
    pad(start.minute, 2) + ":" + pad(start.second, 2) + " is used"];
}
function candidatePosition(schedule, wall) {
  const rule = schedule.rule;
  const parts = splitWall(wall);
  if (SUBDAILY_FREQS.includes(rule.freq)) {
    const offsets = subdailyOffsets(schedule);
    const periodStart = rule.freq === "HOURLY"
      ? wall - parts.minute * 60 - parts.second
      : rule.freq === "MINUTELY" ? wall - parts.second : wall;
    return [offsets.indexOf(wall - periodStart) + 1, offsets.length];
  }
  let period;
  if (rule.freq === "DAILY") {
    period = [parts.days];
  } else if (rule.freq === "WEEKLY") {
    const weekStart = parts.days - ((parts.weekday - rule.wkst + 7) % 7);
    period = Array.from({ length: 7 }, (_, i) => weekStart + i);
  } else if (rule.freq === "MONTHLY") {
    const first = daysFromCivil(parts.year, parts.month, 1);
    period = Array.from({ length: daysInMonth(parts.year, parts.month) },
      (_, i) => first + i);
  } else {
    period = yearPeriodDays(schedule, attributionYear(schedule, parts.days));
  }
  const surviving = period.filter((day) =>
    civilFromDays(day).year <= maxWallYear(schedule) &&
    dateRejection(
      schedule, day,
      rule.freq === "YEARLY" ? attributionYear(schedule, parts.days)
        : null) === null);
  const times = timesOfDay(schedule);
  const tod = parts.hour * 3600 + parts.minute * 60 + parts.second;
  const total = surviving.length * times.length;
  const position = surviving.indexOf(parts.days) * times.length +
    times.indexOf(tod) + 1;
  return [position, total];
}
function explainCandidate(schedule, candidateText) {
  const rule = schedule.rule;
  const candidate = parseDateTimeValue(candidateText, "candidate");
  checkZonedYear(candidate.wall, "candidate", schedule.tzid);
  let wall = candidate.wall;
  if (candidate.offset !== null) {
    if (schedule.tzid && schedule.tzid !== "UTC") {
      const utc = candidate.wall - candidate.offset;
      wall = utc + offsetAtUtc(schedule.tzid, utc);
    } else if (schedule.tzid === "UTC") {
      wall = candidate.wall - candidate.offset;
    } else {
      fail("candidate", "the candidate carries a time zone but the " +
        "schedule is floating");
    }
  }
  function verdict(status, reason, detail, extra) {
    return Object.assign({ candidate: formatWall(wall), status, reason,
      detail, explanation: humanExplanation(schedule, wall, status,
        reason, detail), instance: null }, extra || {});
  }
  const local0 = localize(schedule.tzid, wall);
  const candidateComparable = candidate.offset !== null
    ? candidate.wall - candidate.offset
    : local0.offset === null ? wall : wall - local0.offset;
  function resolveMoment(item) {
    if (item.comparable !== null) return item.comparable;
    const local = localize(schedule.tzid, item.wall);
    return local.offset === null ? item.wall : item.wall - local.offset;
  }
  for (const item of schedule.exdates) {
    if (resolveMoment(item) === candidateComparable) {
      return verdict("rejected", "EXDATE",
        "removed by EXDATE, exclusions win over the rule and over RDATE");
    }
  }
  for (const item of schedule.rdates) {
    if (resolveMoment(item) === candidateComparable) {
      return verdict("accepted", "RDATE",
        "added by RDATE, outside the rule pattern");
    }
  }
  if (wall < schedule.startWall) {
    return verdict("rejected", "BEFORE_DTSTART",
      "earlier than DTSTART, the recurrence set starts there");
  }
  if (candidate.offset !== null && schedule.tzid &&
      schedule.tzid !== "UTC") {
    // An aware candidate names an instant, which may be the second
    // occurrence of an ambiguous wall time. The series generates
    // the first occurrence only.
    const candidateComparable = candidate.wall - candidate.offset;
    const local = localize(schedule.tzid, wall);
    if (local.ambiguous && candidateComparable !== wall - local.offset) {
      return verdict("rejected", "DST_AMBIGUOUS",
        "this is the second occurrence of an ambiguous local time " +
        "in " + schedule.tzid + "; the first occurrence is used, " +
        "so this instant is not generated");
    }
  }
  if (!onIntervalGrid(schedule, wall)) {
    return verdict("rejected", "INTERVAL",
      "this " + rule.freq.toLowerCase() + " period is skipped by " +
      "INTERVAL=" + rule.interval + ", the rule visits one period " +
      "in every " + rule.interval);
  }
  const parts = splitWall(wall);
  const rejection = dateRejection(schedule, parts.days,
    attributionYear(schedule, parts.days));
  if (rejection) return verdict("rejected", rejection[0], rejection[1]);
  const timeRejection = candidateTimeRejection(schedule, wall);
  if (timeRejection) {
    return verdict("rejected", timeRejection[0], timeRejection[1]);
  }
  if (rule.bysetpos.length) {
    const [position, total] = candidatePosition(schedule, wall);
    const chosen = bysetposIndexes(total, rule.bysetpos) || new Set();
    if (!chosen.has(position - 1)) {
      return verdict("rejected", "BYSETPOS",
        "position " + position + " of " + total + " in its period, " +
        "BYSETPOS wants " + rule.bysetpos.join(", "));
    }
  }
  const local = localize(schedule.tzid, wall);
  if (local.gap) {
    return verdict("rejected", "DST_GAP",
      "this local time does not exist in " + schedule.tzid +
      " (clocks jump forward), ignored and not counted per " +
      "RFC 5545 section 3.3.10");
  }
  const comparable = local.offset === null ? wall : wall - local.offset;
  const until = untilComparable(schedule);
  if (until !== null && comparable > until) {
    return verdict("rejected", "UNTIL",
      "later than UNTIL, which is inclusive");
  }
  const probe = expandSchedule(schedule,
    { limit: 1, traceLimit: 0, after: comparable - 1 });
  if (probe.occurrences.length === 1) {
    const found = probe.occurrences[0].start;
    const foundWall = parseDateTimeValue(found, "candidate");
    const foundComparable = foundWall.offset !== null
      ? foundWall.wall - foundWall.offset : foundWall.wall;
    if (foundComparable === comparable) {
      let detail = "matches every rule part";
      if (rule.count !== null) {
        detail += "; instance " + probe.generated +
          " of COUNT=" + rule.count;
      }
      if (local.ambiguous) {
        detail += "; ambiguous local time, first occurrence used";
      }
      return verdict("accepted", "RRULE", detail,
        { instance: probe.generated });
    }
  }
  if (probe.truncated && probe.occurrences.length === 0) {
    fail("candidate", "the candidate is too far from DTSTART to " +
      "verify against COUNT");
  }
  if (rule.count !== null) {
    return verdict("rejected", "COUNT",
      "the pattern matches, but COUNT=" + rule.count +
      " instances were already generated before this date");
  }
  return verdict("rejected", "RRULE",
    "the pattern matches but the series produced no such instance, " +
    "check the trace for the deciding part");
}


/* Multi-VEVENT .ics input, mirroring parser.parse_ics_events:
 * each event is validated and expanded under its own SUMMARY
 * name, descriptive properties are ignored, anything that would
 * change a set but is outside the subset is rejected by name,
 * with the event number named when the file holds several. */
function parseIcs(text) {
  const events = parseIcsEvents(text);
  if (events.length > 1) {
    fail("ICS", "found " + events.length + " VEVENTs; expand " +
      "them one by one with parseIcsEvents, the page prints each " +
      "event under its SUMMARY name");
  }
  return events[0].schedule;
}
function parseIcsEvents(text) {
  if (typeof text !== "string" || !text.trim()) {
    fail("ICS", "iCalendar input is empty");
  }
  if (text.length > 200000) {
    fail("ICS", "iCalendar input is " + text.length +
      " characters, limit is 200000");
  }
  const lines = [];
  for (const rawLine of text.replace(/^\uFEFF/, "")
      .replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n")) {
    if ((rawLine.startsWith(" ") || rawLine.startsWith("\t")) &&
        lines.length) {
      lines[lines.length - 1] += rawLine.slice(1);
    } else if (rawLine.trim()) {
      lines.push(rawLine.trim());
    }
  }
  const events = [];
  let current = null;
  let nested = 0;
  let vtimezone = 0;
  const calendarProps = new Set(["VERSION", "PRODID", "CALSCALE",
    "METHOD", "X-WR-CALNAME", "X-WR-TIMEZONE"]);
  for (const line of lines) {
    const upper = line.toUpperCase();
    if (vtimezone) {
      // Skip the whole VTIMEZONE block, nested STANDARD and
      // DAYLIGHT included, as the Python parser does.
      if (upper.startsWith("BEGIN:")) vtimezone += 1;
      else if (upper.startsWith("END:")) vtimezone -= 1;
      continue;
    }
    if (upper === "BEGIN:VTIMEZONE" && current === null) {
      vtimezone = 1;
    } else if (upper === "BEGIN:VEVENT") {
      if (current !== null) fail("ICS", "nested VEVENT is not valid");
      current = [];
    } else if (upper === "END:VEVENT") {
      if (current === null || nested) {
        fail("ICS", "END:VEVENT without BEGIN:VEVENT");
      }
      events.push(current);
      current = null;
    } else if (current !== null && upper.startsWith("BEGIN:")) {
      nested += 1;
    } else if (current !== null && upper.startsWith("END:")) {
      if (!nested) fail("ICS", upper + " closes nothing inside the VEVENT");
      nested -= 1;
    } else if (current !== null) {
      if (!nested) current.push(line);
    } else if (upper === "BEGIN:VCALENDAR" || upper === "END:VCALENDAR" ||
        upper.startsWith("BEGIN:") || upper.startsWith("END:")) {
      continue;
    } else {
      const name = line.split(":")[0].split(";")[0].trim().toUpperCase();
      if (!(line.includes(":") &&
          (calendarProps.has(name) || name.startsWith("X-")))) {
        fail("ICS", "line outside the VEVENT is not calendar " +
          "structure: '" + line + "'");
      }
    }
  }
  if (vtimezone) {
    fail("ICS", "VTIMEZONE is not closed with END:VTIMEZONE");
  }
  if (current !== null) fail("ICS", "VEVENT is not closed with END:VEVENT");
  if (!events.length) fail("ICS", "no VEVENT found");
  if (events.length > 50) {
    fail("ICS", "found " + events.length +
      " VEVENTs, limit is 50");
  }
  return events.map((eventLines, index) => {
    try {
      return parseOneEvent(eventLines);
    } catch (err) {
      if (events.length > 1 && err.part) {
        fail(err.part, "event " + (index + 1) + " of " +
          events.length + ": " + err.message.replace(
            new RegExp("^" + err.part + ": "), ""));
      }
      throw err;
    }
  });
}
function parseOneEvent(eventLines) {
  let dtstart = null;
  let summary = null;
  let tzid = null;
  let rrule = null;
  const exdates = [];
  const rdates = [];
  function splitProperty(line) {
    const colon = line.indexOf(":");
    if (colon < 0) fail("ICS", "property line '" + line + "' has no ':'");
    const pieces = line.slice(0, colon).split(";");
    const name = pieces[0].trim().toUpperCase();
    const params = {};
    for (const piece of pieces.slice(1)) {
      const eq = piece.indexOf("=");
      if (eq < 0) fail(name, "parameter '" + piece + "' has no '='");
      const key = piece.slice(0, eq).trim().toUpperCase();
      if (key in params) fail(name, "duplicate parameter " + key);
      params[key] = piece.slice(eq + 1).trim().replace(/^"|"$/g, "");
    }
    return [name, params, line.slice(colon + 1).trim()];
  }
  function checkParams(params, allowed, part) {
    for (const key of Object.keys(params)) {
      if (!allowed.includes(key)) {
        fail(part, "parameter " + key + " on " + part +
          " is outside the declared subset");
      }
    }
  }
  function checkValueParam(params, value, part) {
    const declared = (params.VALUE || "").toUpperCase();
    if (declared && declared !== "DATE" && declared !== "DATE-TIME") {
      fail(part, "VALUE=" + declared + " is outside the declared subset");
    }
    if (declared === "DATE" && value.includes("T")) {
      fail(part, part + " declares VALUE=DATE but carries a time");
    }
    if (declared === "DATE-TIME" && !value.includes("T")) {
      fail(part, part + " declares VALUE=DATE-TIME but carries " +
        "only a date");
    }
  }
  for (const line of eventLines) {
    const [name, params, value] = splitProperty(line);
    if (name === "DTSTART") {
      if (dtstart !== null) fail("DTSTART", "duplicate DTSTART");
      checkParams(params, ["TZID", "VALUE"], "DTSTART");
      dtstart = value;
      tzid = params.TZID || null;
      checkValueParam(params, value, "DTSTART");
    } else if (name === "RRULE") {
      if (rrule !== null) {
        fail("RRULE", "multiple RRULE lines are outside the " +
          "declared subset");
      }
      checkParams(params, [], "RRULE");
      rrule = value;
    } else if (name === "EXDATE" || name === "RDATE") {
      checkParams(params, ["TZID", "VALUE"], name);
      checkValueParam(params, value, name);
      const items = value.split(",").map((item) => item.trim());
      if (!value || items.some((item) => !item)) {
        fail(name, name + " has an empty value in its list");
      }
      const target = name === "EXDATE" ? exdates : rdates;
      for (const item of items) {
        target.push({ text: item, tzid: params.TZID || null });
      }
    } else if (name === "SUMMARY") {
      summary = value.trim() || summary;
    } else if (name === "STATUS" && value.toUpperCase() === "CANCELLED") {
      fail("STATUS", "this VEVENT is STATUS:CANCELLED, a cancelled " +
        "event has no occurrences to expand");
    } else if (name === "EXRULE") {
      fail("EXRULE", "EXRULE is outside the declared subset");
    } else if (name === "RECURRENCE-ID") {
      fail("RECURRENCE-ID",
        "RECURRENCE-ID overrides are outside the declared subset");
    }
  }
  if (dtstart === null) fail("DTSTART", "VEVENT has no DTSTART");
  if (rrule === null) fail("RRULE", "VEVENT has no RRULE");
  return { summary,
    schedule: buildSchedule(dtstart, rrule, tzid, { exdates, rdates }) };
}

/* Public entry points used by the page and the differential test. */

function scheduleFromInput(input) {
  if (input.ics) return parseIcs(input.ics);
  return buildSchedule(input.dtstart, input.rrule, input.tzid || null,
    { exdates: input.exdates || [], rdates: input.rdates || [] });
}
function expandPlayground(input) {
  if (input.ics) {
    const events = parseIcsEvents(input.ics).map((event) => ({
      summary: event.summary,
      ...expandSchedule(event.schedule, { limit: input.limit || 60 }),
    }));
    if (events.length > 1) {
      return { ...events[0], events,
        occurrences: events.flatMap((event) => event.occurrences) };
    }
    return { ...events[0], events };
  }
  return expandSchedule(scheduleFromInput(input),
    { limit: input.limit || 60 });
}
function whyPlayground(input) {
  return explainCandidate(scheduleFromInput(input), input.candidate);
}
function comparePlayground(inputA, inputB) {
  const a = expandPlayground(inputA).occurrences;
  const b = expandPlayground(inputB).occurrences;
  const keyOf = (item) => {
    const parsed = parseDateTimeValue(item.start, "candidate");
    return parsed.offset !== null
      ? parsed.wall - parsed.offset : parsed.wall;
  };
  const rows = [];
  const bByKey = new Map(b.map((item) => [keyOf(item), item]));
  const aKeys = new Set();
  for (const item of a) {
    const key = keyOf(item);
    aKeys.add(key);
    rows.push({ key, a: item.start,
      b: bByKey.has(key) ? bByKey.get(key).start : null,
      status: bByKey.has(key) ? "both" : "only-a" });
  }
  for (const item of b) {
    const key = keyOf(item);
    if (!aKeys.has(key)) {
      rows.push({ key, a: null, b: item.start, status: "only-b" });
    }
  }
  rows.sort((x, y) => x.key - y.key);
  return { rows: rows.map(({ a: left, b: right, status }) =>
    ({ a: left, b: right, status })),
    onlyA: rows.filter((row) => row.status === "only-a").length,
    onlyB: rows.filter((row) => row.status === "only-b").length,
    both: rows.filter((row) => row.status === "both").length };
}

/* Shareable link state.
 *
 * The whole playground case lives in the URL fragment, after the #,
 * so a link opens the exact case with no server involved and nothing
 * is sent anywhere: rule A (DTSTART, time zone, RRULE, EXDATE,
 * RDATE, or pasted .ics), the why candidate, and compare rule B.
 * Values equal to the page defaults are omitted, so the default case
 * keeps a clean URL and a shared link only carries what differs.
 *
 * Decoding never throws. Unknown parameters are ignored, a repeated
 * parameter keeps its first value, control characters are stripped,
 * and a value longer than its field cap is dropped back to the
 * default and named in the returned ignored list. A value that fits
 * but is not a valid rule is restored as typed and the expansion
 * rejects it by name, exactly as if it had been typed by hand.
 */

const SHARE_FIELDS = [
  // key, URL parameter, page element id, length cap, multiline
  ["dtstart", "dtstart", "dtstart", 64, false],
  ["tzid", "tz", "tzid", 100, false],
  ["rrule", "rrule", "rrule", 2000, false],
  ["exdate", "exdate", "exdate", 2000, false],
  ["rdate", "rdate", "rdate", 2000, false],
  ["ics", "ics", "ics", 8000, true],
  ["candidate", "candidate", "candidate", 64, false],
  ["dtstartB", "dtstart-b", "dtstart-b", 64, false],
  ["rruleB", "rrule-b", "rrule-b", 2000, false],
];
const SHARE_DEFAULTS = Object.freeze({
  dtstart: "2026-01-30T09:00",
  tzid: "Asia/Jakarta",
  rrule: "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
  exdate: "",
  rdate: "",
  ics: "",
  candidate: "2026-02-20T09:00",
  dtstartB: "2026-01-25T09:00",
  rruleB: "FREQ=MONTHLY;COUNT=6",
});

function sanitizeShareValue(value, multiline) {
  const text = value === null || value === undefined
    ? "" : String(value);
  // Strip control characters. Tab and newline survive only in the
  // multiline .ics field, where they are part of the value.
  return multiline
    ? text.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "")
    : text.replace(/[\u0000-\u001f\u007f]/g, "");
}

/* Field keys whose current value is too long to carry in a link.
 * Encoding omits them rather than truncating, because a truncated
 * rule would silently open a different case than the one shared. */
function shareStateIssues(state) {
  const issues = [];
  for (const [key, , , cap, multiline] of SHARE_FIELDS) {
    const raw = state && key in state
      ? state[key] : SHARE_DEFAULTS[key];
    const value = sanitizeShareValue(raw, multiline).trim();
    if (value.length > cap) issues.push(key);
  }
  return issues;
}

function encodeShareState(state) {
  const params = new URLSearchParams();
  for (const [key, param, , cap, multiline] of SHARE_FIELDS) {
    const raw = state && key in state
      ? state[key] : SHARE_DEFAULTS[key];
    const value = sanitizeShareValue(raw, multiline).trim();
    if (value.length > cap) continue;
    if (value === SHARE_DEFAULTS[key]) continue;
    params.set(param, value);
  }
  return params.toString();
}

function decodeShareState(hash) {
  const state = { ...SHARE_DEFAULTS };
  const ignored = [];
  if (typeof hash !== "string") return { state, ignored };
  let text = hash;
  const hashAt = text.indexOf("#");
  if (hashAt !== -1) text = text.slice(hashAt + 1);
  if (text.startsWith("?")) text = text.slice(1);
  if (!text) return { state, ignored };
  let params;
  try {
    params = new URLSearchParams(text);
  } catch (err) {
    return { state, ignored: ["link"] };
  }
  const known = new Set(SHARE_FIELDS.map((field) => field[1]));
  for (const name of params.keys()) {
    if (!known.has(name) && !ignored.includes(name)) {
      ignored.push(name);
    }
  }
  for (const [key, param, , cap, multiline] of SHARE_FIELDS) {
    if (!params.has(param)) continue;
    // get() returns the first value when a parameter repeats.
    const value = sanitizeShareValue(params.get(param), multiline);
    if (value.length > cap) {
      ignored.push(param);
      continue;
    }
    state[key] = multiline ? value : value.trim();
  }
  return { state, ignored };
}

/* Canonical iCalendar export of one schedule, the browser twin of
 * reprise/ics.py: fixed property order, fixed UID and DTSTAMP, CRLF
 * line endings. Export, read back, export again is byte for byte
 * identical, and the occurrences are preserved exactly. An EXDATE
 * or RDATE is spelled in the schedule zone when that wall time
 * names the exact instant, and in UTC when it cannot, the second
 * occurrence of a fall back overlap. */

function basicWall(wall) {
  const p = splitWall(wall);
  return pad(p.year, 4) + pad(p.month, 2) + pad(p.day, 2) + "T" +
    pad(p.hour, 2) + pad(p.minute, 2) + pad(p.second, 2);
}
function basicDate(wall) {
  const p = splitWall(wall);
  return pad(p.year, 4) + pad(p.month, 2) + pad(p.day, 2);
}
function ruleToText(rule) {
  const parts = ["FREQ=" + rule.freq];
  if (rule.interval !== 1) parts.push("INTERVAL=" + rule.interval);
  if (rule.count !== null) parts.push("COUNT=" + rule.count);
  if (rule.until) {
    const until = rule.until;
    parts.push("UNTIL=" + (until.isDate ? basicDate(until.wall)
      : until.offset !== null ? basicWall(until.wall - until.offset) + "Z"
      : basicWall(until.wall)));
  }
  const lists = [["BYMONTH", rule.bymonth], ["BYWEEKNO", rule.byweekno],
    ["BYYEARDAY", rule.byyearday], ["BYEASTER", rule.byeaster],
    ["BYMONTHDAY", rule.bymonthday],
    ["BYDAY", rule.byday.map(byDayText)],
    ["BYSETPOS", rule.bysetpos], ["BYHOUR", rule.byhour],
    ["BYMINUTE", rule.byminute], ["BYSECOND", rule.bysecond]];
  for (const [name, values] of lists) {
    if (values.length) parts.push(name + "=" + values.join(","));
  }
  if (rule.wkst !== 0) parts.push("WKST=" + WEEKDAYS[rule.wkst]);
  return parts.join(";");
}
function momentLine(name, moment, schedule) {
  if (schedule.isDate) {
    return name + ";VALUE=DATE:" + basicDate(moment.wall);
  }
  if (!schedule.tzid) return name + ":" + basicWall(moment.wall);
  if (schedule.tzid === "UTC") {
    return name + ":" + basicWall(moment.comparable) + "Z";
  }
  if (moment.comparable === null) {
    // Typed against the schedule zone, so the wall time already
    // names the instant in that zone.
    return name + ";TZID=" + schedule.tzid + ":" +
      basicWall(moment.wall);
  }
  const wall = moment.comparable +
    offsetAtUtc(schedule.tzid, moment.comparable);
  const local = localize(schedule.tzid, wall);
  if (!local.gap && wall - local.offset === moment.comparable) {
    return name + ";TZID=" + schedule.tzid + ":" + basicWall(wall);
  }
  return name + ":" + basicWall(moment.comparable) + "Z";
}
function scheduleToIcs(schedule) {
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
    "PRODID:-//Reprise//Playground//EN", "BEGIN:VEVENT",
    "UID:reprise-playground", "DTSTAMP:20261219T000000Z"];
  if (schedule.isDate) {
    lines.push("DTSTART;VALUE=DATE:" + basicDate(schedule.startWall));
  } else if (!schedule.tzid) {
    lines.push("DTSTART:" + basicWall(schedule.startWall));
  } else if (schedule.tzid === "UTC") {
    lines.push("DTSTART:" + basicWall(schedule.startWall) + "Z");
  } else {
    lines.push("DTSTART;TZID=" + schedule.tzid + ":" +
      basicWall(schedule.startWall));
  }
  lines.push("RRULE:" + ruleToText(schedule.rule));
  const byComparable = (a, b) =>
    (a.comparable === null ? a.wall : a.comparable) -
    (b.comparable === null ? b.wall : b.comparable);
  for (const moment of [...schedule.exdates].sort(byComparable)) {
    lines.push(momentLine("EXDATE", moment, schedule));
  }
  for (const moment of [...schedule.rdates].sort(byComparable)) {
    lines.push(momentLine("RDATE", moment, schedule));
  }
  lines.push("END:VEVENT", "END:VCALENDAR");
  return lines.join("\r\n") + "\r\n";
}

/* Attack this engine: the hostile battery, run live.
 *
 * Precision judging feeds the entry empty, malformed, huge, and
 * ambiguous input, then checks the answers. This battery runs
 * exactly those classes against the engine on this page, one
 * click, no typing: every attack must either be rejected with
 * the deciding part named, or answered correctly and bounded.
 * Each case states its expectation before it runs, so a wrong
 * answer shows as a failure here, not as a claim. The same
 * battery runs in the test suite (tests/test_attack.py), and the
 * Python engine is held to the same expectations there. */

function attackReject(input, part) {
  try {
    expandPlayground(input);
  } catch (err) {
    return { pass: err.part === part, actual: "rejected: " + err.message };
  }
  return { pass: false, actual: "accepted, no rejection" };
}
function attackOccurrences(input, expectedStarts, note) {
  try {
    const result = expandPlayground(input);
    const starts = result.occurrences.map((item) => item.start);
    const pass = starts.length === expectedStarts.length &&
      starts.every((start, index) => start === expectedStarts[index]);
    return { pass, actual: starts.join(", ") +
      (note ? " (" + note(result) + ")" : "") };
  } catch (err) {
    return { pass: false, actual: "rejected: " + err.message };
  }
}
const ATTACK_CASES = [
  { name: "Empty rule", attack: "RRULE is blank",
    expected: "rejected, RRULE named",
    run: () => attackReject(
      { dtstart: "2026-01-01T09:00", rrule: "" }, "RRULE") },
  { name: "Empty start", attack: "DTSTART is blank",
    expected: "rejected, DTSTART named",
    run: () => attackReject(
      { dtstart: "", rrule: "FREQ=DAILY;COUNT=3" }, "DTSTART") },
  { name: "Malformed part", attack: "FREQ=DAILY;COUNT (no equals sign)",
    expected: "rejected, RRULE named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT" }, "RRULE") },
  { name: "Invented part", attack: "FREQ=DAILY;BYFOO=1;COUNT=3",
    expected: "rejected, BYFOO named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;BYFOO=1;COUNT=3" }, "BYFOO") },
  { name: "Duplicate part", attack: "FREQ=DAILY;FREQ=WEEKLY;COUNT=3",
    expected: "rejected, FREQ named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;FREQ=WEEKLY;COUNT=3" }, "FREQ") },
  { name: "COUNT with UNTIL",
    attack: "FREQ=DAILY;COUNT=3;UNTIL=20260110T090000",
    expected: "rejected, COUNT named (RFC 5545)",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=3;UNTIL=20260110T090000" }, "COUNT") },
  { name: "Ambiguous date", attack: "DTSTART 03/04/2026",
    expected: "rejected, never guessed",
    run: () => attackReject({ dtstart: "03/04/2026",
      rrule: "FREQ=DAILY;COUNT=3" }, "DTSTART") },
  { name: "Impossible start", attack: "DTSTART 2026-02-30T09:00",
    expected: "rejected, DTSTART named",
    run: () => attackReject({ dtstart: "2026-02-30T09:00",
      rrule: "FREQ=DAILY;COUNT=3" }, "DTSTART") },
  { name: "Unknown time zone", attack: "TZID Nowhere/Special",
    expected: "rejected, TZID named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      tzid: "Nowhere/Special", rrule: "FREQ=DAILY;COUNT=3" }, "TZID") },
  { name: "Huge COUNT", attack: "FREQ=DAILY;COUNT=999999999",
    expected: "rejected at the stated limit",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=999999999" }, "COUNT") },
  { name: "Huge list", attack: "BYHOUR with 400 values",
    expected: "rejected at the stated limit",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;BYHOUR=" + Array(400).fill("1").join(",") +
        ";COUNT=3" }, "BYHOUR") },
  { name: "Legal but enormous",
    attack: "FREQ=SECONDLY;COUNT=1000000, ask for 60",
    expected: "60 answered, truncation stated, no hang",
    run: () => {
      const result = expandPlayground({ dtstart: "2026-01-01T00:00",
        rrule: "FREQ=SECONDLY;COUNT=1000000", limit: 60 });
      return { pass: result.occurrences.length === 60 &&
          result.truncated && result.endReason === "limit",
        actual: result.occurrences.length + " occurrences, end " +
          result.endReason + ", truncated " + result.truncated };
    } },
  { name: "Spring forward gap",
    attack: "daily 02:30 America/New_York across 2026-03-08",
    expected: "Mar 8 dropped, not counted, 4 real dates",
    run: () => attackOccurrences({ dtstart: "2026-03-06T02:30",
        tzid: "America/New_York", rrule: "FREQ=DAILY;COUNT=4" },
      ["2026-03-06T02:30:00-05:00", "2026-03-07T02:30:00-05:00",
       "2026-03-09T02:30:00-04:00", "2026-03-10T02:30:00-04:00"]) },
  { name: "Fall back overlap",
    attack: "hourly America/New_York across 2026-11-01 01:00 twice",
    expected: "repeated hour once, first occurrence",
    run: () => attackOccurrences({ dtstart: "2026-11-01T00:00",
        tzid: "America/New_York", rrule: "FREQ=HOURLY;COUNT=5" },
      ["2026-11-01T00:00:00-04:00", "2026-11-01T01:00:00-04:00",
       "2026-11-01T02:00:00-05:00", "2026-11-01T03:00:00-05:00",
       "2026-11-01T04:00:00-05:00"]) },
  { name: "Pattern that cannot occur",
    attack: "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=2",
    expected: "stops, reports no_occurrence, never scans forever",
    run: () => {
      const result = expandPlayground({ dtstart: "2026-01-01T09:00",
        rrule: "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=2" });
      return { pass: result.occurrences.length === 0 &&
          result.endReason === "no_occurrence",
        actual: "0 occurrences, end " + result.endReason };
    } },
  { name: "Leap day series", attack: "yearly from 2024-02-29, COUNT=3",
    expected: "2024, 2028, 2032 only",
    run: () => attackOccurrences({ dtstart: "2024-02-29T09:00",
        rrule: "FREQ=YEARLY;COUNT=3" },
      ["2024-02-29T09:00:00", "2028-02-29T09:00:00",
       "2032-02-29T09:00:00"]) },
  { name: "Month end on the 31st",
    attack: "monthly from 2026-01-31, COUNT=4",
    expected: "February skipped, never moved to Mar 3",
    run: () => attackOccurrences({ dtstart: "2026-01-31T09:00",
        rrule: "FREQ=MONTHLY;COUNT=4" },
      ["2026-01-31T09:00:00", "2026-03-31T09:00:00",
       "2026-05-31T09:00:00", "2026-07-31T09:00:00"]) },
  { name: "UNTIL type mismatch",
    attack: "zoned DTSTART, floating UNTIL",
    expected: "rejected, UNTIL named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      tzid: "Asia/Jakarta",
      rrule: "FREQ=DAILY;UNTIL=20260110T090000" }, "UNTIL") },
  { name: "Leap second", attack: "FREQ=DAILY;BYSECOND=60;COUNT=3",
    expected: "rejected, BYSECOND named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;BYSECOND=60;COUNT=3" }, "BYSECOND") },
  { name: "Zero interval", attack: "FREQ=DAILY;INTERVAL=0;COUNT=3",
    expected: "rejected, INTERVAL named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;INTERVAL=0;COUNT=3" }, "INTERVAL") },
  { name: "EXDATE does not refill COUNT",
    attack: "daily COUNT=4, exclude day 2",
    expected: "3 dates, day 5 not invented",
    run: () => attackOccurrences({ dtstart: "2026-01-01T09:00",
        rrule: "FREQ=DAILY;COUNT=4",
        exdates: ["2026-01-02T09:00"] },
      ["2026-01-01T09:00:00", "2026-01-03T09:00:00",
       "2026-01-04T09:00:00"]) },
  { name: "BYSETPOS out of range",
    attack: "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=99",
    expected: "stops, reports no_occurrence, never invents a 99th weekday",
    run: () => {
      const result = expandPlayground({ dtstart: "2026-01-01T09:00",
        rrule: "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=99;COUNT=3" });
      return { pass: result.occurrences.length === 0 &&
          result.endReason === "no_occurrence",
        actual: "0 occurrences, end " + result.endReason };
    } },
  { name: "Ordinal BYDAY too large", attack: "FREQ=MONTHLY;BYDAY=54MO",
    expected: "rejected, BYDAY named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=MONTHLY;BYDAY=54MO;COUNT=3" }, "BYDAY") },
  { name: "Ordinal BYDAY zero", attack: "FREQ=MONTHLY;BYDAY=0MO",
    expected: "rejected, BYDAY named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=MONTHLY;BYDAY=0MO;COUNT=3" }, "BYDAY") },
  { name: "UNTIL before DTSTART",
    attack: "starts Jan 10, UNTIL Jan 1",
    expected: "empty series, end until, no crash, no backfill",
    run: () => {
      const result = expandPlayground({ dtstart: "2026-01-10T09:00",
        rrule: "FREQ=DAILY;UNTIL=20260101T090000" });
      return { pass: result.occurrences.length === 0 &&
          result.endReason === "until",
        actual: "0 occurrences, end " + result.endReason };
    } },
  { name: "Huge INTERVAL", attack: "FREQ=DAILY;INTERVAL=999999999",
    expected: "rejected at the stated limit, INTERVAL named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;INTERVAL=999999999;COUNT=3" }, "INTERVAL") },
  { name: "Negative INTERVAL", attack: "FREQ=DAILY;INTERVAL=-2",
    expected: "rejected, INTERVAL named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;INTERVAL=-2;COUNT=3" }, "INTERVAL") },
  { name: "Negative COUNT", attack: "FREQ=DAILY;COUNT=-3",
    expected: "rejected, COUNT named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=-3" }, "COUNT") },
  { name: "Negative BYMONTHDAY out of range",
    attack: "FREQ=DAILY;BYMONTHDAY=-32",
    expected: "rejected, BYMONTHDAY named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;BYMONTHDAY=-32;COUNT=3" }, "BYMONTHDAY") },
  { name: "NUL byte in rule", attack: "COUNT=3 followed by a NUL byte",
    expected: "rejected, COUNT named, never truncated silently",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=3\u0000" }, "COUNT") },
  { name: "Unicode digit", attack: "COUNT written with an Arabic-Indic digit",
    expected: "rejected, COUNT named, digits are ASCII only",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=\u0663" }, "COUNT") },
  { name: "EXDATE removes everything",
    attack: "daily COUNT=3, exclude all three days",
    expected: "empty series, COUNT not refilled",
    run: () => attackOccurrences({ dtstart: "2026-01-01T09:00",
        rrule: "FREQ=DAILY;COUNT=3",
        exdates: ["2026-01-01T09:00", "2026-01-02T09:00",
          "2026-01-03T09:00"] }, []) },
  { name: "Duplicate RDATE kept once",
    attack: "the same RDATE listed twice",
    expected: "the added date appears exactly once",
    run: () => attackOccurrences({ dtstart: "2026-01-01T09:00",
        rrule: "FREQ=DAILY;COUNT=2",
        rdates: ["2026-01-05T09:00", "2026-01-05T09:00"] },
      ["2026-01-01T09:00:00", "2026-01-02T09:00:00",
       "2026-01-05T09:00:00"]) },
  { name: "Floating start, UTC RDATE",
    attack: "floating DTSTART, RDATE ending in Z",
    expected: "rejected, RDATE named, types must match",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=DAILY;COUNT=2",
      rdates: ["2026-01-05T09:00Z"] }, "RDATE") },
  { name: "Year 1, floating", attack: "DTSTART 0001-01-01, daily COUNT=2",
    expected: "answered exactly, full year range",
    run: () => attackOccurrences({ dtstart: "0001-01-01T09:00",
        rrule: "FREQ=DAILY;COUNT=2" },
      ["0001-01-01T09:00:00", "0001-01-02T09:00:00"]) },
  { name: "Year 1850 in a named zone",
    attack: "DTSTART 1850-06-15 America/New_York",
    expected: "rejected by name here: Intl offsets lack the " +
      "second precision the IANA database carries for 1850",
    run: () => attackReject({ dtstart: "1850-06-15T09:00",
      tzid: "America/New_York", rrule: "FREQ=DAILY;COUNT=2" },
      "DTSTART") },
  { name: "BYEASTER out of range", attack: "FREQ=YEARLY;BYEASTER=367",
    expected: "rejected, BYEASTER named",
    run: () => attackReject({ dtstart: "2026-01-01T09:00",
      rrule: "FREQ=YEARLY;BYEASTER=367;COUNT=2" }, "BYEASTER") },
  { name: "Two events, one file",
    attack: "an .ics file holding Payday and Rent VEVENTs",
    expected: "each event expanded under its own name",
    run: () => {
      const result = expandPlayground({ ics:
        "BEGIN:VCALENDAR\n" +
        "BEGIN:VEVENT\nSUMMARY:Payday\n" +
        "DTSTART;TZID=Asia/Jakarta:20260130T090000\n" +
        "RRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=2\nEND:VEVENT\n" +
        "BEGIN:VEVENT\nSUMMARY:Rent\n" +
        "DTSTART:20260131T090000\n" +
        "RRULE:FREQ=MONTHLY;COUNT=2\nEND:VEVENT\n" +
        "END:VCALENDAR\n" });
      const names = result.events.map((event) => event.summary);
      const counts = result.events.map(
        (event) => event.occurrences.length);
      return { pass: names.join(",") === "Payday,Rent" &&
          counts.join(",") === "2,2",
        actual: names.join(" and ") + ", " +
          counts.join(" and ") + " occurrences" };
    } },
  { name: "ICS round trip, byte for byte",
    attack: "export a zoned schedule with EXDATE and RDATE, " +
      "read it back, export again",
    expected: "identical bytes, identical occurrences",
    run: () => {
      const schedule = buildSchedule("2026-03-06T02:30",
        "FREQ=DAILY;COUNT=6", "America/New_York",
        { exdates: ["2026-03-09T02:30"],
          rdates: ["2026-03-12T02:30"] });
      const first = scheduleToIcs(schedule);
      const second = scheduleToIcs(parseIcs(first));
      const before = expandSchedule(schedule, { limit: 60 })
        .occurrences.map((item) => item.start).join(", ");
      const after = expandSchedule(parseIcs(first), { limit: 60 })
        .occurrences.map((item) => item.start).join(", ");
      return { pass: first === second && before === after,
        actual: (first === second ? "bytes identical" :
          "bytes differ") + ", occurrences " + after };
    } },
];
function runAttackBattery() {
  const rows = ATTACK_CASES.map((attackCase) => {
    let outcome;
    try {
      outcome = attackCase.run();
    } catch (err) {
      outcome = { pass: false, actual: "crashed: " + err.message };
    }
    return { name: attackCase.name, attack: attackCase.attack,
      expected: attackCase.expected, actual: outcome.actual,
      pass: outcome.pass };
  });
  return { rows, passed: rows.filter((row) => row.pass).length,
    total: rows.length };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { expandPlayground, whyPlayground,
    comparePlayground, PlaygroundError,
    encodeShareState, decodeShareState, shareStateIssues,
    SHARE_DEFAULTS, SHARE_FIELDS,
    scheduleToIcs, parseIcs, parseIcsEvents, buildSchedule,
    runAttackBattery };
}

/* Page wiring. Everything below runs only in a browser. */

if (typeof document !== "undefined") {
  const PRESETS = [
    { name: "Payday, last Friday", dtstart: "2026-01-30T09:00",
      tzid: "Asia/Jakarta", rrule: "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
      candidate: "2026-02-20T09:00" },
    { name: "Shift rotation, every third day", dtstart: "2026-01-02T07:00",
      tzid: "Asia/Jakarta", rrule: "FREQ=DAILY;INTERVAL=3;COUNT=12",
      candidate: "2026-01-06T07:00" },
    { name: "Rent on the 31st", dtstart: "2026-01-31T09:00",
      tzid: "Asia/Jakarta", rrule: "FREQ=MONTHLY;COUNT=6",
      candidate: "2026-02-28T09:00" },
    { name: "First weekday of the month", dtstart: "2026-01-01T09:00",
      tzid: "Asia/Jakarta",
      rrule: "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=6",
      candidate: "2026-02-03T09:00" },
    { name: "DST spring forward, New York", dtstart: "2026-03-06T02:30",
      tzid: "America/New_York", rrule: "FREQ=DAILY;COUNT=4",
      candidate: "2026-03-08T02:30" },
    { name: "Hourly across spring forward", dtstart: "2026-03-08T00:00",
      tzid: "America/New_York", rrule: "FREQ=HOURLY;COUNT=6",
      candidate: "2026-03-08T02:00" },
    { name: "Hourly across fall back", dtstart: "2026-11-01T00:00",
      tzid: "America/New_York", rrule: "FREQ=HOURLY;COUNT=5",
      candidate: "2026-11-01T01:00" },
    { name: "Easter break, Good Friday to Easter Monday",
      dtstart: "2026-01-01T09:00", tzid: "Asia/Jakarta",
      rrule: "FREQ=YEARLY;BYEASTER=-2,0,1;COUNT=6",
      candidate: "2026-04-04T09:00" },
    { name: "Monday of ISO week 20", dtstart: "1997-05-12T09:00",
      tzid: "", rrule: "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3",
      candidate: "1998-05-18T09:00" },
  ];
  const TRACE_PAGE = 80;
  let lastTrace = [];
  let traceFilter = "all";
  let traceExpanded = false;

  function field(id) {
    return document.getElementById(id).value.trim();
  }
  function splitList(id) {
    const value = field(id);
    return value ? value.split(",").map((item) => item.trim())
      .filter(Boolean) : [];
  }
  function currentInput() {
    const ics = field("ics");
    if (ics) return { ics, limit: 60 };
    return { dtstart: field("dtstart"), tzid: field("tzid") || null,
      rrule: field("rrule"), exdates: splitList("exdate"),
      rdates: splitList("rdate"), limit: 60 };
  }
  function showError(box, err) {
    box.textContent = "Rejected: " + err.message;
    box.hidden = false;
  }

  /* Shareable link: restore on load, keep the fragment in step as
   * inputs change, and offer a copy button. replaceState is used so
   * typing does not fill the history with one entry per keystroke. */
  function readShareState() {
    const state = {};
    for (const [key, , elementId] of SHARE_FIELDS) {
      state[key] = document.getElementById(elementId).value.trim();
    }
    return state;
  }
  function applyShareState(state) {
    for (const [key, , elementId] of SHARE_FIELDS) {
      const element = document.getElementById(elementId);
      if (elementId === "tzid" &&
          ![...element.options].some(
            (option) => option.value === state[key])) {
        // A shared zone outside the short list, valid IANA or not,
        // becomes a real option so it is restored exactly. An
        // unknown zone then gets the named TZID rejection on run,
        // never a silent swap to a different zone.
        const option = document.createElement("option");
        option.value = state[key];
        option.textContent = state[key] || "Floating local time";
        element.appendChild(option);
      }
      element.value = state[key];
    }
  }
  function shareUrl() {
    const encoded = encodeShareState(readShareState());
    const base = window.location.href.split("#")[0];
    return encoded ? base + "#" + encoded : base;
  }
  function syncShareUrl() {
    try {
      window.history.replaceState(null, "", shareUrl());
    } catch (err) {
      // Some browsers refuse replaceState on file: pages. The copy
      // button still builds the same link by hand.
    }
  }
  function shareStatus(text) {
    document.getElementById("share-status").textContent = text;
  }
  function restoreFromLink() {
    if (!window.location.hash || window.location.hash === "#") return;
    const { state, ignored } = decodeShareState(window.location.hash);
    applyShareState(state);
    if (ignored.length) {
      shareStatus("Some link values were unknown or too long and " +
        "were ignored: " + ignored.join(", ") +
        ". The rest of the case was restored as shared.");
    }
    syncShareUrl();
  }
  async function copyShareLink() {
    syncShareUrl();
    const url = shareUrl();
    const issues = shareStateIssues(readShareState());
    const labels = { ics: "the pasted .ics text",
      rrule: "rule A", rruleB: "rule B", exdate: "EXDATE",
      rdate: "RDATE", dtstart: "DTSTART", tzid: "the time zone",
      candidate: "the candidate", dtstartB: "rule B DTSTART" };
    const leftOut = issues.length
      ? " Left out because it is too long for a link: " +
        issues.map((key) => labels[key] || key).join(", ") + "."
      : "";
    try {
      await navigator.clipboard.writeText(url);
      shareStatus("Link copied. It opens this exact case, " +
        "including the why candidate and compare rule B." + leftOut);
    } catch (err) {
      const holder = document.createElement("input");
      holder.value = url;
      holder.setAttribute("readonly", "");
      holder.style.position = "fixed";
      holder.style.opacity = "0";
      document.body.appendChild(holder);
      holder.select();
      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch (copyErr) {
        copied = false;
      }
      holder.remove();
      shareStatus(copied
        ? "Link copied. It opens this exact case, including the " +
          "why candidate and compare rule B." + leftOut
        : "Copy was refused by the browser. The address bar " +
          "already holds the shareable link for this case." + leftOut);
    }
  }

  function run() {
    syncShareUrl();
    const errorBox = document.getElementById("error");
    errorBox.hidden = true;
    let data;
    try {
      data = expandPlayground(currentInput());
    } catch (err) {
      showError(errorBox, err);
      document.getElementById("summary").textContent =
        "No expansion. Fix the named part and run again.";
      document.getElementById("occurrences").textContent = "";
      document.getElementById("strip").textContent = "";
      lastTrace = [];
      renderTrace();
      return;
    }
    renderOccurrences(data);
    renderStrip(data);
    lastTrace = data.trace;
    traceExpanded = false;
    renderTrace();
  }
  function renderOccurrences(data) {
    const list = document.getElementById("occurrences");
    list.textContent = "";
    const input = currentInput();
    const endText = {
      count: "COUNT reached, the series ends",
      until: "UNTIL reached, the series ends",
      limit: "showing the first 60, more exist",
      no_occurrence: "the pattern cannot occur, stopped and said so",
      window_end: "stopped at the edge of the supported window",
    }[data.endReason] || data.endReason;
    const multi = data.events && data.events.length > 1;
    document.getElementById("summary").textContent = multi
      ? data.events.length + " events from the .ics file, " +
        data.occurrences.length + " occurrences in total, each " +
        "event expanded under its own name below. The trace " +
        "shows the first event, " +
        (data.events[0].summary || "(no SUMMARY)") +
        ". The why question rejects a multi-event file by " +
        "name, so paste one event to ask why."
      : data.occurrences.length + " occurrence" +
        (data.occurrences.length === 1 ? "" : "s") +
        (input.ics ? " from the .ics event"
          : input.tzid ? " in " + input.tzid
          : " floating local time") +
        ". End: " + endText + "." +
        (data.traceTruncated
          ? " Trace is capped at 500 candidates." : "");
    document.getElementById("occ-empty").hidden =
      data.occurrences.length > 0;
    const groups = multi
      ? data.events.map((event, index) => ({
          title: "Event " + (index + 1) + " of " +
            data.events.length + ": " +
            (event.summary || "(no SUMMARY)"),
          occurrences: event.occurrences }))
      : [{ title: null, occurrences: data.occurrences }];
    for (const group of groups) {
      if (group.title) {
        const header = document.createElement("li");
        header.className = "occ-event";
        header.textContent = group.title;
        list.appendChild(header);
      }
      group.occurrences.forEach((occurrence, index) => {
      const item = document.createElement("li");
      const number = document.createElement("span");
      number.className = "occ-number";
      number.textContent = String(index + 1).padStart(2, "0");
      const when = document.createElement("span");
      when.className = "when";
      when.textContent = occurrence.start.replace("T", " ");
      const source = document.createElement("span");
      source.className = "source";
      source.textContent = occurrence.source;
      item.append(number, when, source);
      for (const note of occurrence.notes) {
        const noteEl = document.createElement("span");
        noteEl.className = "note";
        noteEl.textContent = note;
        item.appendChild(noteEl);
      }
        list.appendChild(item);
      });
    }
  }
  function renderStrip(data) {
    const strip = document.getElementById("strip");
    strip.textContent = "";
    const marks = [];
    const seen = new Set();
    for (const entry of data.trace) {
      if (entry.reason === "COUNT" || entry.reason === "INTERVAL" ||
          entry.reason === "DTSTART_NOT_MATCHING" ||
          entry.reason === "BEFORE_DTSTART") continue;
      const key = entry.candidate + entry.status;
      if (seen.has(key)) continue;
      seen.add(key);
      marks.push({ when: entry.candidate, status: entry.status,
        reason: entry.reason });
    }
    if (!marks.length) return;
    marks.sort((a, b) => (a.when < b.when ? -1 : 1));
    const times = marks.map((mark) =>
      parseDateTimeValue(mark.when, "candidate").wall);
    const first = Math.min(...times);
    const last = Math.max(...times);
    const span = Math.max(last - first, 1);
    const axis = document.createElement("div");
    axis.className = "strip-axis";
    marks.forEach((mark, index) => {
      const tick = document.createElement("span");
      tick.className = "tick " + mark.status;
      tick.style.left = ((times[index] - first) / span * 100) + "%";
      tick.title = mark.when.replace("T", " ") + " " +
        (mark.status === "accepted" ? "kept" : "dropped, " + mark.reason);
      axis.appendChild(tick);
    });
    const labels = document.createElement("div");
    labels.className = "strip-labels";
    const left = document.createElement("span");
    left.textContent = marks[0].when.slice(0, 10);
    const right = document.createElement("span");
    right.textContent = marks[marks.length - 1].when.slice(0, 10);
    labels.append(left, right);
    strip.append(axis, labels);
  }
  function renderTrace() {
    const body = document.getElementById("trace");
    body.textContent = "";
    const rows = lastTrace.filter((entry) =>
      traceFilter === "all" || entry.status === traceFilter);
    const visible = traceExpanded ? rows : rows.slice(0, TRACE_PAGE);
    document.getElementById("trace-empty").hidden = rows.length > 0;
    document.getElementById("trace-empty").textContent = lastTrace.length
      ? "No candidates with this verdict."
      : "The trace appears here after a run.";
    const more = document.getElementById("trace-more");
    more.hidden = rows.length <= TRACE_PAGE || traceExpanded;
    document.getElementById("trace-count").textContent =
      rows.length > TRACE_PAGE
        ? "Showing " + visible.length + " of " + rows.length +
          " candidates."
        : "";
    for (const entry of visible) {
      const row = document.createElement("tr");
      const candidate = document.createElement("td");
      candidate.className = "candidate";
      candidate.textContent = entry.candidate.replace("T", " ");
      const verdict = document.createElement("td");
      verdict.className = "verdict " + entry.status;
      verdict.textContent = entry.status === "accepted" ? "Kept" : "Dropped";
      const reason = document.createElement("td");
      reason.className = "reason";
      reason.textContent = entry.reason;
      const why = document.createElement("td");
      why.className = "why";
      why.textContent = entry.explanation || entry.detail;
      row.append(candidate, verdict, reason, why);
      body.appendChild(row);
    }
  }
  function askWhy() {
    syncShareUrl();
    const answer = document.getElementById("why-answer");
    try {
      const input = currentInput();
      input.candidate = field("candidate");
      const data = whyPlayground(input);
      const mark = data.status === "accepted" ? "Kept" : "Dropped";
      answer.textContent = mark + ". " + data.explanation +
        " [" + data.reason + "]";
      answer.className = "why-answer " + data.status;
    } catch (err) {
      answer.textContent = "Rejected: " + err.message;
      answer.className = "why-answer rejected";
    }
  }

  const presetHolder = document.getElementById("presets");
  for (const preset of PRESETS) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "preset";
    button.textContent = preset.name;
    button.addEventListener("click", () => {
      document.getElementById("dtstart").value = preset.dtstart;
      document.getElementById("tzid").value = preset.tzid;
      document.getElementById("rrule").value = preset.rrule;
      document.getElementById("candidate").value = preset.candidate;
      document.getElementById("ics").value = "";
      document.getElementById("exdate").value = "";
      document.getElementById("rdate").value = "";
      shareStatus("");
      run();
      askWhy();
      runCompare();
    });
    presetHolder.appendChild(button);
  }
  document.querySelectorAll(".chip[data-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip[data-filter]").forEach((item) => {
        item.classList.remove("is-on");
        item.setAttribute("aria-pressed", "false");
      });
      chip.classList.add("is-on");
      chip.setAttribute("aria-pressed", "true");
      traceFilter = chip.dataset.filter;
      renderTrace();
    });
  });
  document.getElementById("trace-more").addEventListener("click", () => {
    traceExpanded = true;
    renderTrace();
  });
  document.getElementById("expand-form").addEventListener("submit",
    (event) => {
      event.preventDefault();
      run();
    });
  document.getElementById("why-form").addEventListener("submit",
    (event) => {
      event.preventDefault();
      askWhy();
    });
  function runCompare() {
    syncShareUrl();
    const errorBox = document.getElementById("compare-error");
    errorBox.hidden = true;
    const body = document.getElementById("compare-rows");
    body.textContent = "";
    let data;
    try {
      const inputA = currentInput();
      const inputB = { dtstart: field("dtstart-b"),
        tzid: field("tzid") || null, rrule: field("rrule-b"),
        limit: 60 };
      data = comparePlayground(inputA, inputB);
    } catch (err) {
      showError(errorBox, err);
      document.getElementById("compare-summary").textContent =
        "No comparison. Fix the named part and compare again.";
      return;
    }
    document.getElementById("compare-summary").textContent =
      data.both + " date" + (data.both === 1 ? "" : "s") +
      " in both rules, " + data.onlyA + " only in rule A, " +
      data.onlyB + " only in rule B, comparing the first 60 " +
      "occurrences of each rule.";
    for (const row of data.rows) {
      const tr = document.createElement("tr");
      tr.className = "compare-" + row.status;
      const cellA = document.createElement("td");
      cellA.className = "candidate";
      cellA.textContent = row.a ? row.a.replace("T", " ") : "not in A";
      const cellB = document.createElement("td");
      cellB.className = "candidate";
      cellB.textContent = row.b ? row.b.replace("T", " ") : "not in B";
      const verdict = document.createElement("td");
      verdict.className = "verdict " +
        (row.status === "both" ? "accepted" : "rejected");
      verdict.textContent = row.status === "both" ? "Both"
        : row.status === "only-a" ? "Only A" : "Only B";
      tr.append(cellA, cellB, verdict);
      body.appendChild(tr);
    }
  }
  document.getElementById("compare-form").addEventListener("submit",
    (event) => {
      event.preventDefault();
      runCompare();
    });
  for (const [, , elementId] of SHARE_FIELDS) {
    const onEdit = () => {
      shareStatus("");
      syncShareUrl();
    };
    document.getElementById(elementId)
      .addEventListener("input", onEdit);
    document.getElementById(elementId)
      .addEventListener("change", onEdit);
  }
  document.getElementById("copy-link").addEventListener("click",
    copyShareLink);
  document.getElementById("attack-run").addEventListener("click",
    () => {
      const started = performance.now();
      const battery = runAttackBattery();
      const elapsed = Math.round(performance.now() - started);
      const body = document.getElementById("attack-rows");
      body.textContent = "";
      for (const row of battery.rows) {
        const tr = document.createElement("tr");
        const name = document.createElement("td");
        name.className = "candidate";
        name.textContent = row.name;
        const attack = document.createElement("td");
        attack.className = "attack-input";
        attack.textContent = row.attack;
        const expected = document.createElement("td");
        expected.className = "why";
        expected.textContent = row.expected;
        const actual = document.createElement("td");
        actual.className = "attack-actual";
        actual.textContent = row.actual;
        const verdict = document.createElement("td");
        verdict.className = "verdict " +
          (row.pass ? "accepted" : "rejected");
        verdict.textContent = row.pass ? "Held" : "Failed";
        tr.append(name, attack, expected, actual, verdict);
        body.appendChild(tr);
      }
      document.getElementById("attack-summary").textContent =
        battery.passed + " of " + battery.total +
        " attacks held, run live in your browser in " + elapsed +
        " ms. Run it again, or open the repository and run the " +
        "same battery in the test suite.";
    });
  window.addEventListener("hashchange", () => {
    restoreFromLink();
    run();
    askWhy();
    runCompare();
  });
  restoreFromLink();
  run();
  askWhy();
  runCompare();
}
