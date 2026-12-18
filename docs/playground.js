"use strict";
/*
 * Reprise playground engine: a declared subset of the Python engine,
 * ported to plain JavaScript so the page runs with no server.
 *
 * Supported here: FREQ=YEARLY, MONTHLY, WEEKLY, DAILY, HOURLY;
 * INTERVAL, COUNT, UNTIL, BYMONTH, BYMONTHDAY, BYDAY (including
 * ordinals such as 2TU and -1FR), BYSETPOS, BYHOUR, BYMINUTE,
 * BYSECOND, WKST. Time zones come from Intl. Years 1900 to 2200.
 *
 * Outside this subset (FREQ=MINUTELY, FREQ=SECONDLY, BYYEARDAY,
 * BYWEEKNO, BYEASTER, EXDATE, RDATE, .ics input) is rejected by name
 * with a pointer to the Python CLI, never answered approximately.
 * tests/test_playground.py proves this port against the Python
 * engine on a differential battery of expansions and why verdicts.
 */

const WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
const PLAYGROUND_FREQS = ["YEARLY", "MONTHLY", "WEEKLY", "DAILY", "HOURLY"];
const KNOWN_PARTS = new Set([
  "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYMONTH", "BYYEARDAY",
  "BYMONTHDAY", "BYDAY", "BYSETPOS", "BYHOUR", "BYMINUTE", "BYSECOND",
  "WKST", "BYWEEKNO", "BYEASTER",
]);
const MIN_YEAR = 1900;
const MAX_YEAR = 2200;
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
  return sign + pad(Math.floor(abs / 3600), 2) + ":" +
    pad(Math.floor((abs % 3600) / 60), 2);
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
    outsideSubset(part, "year " + year +
      " (the playground covers " + MIN_YEAR + " to " + MAX_YEAR + ")");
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
    if (name === "BYWEEKNO" || name === "BYEASTER" || name === "BYYEARDAY") {
      outsideSubset(name, name);
    }
    raw[name] = value;
  }
  if (!("FREQ" in raw)) fail("FREQ", "FREQ is required");
  const freq = raw.FREQ.toUpperCase();
  if (freq === "MINUTELY" || freq === "SECONDLY") {
    outsideSubset("FREQ", "FREQ=" + freq);
  }
  if (!PLAYGROUND_FREQS.includes(freq)) {
    fail("FREQ", "FREQ must be one of YEARLY, MONTHLY, WEEKLY, DAILY, " +
      "HOURLY in the playground");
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
    if (count > 1000000) fail("COUNT", "COUNT exceeds the limit 1000000");
  }
  const byday = "BYDAY" in raw ? parseByDay(raw.BYDAY) : [];
  if (freq !== "MONTHLY" && freq !== "YEARLY" &&
      byday.some((item) => item.ordinal)) {
    fail("BYDAY", "ordinal BYDAY such as 2TU needs FREQ=MONTHLY or FREQ=YEARLY");
  }
  if ("BYSETPOS" in raw && !["BYMONTH", "BYMONTHDAY", "BYDAY", "BYHOUR",
      "BYMINUTE", "BYSECOND"].some((name) => name in raw)) {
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
    bymonthday: intList(raw.BYMONTHDAY, "BYMONTHDAY", -31, 31, true),
    byday,
    bysetpos: intList(raw.BYSETPOS, "BYSETPOS", -366, 366, true),
    byhour: intList(raw.BYHOUR, "BYHOUR", 0, 23, false),
    byminute: intList(raw.BYMINUTE, "BYMINUTE", 0, 59, false),
    bysecond: intList(raw.BYSECOND, "BYSECOND", 0, 59, false),
    wkst,
  };
}

function buildSchedule(dtstartText, rruleText, tzid) {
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
    if (zone) fail("TZID", "TZID cannot apply to a DATE value");
    if (rule.byhour.length || rule.byminute.length || rule.bysecond.length) {
      fail("DTSTART", "BYHOUR, BYMINUTE, and BYSECOND need a " +
        "DATE-TIME DTSTART");
    }
  } else if (zone && start.offset !== null) {
    fail("TZID", "DTSTART cannot carry both TZID and a UTC offset");
  }
  let startWall = start.wall;
  if (!start.isDate && start.offset !== null) {
    // An offset DTSTART is an instant; the recurrence runs in UTC.
    startWall = start.wall - start.offset;
    zone = "UTC";
  }
  const aware = zone !== null;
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
  return { rule, startWall, tzid: zone, isDate: start.isDate };
}
function untilComparable(schedule) {
  const until = schedule.rule.until;
  if (!until) return null;
  if (until.isDate) return until.wall + 86399;
  return until.offset !== null ? until.wall - until.offset : until.wall;
}

/* Rule part checks, in the same order the Python engine applies
 * them, so a rejection names the same first deciding part. */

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
function dateRejection(schedule, dayNumber) {
  const rule = schedule.rule;
  const parts = splitWall(dayNumber * 86400);
  const start = splitWall(schedule.startWall);
  if (rule.bymonth.length && !rule.bymonth.includes(parts.month)) {
    return ["BYMONTH", "month " + parts.month + " is not in BYMONTH"];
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
  if (rule.freq === "YEARLY" && !rule.byday.length &&
      !rule.bymonthday.length) {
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

  function trace(candidate, status, reason, detail) {
    if (traceLimit === 0) return;
    if (result.trace.length < traceLimit) {
      result.trace.push({ candidate: formatWall(candidate), status,
        reason, detail });
    } else {
      result.traceTruncated = true;
    }
  }
  function traceOpen() {
    return traceLimit > 0 && result.trace.length < traceLimit;
  }
  function accept(candidate) {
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
    if (generated.length >= limit) {
      result.truncated = true;
      return [true, "limit"];
    }
    const notes = local.ambiguous
      ? ["ambiguous local time, first occurrence used"] : [];
    if (after === null || comparable > after) {
      if (generatedKeys.has(comparable)) {
        trace(candidate, "rejected", "DUPLICATE",
          "same instant already generated, kept once");
        return [false, ""];
      }
      generatedKeys.add(comparable);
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
  } else if (rule.freq === "HOURLY") {
    endReason = expandHourly(schedule, accept, trace, traceOpen,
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
  if (after === null && !generatedKeys.has(startComparable)) {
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

  for (const periodDays of datePeriods(schedule)) {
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
      const rejection = dateRejection(schedule, day);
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
  if (rule.freq === "DAILY") {
    let day = start.days;
    while (civilFromDays(day).year <= 9999) {
      yield [day];
      day += rule.interval;
    }
  } else if (rule.freq === "WEEKLY") {
    let weekStart = start.days - ((start.weekday - rule.wkst + 7) % 7);
    while (civilFromDays(weekStart).year <= 9999) {
      yield Array.from({ length: 7 }, (_, i) => weekStart + i);
      weekStart += 7 * rule.interval;
    }
  } else if (rule.freq === "MONTHLY") {
    let year = start.year;
    let month = start.month;
    while (year <= 9999) {
      const first = daysFromCivil(year, month, 1);
      yield Array.from({ length: daysInMonth(year, month) },
        (_, i) => first + i);
      month += rule.interval;
      year += Math.floor((month - 1) / 12);
      month = ((month - 1) % 12) + 1;
    }
  } else {
    let year = start.year;
    while (year <= 9999) {
      const months = rule.bymonth.length
        ? rule.bymonth : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
      const days = [];
      for (const month of months) {
        const first = daysFromCivil(year, month, 1);
        for (let i = 0; i < daysInMonth(year, month); i += 1) {
          days.push(first + i);
        }
      }
      yield days;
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

function expandHourly(schedule, accept, trace, traceOpen, traceLimit,
                      result, until) {
  const rule = schedule.rule;
  const startWall = schedule.startWall;
  const start = splitWall(startWall);
  const anchor = startWall - start.minute * 60 - start.second;
  const step = rule.interval * 3600;
  const minutes = rule.byminute.length ? rule.byminute : [start.minute];
  const seconds = rule.bysecond.length ? rule.bysecond : [start.second];
  const offsets = [];
  for (const m of minutes) for (const s of seconds) offsets.push(m * 60 + s);
  const total = offsets.length;
  const selected = bysetposIndexes(total, rule.bysetpos);
  if (selected !== null && selected.size === 0) {
    trace(startWall, "rejected", "BYSETPOS",
      "each period has " + total + " candidate(s), BYSETPOS wants " +
      rule.bysetpos.join(", "));
    result.truncated = true;
    return "no_occurrence";
  }
  if (rule.byhour.length) {
    const cycle = 24 / gcd(rule.interval, 24);
    let reachable = false;
    for (let k = 0; k < cycle; k += 1) {
      if (rule.byhour.includes((start.hour + k * rule.interval) % 24)) {
        reachable = true;
        break;
      }
    }
    if (!reachable) {
      trace(startWall, "rejected", "BYHOUR",
        "no period on the INTERVAL grid can satisfy the BYHOUR " +
        "limit");
      result.truncated = true;
      return "no_occurrence";
    }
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
    if (period - lastProgress > horizon) {
      result.truncated = true;
      return "no_occurrence";
    }
    if (until !== null && period > anchor) {
      const local = localize(schedule.tzid, period);
      const comparable = local.offset === null
        ? period : period - local.offset;
      if (!local.gap && comparable > until &&
          period - 86400 > until) {
        return "until";
      }
    }
    const beforePeriod = result.generated;
    const parts = splitWall(period);
    let rejection = dateRejection(schedule, parts.days);
    if (!rejection && rule.byhour.length &&
        !rule.byhour.includes(parts.hour)) {
      rejection = ["BYHOUR", "hour " + parts.hour + " is not in BYHOUR=" +
        rule.byhour.join(",")];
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
      period += step;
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
  if (rule.freq === "HOURLY") {
    const deltaHours = Math.floor(
      (wall - parts.minute * 60 - parts.second -
        (schedule.startWall - start.minute * 60 - start.second)) / 3600);
    return deltaHours % rule.interval === 0;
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
  return (parts.year - start.year) % rule.interval === 0;
}
function candidateTimeRejection(schedule, wall) {
  const rule = schedule.rule;
  const start = splitWall(schedule.startWall);
  const parts = splitWall(wall);
  if (rule.freq === "HOURLY") {
    if (rule.byhour.length && !rule.byhour.includes(parts.hour)) {
      return ["BYHOUR", "hour " + parts.hour + " is not in BYHOUR=" +
        rule.byhour.join(",")];
    }
    if (rule.byminute.length && !rule.byminute.includes(parts.minute)) {
      return ["BYMINUTE", "minute " + parts.minute +
        " is not in BYMINUTE=" + rule.byminute.join(",")];
    }
    if (!rule.byminute.length && parts.minute !== start.minute) {
      return ["DTSTART_DEFAULT", "no BYMINUTE given, so the DTSTART " +
        "minute " + start.minute + " is used"];
    }
    if (rule.bysecond.length && !rule.bysecond.includes(parts.second)) {
      return ["BYSECOND", "second " + parts.second +
        " is not in BYSECOND=" + rule.bysecond.join(",")];
    }
    if (!rule.bysecond.length && parts.second !== start.second) {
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
  if (rule.freq === "HOURLY") {
    const start = splitWall(schedule.startWall);
    const minutes = rule.byminute.length ? rule.byminute : [start.minute];
    const seconds = rule.bysecond.length ? rule.bysecond : [start.second];
    const offsets = [];
    for (const m of minutes) for (const s of seconds) {
      offsets.push(m * 60 + s);
    }
    const tod = parts.minute * 60 + parts.second;
    return [offsets.indexOf(tod) + 1, offsets.length];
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
    period = [];
    const months = rule.bymonth.length
      ? rule.bymonth : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
    for (const month of months) {
      const first = daysFromCivil(parts.year, month, 1);
      for (let i = 0; i < daysInMonth(parts.year, month); i += 1) {
        period.push(first + i);
      }
    }
  }
  const surviving = period.filter(
    (day) => dateRejection(schedule, day) === null);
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
      detail, instance: null }, extra || {});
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
  const rejection = dateRejection(schedule, parts.days);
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

/* Public entry points used by the page and the differential test. */

function expandPlayground(input) {
  const schedule = buildSchedule(input.dtstart, input.rrule,
    input.tzid || null);
  return expandSchedule(schedule, { limit: input.limit || 60 });
}
function whyPlayground(input) {
  const schedule = buildSchedule(input.dtstart, input.rrule,
    input.tzid || null);
  return explainCandidate(schedule, input.candidate);
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { expandPlayground, whyPlayground, PlaygroundError };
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
  ];
  const TRACE_PAGE = 80;
  let lastTrace = [];
  let traceFilter = "all";
  let traceExpanded = false;

  function field(id) {
    return document.getElementById(id).value.trim();
  }
  function currentInput() {
    return { dtstart: field("dtstart"), tzid: field("tzid") || null,
      rrule: field("rrule"), limit: 60 };
  }
  function showError(box, err) {
    box.textContent = "Rejected: " + err.message;
    box.hidden = false;
  }

  function run() {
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
    document.getElementById("summary").textContent =
      data.occurrences.length + " occurrence" +
      (data.occurrences.length === 1 ? "" : "s") +
      (input.tzid ? " in " + input.tzid : " floating local time") +
      ". End: " + endText + "." +
      (data.traceTruncated ? " Trace is capped at 500 candidates." : "");
    document.getElementById("occ-empty").hidden =
      data.occurrences.length > 0;
    data.occurrences.forEach((occurrence, index) => {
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
      why.textContent = entry.detail;
      row.append(candidate, verdict, reason, why);
      body.appendChild(row);
    }
  }
  function askWhy() {
    const answer = document.getElementById("why-answer");
    try {
      const input = currentInput();
      input.candidate = field("candidate");
      const data = whyPlayground(input);
      const mark = data.status === "accepted" ? "Kept" : "Dropped";
      answer.textContent = mark + ": " +
        data.candidate.replace("T", " ") + " [" + data.reason + "] " +
        data.detail;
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
      run();
      askWhy();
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
  run();
  askWhy();
}
