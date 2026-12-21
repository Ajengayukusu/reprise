"""Strict parsers for RRULE text, date-time values, and iCalendar events.

The grammar is the subset declared in the README. Anything outside it is
rejected with a named error: never silently ignored, never guessed. That is
the Precision contract of this project.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import LimitError, ParseError, RepriseError, UnsupportedError
from .model import WEEKDAYS, ByDay, Rule, Schedule

MAX_RULE_CHARS = 10_000
MAX_ICS_CHARS = 200_000
MAX_INTERVAL = 100_000
MAX_COUNT = 1_000_000
MAX_LIST_VALUES = 366

SUPPORTED_FREQS = ("YEARLY", "MONTHLY", "WEEKLY", "DAILY",
                   "HOURLY", "MINUTELY", "SECONDLY")
SUBDAILY_FREQS = ("HOURLY", "MINUTELY", "SECONDLY")
KNOWN_PARTS = {
    "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYMONTH", "BYWEEKNO",
    "BYYEARDAY", "BYEASTER",
    "BYMONTHDAY", "BYDAY", "BYSETPOS", "BYHOUR", "BYMINUTE", "BYSECOND",
    "WKST",
}

_ICAL_DATE = re.compile(r"^([0-9]{4})([0-9]{2})([0-9]{2})$")
_ICAL_DATETIME = re.compile(r"^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})(Z)?$")
_ISO_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_ISO_DATETIME = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?"
    r"(Z|[+-][0-9]{2}:?[0-9]{2})?$"
)
_BYDAY_TOKEN = re.compile(r"^([+-]?[0-9]{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")


def parse_rrule(text: str) -> Rule:
    """Parse one RRULE value, for example FREQ=MONTHLY;BYDAY=-1FR;COUNT=6."""
    if not isinstance(text, str):
        raise ParseError("RRULE must be text", part="RRULE")
    if len(text) > MAX_RULE_CHARS:
        raise LimitError(
            f"RRULE is {len(text)} characters, limit is {MAX_RULE_CHARS}",
            part="RRULE",
        )
    cleaned = text.strip()
    if cleaned.upper().startswith("RRULE:"):
        cleaned = cleaned[len("RRULE:"):]
    if not cleaned:
        raise ParseError("RRULE is empty", part="RRULE")

    raw: dict[str, str] = {}
    for chunk in cleaned.split(";"):
        chunk = chunk.strip()
        if not chunk:
            raise ParseError("empty rule part between semicolons", part="RRULE")
        if "=" not in chunk:
            raise ParseError(f"rule part {chunk!r} has no '='", part="RRULE")
        name, _, value = chunk.partition("=")
        name = name.strip().upper()
        value = value.strip()
        if not name or not value:
            raise ParseError(f"rule part {chunk!r} is incomplete", part="RRULE")
        if name in raw:
            raise ParseError(f"duplicate rule part {name}", part=name)
        if name not in KNOWN_PARTS:
            raise ParseError(f"unknown rule part {name}", part=name)
        raw[name] = value

    if "FREQ" not in raw:
        raise ParseError("FREQ is required", part="FREQ")
    freq = raw["FREQ"].upper()
    if freq not in SUPPORTED_FREQS:
        raise ParseError(
            f"FREQ must be one of {', '.join(SUPPORTED_FREQS)}", part="FREQ"
        )

    if "COUNT" in raw and "UNTIL" in raw:
        raise ParseError(
            "COUNT and UNTIL must not both appear (RFC 5545 section 3.3.10)",
            part="COUNT",
        )

    interval = _positive_int(raw.get("INTERVAL"), "INTERVAL", MAX_INTERVAL, 1)
    count = None
    if "COUNT" in raw:
        if not re.fullmatch(r"[0-9]+", raw["COUNT"]):
            raise ParseError("COUNT must be a whole number", part="COUNT")
        if len(raw["COUNT"]) > 10:
            raise LimitError(f"COUNT exceeds the limit {MAX_COUNT}",
                             part="COUNT")
        count = int(raw["COUNT"])
        if count < 1:
            raise ParseError(
                "COUNT must be at least 1 (RFC 5545 section 3.3.10)",
                part="COUNT")
        if count > MAX_COUNT:
            raise LimitError(f"COUNT={count} exceeds the limit {MAX_COUNT}",
                             part="COUNT")
    until = _parse_until(raw["UNTIL"]) if "UNTIL" in raw else None

    byday = _parse_byday(raw["BYDAY"]) if "BYDAY" in raw else ()
    if freq not in ("MONTHLY", "YEARLY") \
            and any(item.ordinal for item in byday):
        raise UnsupportedError(
            "ordinal BYDAY such as 2TU needs FREQ=MONTHLY or FREQ=YEARLY",
            part="BYDAY",
        )
    if "BYYEARDAY" in raw and freq in ("DAILY", "WEEKLY", "MONTHLY"):
        raise ParseError(
            f"BYYEARDAY must not be used with FREQ={freq} "
            "(RFC 5545 section 3.3.10)",
            part="BYYEARDAY",
        )
    if "BYMONTHDAY" in raw and freq == "WEEKLY":
        raise ParseError(
            "BYMONTHDAY must not be used with FREQ=WEEKLY "
            "(RFC 5545 section 3.3.10 table marks it not applicable)",
            part="BYMONTHDAY",
        )
    if "BYWEEKNO" in raw and freq != "YEARLY":
        raise ParseError(
            f"BYWEEKNO must not be used with FREQ={freq}, only YEARLY "
            "(RFC 5545 section 3.3.10)",
            part="BYWEEKNO",
        )
    if "BYWEEKNO" in raw and any(item.ordinal for item in byday):
        raise ParseError(
            "ordinal BYDAY such as 2TU must not be used with BYWEEKNO "
            "(RFC 5545 section 3.3.10)",
            part="BYDAY",
        )
    if "BYEASTER" in raw and freq != "YEARLY":
        raise ParseError(
            f"BYEASTER must not be used with FREQ={freq}, only YEARLY; "
            "BYEASTER is a declared extension, not part of RFC 5545",
            part="BYEASTER",
        )

    if "BYSETPOS" in raw and not any(
        name in raw for name in
        ("BYMONTH", "BYWEEKNO", "BYYEARDAY", "BYEASTER",
         "BYMONTHDAY", "BYDAY", "BYHOUR",
         "BYMINUTE", "BYSECOND")
    ):
        raise ParseError(
            "BYSETPOS must be used with another BYxxx part "
            "(RFC 5545 section 3.3.10)", part="BYSETPOS")
    wkst = 0
    if "WKST" in raw:
        token = raw["WKST"].upper()
        if token not in WEEKDAYS:
            raise ParseError("WKST must be a weekday such as MO", part="WKST")
        wkst = WEEKDAYS.index(token)

    return Rule(
        freq=freq,
        interval=interval,
        count=count,
        until=until,
        bymonth=_int_list(raw.get("BYMONTH"), "BYMONTH", 1, 12),
        byweekno=_int_list(raw.get("BYWEEKNO"), "BYWEEKNO", -53, 53,
                           skip_zero=True),
        byyearday=_int_list(raw.get("BYYEARDAY"), "BYYEARDAY", -366, 366,
                            skip_zero=True),
        byeaster=_int_list(raw.get("BYEASTER"), "BYEASTER", -366, 366),
        bymonthday=_int_list(raw.get("BYMONTHDAY"), "BYMONTHDAY", -31, 31, skip_zero=True),
        byday=byday,
        bysetpos=_int_list(raw.get("BYSETPOS"), "BYSETPOS", -366, 366, skip_zero=True),
        byhour=_int_list(raw.get("BYHOUR"), "BYHOUR", 0, 23),
        byminute=_int_list(raw.get("BYMINUTE"), "BYMINUTE", 0, 59),
        bysecond=_int_list(raw.get("BYSECOND"), "BYSECOND", 0, 59),
        wkst=wkst,
    )


def _positive_int(value, part, maximum, default):
    if value is None:
        return default
    if not re.fullmatch(r"\+?[0-9]+", value):
        raise ParseError(f"{part} must be a positive whole number", part=part)
    if len(value.lstrip("+")) > 10:
        raise LimitError(f"{part} exceeds the limit {maximum}", part=part)
    number = int(value)
    if number < 1:
        raise ParseError(f"{part} must be at least 1", part=part)
    if number > maximum:
        raise LimitError(f"{part}={number} exceeds the limit {maximum}", part=part)
    return number


def _int_list(value, part, low, high, skip_zero=False):
    if value is None:
        return ()
    tokens = [token.strip() for token in value.split(",")]
    if len(tokens) > MAX_LIST_VALUES:
        raise LimitError(
            f"{part} has {len(tokens)} values, limit is {MAX_LIST_VALUES}",
            part=part,
        )
    numbers = []
    for token in tokens:
        if not re.fullmatch(r"[+-]?[0-9]+", token):
            raise ParseError(f"{part} value {token!r} is not a whole number", part=part)
        if len(token.lstrip("+-")) > 10:
            raise ParseError(
                f"{part} value is outside {low} to {high}", part=part)
        number = int(token)
        if skip_zero and number == 0:
            raise ParseError(f"{part} value 0 is not allowed", part=part)
        if not low <= number <= high:
            raise ParseError(
                f"{part} value {number} is outside {low} to {high}", part=part
            )
        numbers.append(number)
    return tuple(sorted(set(numbers)))


def _parse_byday(value: str) -> tuple[ByDay, ...]:
    tokens = [token.strip().upper() for token in value.split(",")]
    if len(tokens) > MAX_LIST_VALUES:
        raise LimitError("BYDAY has too many values", part="BYDAY")
    items = []
    for token in tokens:
        match = _BYDAY_TOKEN.fullmatch(token)
        if not match:
            raise ParseError(
                f"BYDAY value {token!r} must look like FR, 2TU, or -1FR",
                part="BYDAY",
            )
        ordinal = int(match.group(1)) if match.group(1) else None
        if ordinal is not None and not -53 <= ordinal <= 53 or ordinal == 0:
            raise ParseError(
                f"BYDAY ordinal in {token!r} must be -53 to -1 or 1 to 53",
                part="BYDAY",
            )
        items.append(ByDay(weekday=WEEKDAYS.index(match.group(2)), ordinal=ordinal))
    return tuple(dict.fromkeys(items))


def _parse_until(value: str) -> date | datetime:
    parsed = parse_datetime_value(value, part="UNTIL")
    return parsed


def parse_datetime_value(value: str, part: str = "DTSTART"):
    """Parse an iCalendar or ISO date or date-time. Returns date or datetime.

    Accepted: 20261219, 20261219T090000, 20261219T090000Z, 2026-12-19,
    2026-12-19T09:00, 2026-12-19T09:00:00+07:00. Ambiguous slash dates are
    rejected rather than guessed.
    """
    if not isinstance(value, str):
        raise ParseError("value must be text", part=part)
    text = value.strip()
    if not text:
        raise ParseError("value is empty", part=part)
    if "/" in text:
        raise ParseError(
            "slash dates are ambiguous, use YYYY-MM-DD or YYYYMMDD", part=part
        )
    match = _ICAL_DATE.fullmatch(text) or _ISO_DATE.fullmatch(text)
    if match:
        return _make_date(match.groups(), part)
    match = _ICAL_DATETIME.fullmatch(text)
    if match:
        year, month, day, hour, minute, second, zulu = match.groups()
        moment = _make_datetime(
            (year, month, day, hour, minute, second), part
        )
        return moment.replace(tzinfo=timezone.utc) if zulu else moment
    match = _ISO_DATETIME.fullmatch(text)
    if match:
        year, month, day, hour, minute, second, offset = match.groups()
        moment = _make_datetime(
            (year, month, day, hour, minute, second or "00"), part
        )
        if offset:
            if offset == "Z":
                return moment.replace(tzinfo=timezone.utc)
            sign = 1 if offset[0] == "+" else -1
            digits = offset[1:].replace(":", "")
            hours, minutes = int(digits[:2]), int(digits[2:])
            if minutes > 59 or hours > 14 or (hours == 14 and minutes) or (sign < 0 and hours > 12):
                raise ParseError(f"UTC offset {offset} is not real", part=part)
            from datetime import timedelta, timezone as tz

            zone = tz(sign * timedelta(hours=hours, minutes=minutes))
            return moment.replace(tzinfo=zone)
        return moment
    raise ParseError(
        "expected YYYYMMDD, YYYYMMDDTHHMMSS, YYYY-MM-DD, or "
        "YYYY-MM-DDTHH:MM:SS with optional Z or offset",
        part=part,
    )


def _make_date(groups, part) -> date:
    try:
        return date(int(groups[0]), int(groups[1]), int(groups[2]))
    except ValueError as exc:
        raise ParseError(f"impossible date: {exc}", part=part) from exc


def _make_datetime(groups, part) -> datetime:
    values = [int(item) for item in groups]
    if values[3] > 23 or values[4] > 59 or values[5] > 59:
        raise ParseError(
            "time must be 00:00:00 to 23:59:59, leap seconds are not supported",
            part=part,
        )
    try:
        return datetime(*values)
    except ValueError as exc:
        raise ParseError(f"impossible date-time: {exc}", part=part) from exc


def validate_zone(tzid: str) -> ZoneInfo:
    try:
        return ZoneInfo(tzid)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ParseError(
            f"unknown time zone {tzid!r}, use an IANA name such as "
            "America/New_York",
            part="TZID",
        ) from exc


def build_schedule(
    dtstart_text: str,
    rrule_text: str,
    tzid: str | None = None,
    exdate_texts=(),
    rdate_texts=(),
) -> Schedule:
    """Assemble and cross-validate a schedule from text inputs."""
    rule = parse_rrule(rrule_text)
    start_value = parse_datetime_value(dtstart_text, part="DTSTART")
    is_date = isinstance(start_value, date) and not isinstance(
        start_value, datetime
    )
    if is_date:
        if rule.freq in SUBDAILY_FREQS:
            raise UnsupportedError(
                f"FREQ={rule.freq} needs a DATE-TIME DTSTART",
                part="DTSTART",
            )
        if tzid:
            raise ParseError("TZID cannot apply to a DATE value", part="TZID")
        if rule.byhour or rule.byminute or rule.bysecond:
            raise UnsupportedError(
                "BYHOUR, BYMINUTE, and BYSECOND need a DATE-TIME DTSTART",
                part="DTSTART",
            )
        dtstart = datetime(start_value.year, start_value.month, start_value.day)
    else:
        dtstart = start_value
        if tzid and dtstart.tzinfo is not None:
            raise ParseError(
                "DTSTART cannot carry both TZID and a UTC offset", part="TZID"
            )
    if tzid:
        validate_zone(tzid)
    _validate_until(rule, dtstart, is_date, tzid)
    if dtstart.tzinfo is not None:
        # An offset DTSTART is an instant. The recurrence is generated in
        # UTC, so normalise the wall clock to UTC instead of relabelling
        # the local wall time as UTC, which would shift every instance.
        dtstart = dtstart.astimezone(timezone.utc)
    aware_start = tzid is not None or dtstart.tzinfo is not None
    exdates = tuple(
        _coerce_moment(item, "EXDATE", is_date, tzid, aware_start)
        for item in exdate_texts
    )
    rdates = tuple(
        _coerce_moment(item, "RDATE", is_date, tzid, aware_start)
        for item in rdate_texts
    )
    return Schedule(
        dtstart=dtstart,
        rule=rule,
        tzid=tzid,
        is_date=is_date,
        exdates=exdates,
        rdates=rdates,
    )


def _validate_until(rule: Rule, dtstart: datetime, is_date: bool, tzid) -> None:
    until = rule.until
    if until is None:
        return
    if is_date:
        if isinstance(until, datetime):
            raise ParseError(
                "UNTIL must be a DATE when DTSTART is a DATE", part="UNTIL"
            )
        return
    if not isinstance(until, datetime):
        raise ParseError(
            "UNTIL must be a DATE-TIME when DTSTART is a DATE-TIME",
            part="UNTIL",
        )
    if until.tzinfo is not None and until.utcoffset() != timezone.utc.utcoffset(None):
        raise ParseError(
            "UNTIL with an offset must be UTC, ending in Z", part="UNTIL")
    aware_start = tzid is not None or dtstart.tzinfo is not None
    if aware_start and until.tzinfo is None:
        raise ParseError(
            "UNTIL must be in UTC (ending in Z) when DTSTART has a time zone",
            part="UNTIL",
        )
    if not aware_start and until.tzinfo is not None:
        raise ParseError(
            "UNTIL must be floating local time when DTSTART is floating",
            part="UNTIL",
        )



def _coerce_moment(item, part: str, is_date: bool, tzid,
                   aware_start: bool = False) -> datetime:
    """One EXDATE or RDATE value, optionally carrying its own TZID.

    Items are plain text, or a (text, tzid) pair from an iCalendar line
    such as EXDATE;TZID=America/New_York:... The TZID is honoured: the
    value becomes the instant it names, never the schedule wall time.
    """
    text, own_tzid = item if isinstance(item, tuple) else (item, None)
    value = parse_datetime_value(text, part=part)
    if is_date:
        if own_tzid:
            raise ParseError(
                f"{part} cannot carry TZID with a DATE DTSTART", part=part)
        if isinstance(value, datetime):
            raise ParseError(f"{part} must be a DATE to match DTSTART", part=part)
        return datetime(value.year, value.month, value.day)
    if not isinstance(value, datetime):
        raise ParseError(f"{part} must be a DATE-TIME to match DTSTART", part=part)
    if own_tzid:
        if not aware_start:
            raise ParseError(
                f"{part} carries TZID but DTSTART is floating, the types "
                "must match", part=part)
        if value.tzinfo is not None:
            raise ParseError(
                f"{part} cannot carry both TZID and a UTC offset", part=part)
        zone = validate_zone(own_tzid)
        # Explicit local time: fold=0 reads a gap time with the offset
        # from before the gap and an ambiguous time as its first
        # occurrence, the same policy the engine states in the README.
        return value.replace(tzinfo=zone, fold=0)
    if value.tzinfo is not None and not aware_start:
        raise ParseError(
            f"{part} is in UTC but DTSTART is floating, the types must "
            "match", part=part)
    if value.tzinfo is None and aware_start and not tzid:
        raise ParseError(
            f"{part} is floating but DTSTART is in UTC, the types must "
            "match", part=part)
    # An aware EXDATE or RDATE in UTC is valid next to a TZID start and
    # matches by instant in the engine. A floating value next to a TZID
    # start is read as wall time in the schedule zone.
    return value


def parse_ics(text: str) -> Schedule:
    """Parse exactly one VEVENT. Multi-event files go through
    parse_ics_events, which expands each event under its own name;
    this entry point refuses them by name rather than silently
    picking one."""
    events = parse_ics_events(text)
    if len(events) > 1:
        raise UnsupportedError(
            f"found {len(events)} VEVENTs; expand them one by one "
            "with parse_ics_events, or run the expand command, "
            "which prints each event under its SUMMARY name",
            part="ICS",
        )
    return events[0][1]


MAX_ICS_EVENTS = 50


def parse_ics_events(text: str) -> list:
    """Parse every VEVENT, returning (summary, schedule) pairs.

    Each event carries DTSTART, one RRULE, and EXDATE or RDATE
    lines, and is validated on its own: one bad event rejects the
    file with that event named, never merged or dropped quietly.
    SUMMARY names the event (None when absent). Anything that would
    change a recurrence set but is outside the declared subset (a
    second RRULE in one event, a cancelled event, RECURRENCE-ID, an
    unknown parameter on a recurrence property) is rejected by
    name. At most MAX_ICS_EVENTS events, a stated bound.
    """
    if not isinstance(text, str) or not text.strip():
        raise ParseError("iCalendar input is empty", part="ICS")
    if len(text) > MAX_ICS_CHARS:
        raise LimitError(
            f"iCalendar input is {len(text)} characters, limit is "
            f"{MAX_ICS_CHARS}",
            part="ICS",
        )
    lines = _unfold(text.lstrip("\ufeff"))
    events = []
    current = None
    nested = 0  # sub-components such as VALARM inside the VEVENT
    vtimezone = 0  # depth inside a VTIMEZONE block, skipped whole
    for line in lines:
        upper = line.upper()
        if vtimezone:
            # VTIMEZONE blocks are not read (zone names come from
            # the IANA database), but a real Google or Outlook file
            # carries one, with nested STANDARD and DAYLIGHT
            # sub-components. Skip the whole block, never reject
            # its inner lines as stray calendar structure.
            if upper.startswith("BEGIN:"):
                vtimezone += 1
            elif upper.startswith("END:"):
                vtimezone -= 1
            continue
        if upper == "BEGIN:VTIMEZONE" and current is None:
            vtimezone = 1
        elif upper == "BEGIN:VEVENT":
            if current is not None:
                raise ParseError("nested VEVENT is not valid", part="ICS")
            current = []
        elif upper == "END:VEVENT":
            if current is None or nested:
                raise ParseError("END:VEVENT without BEGIN:VEVENT", part="ICS")
            events.append(current)
            current = None
        elif current is not None and upper.startswith("BEGIN:"):
            nested += 1
        elif current is not None and upper.startswith("END:"):
            if not nested:
                raise ParseError(
                    f"{upper} closes nothing inside the VEVENT", part="ICS")
            nested -= 1
        elif current is not None:
            if not nested:
                current.append(line)
        else:
            _check_outside_event(line)
    if vtimezone:
        raise ParseError(
            "VTIMEZONE is not closed with END:VTIMEZONE", part="ICS")
    if current is not None:
        raise ParseError("VEVENT is not closed with END:VEVENT", part="ICS")
    if not events:
        raise ParseError("no VEVENT found", part="ICS")
    if len(events) > MAX_ICS_EVENTS:
        raise LimitError(
            f"found {len(events)} VEVENTs, limit is {MAX_ICS_EVENTS}",
            part="ICS",
        )
    parsed = []
    for index, event_lines in enumerate(events, start=1):
        try:
            parsed.append(_parse_one_event(event_lines))
        except RepriseError as exc:
            if len(events) > 1:
                raise type(exc)(
                    f"event {index} of {len(events)}: {exc}",
                    part=exc.part) from exc
            raise
    return parsed


def _parse_one_event(event_lines) -> tuple:
    dtstart = None
    summary = None
    tzid = None
    rrule = None
    exdates: list = []
    rdates: list = []
    for line in event_lines:
        name, params, value = _split_property(line)
        if name == "DTSTART":
            if dtstart is not None:
                raise ParseError("duplicate DTSTART", part="DTSTART")
            _check_params(params, ("TZID", "VALUE"), "DTSTART")
            dtstart = value
            tzid = params.get("TZID")
            _check_value_param(params, value, "DTSTART")
        elif name == "RRULE":
            if rrule is not None:
                raise UnsupportedError(
                    "multiple RRULE lines are outside the declared subset",
                    part="RRULE",
                )
            _check_params(params, (), "RRULE")
            rrule = value
        elif name in ("EXDATE", "RDATE"):
            _check_params(params, ("TZID", "VALUE"), name)
            _check_value_param(params, value, name)
            items = [item.strip() for item in value.split(",")]
            if not value or any(not item for item in items):
                raise ParseError(
                    f"{name} has an empty value in its list", part=name)
            target = exdates if name == "EXDATE" else rdates
            target.extend((item, params.get("TZID")) for item in items)
        elif name == "SUMMARY":
            summary = value.strip() or summary
        elif name == "STATUS" and value.upper() == "CANCELLED":
            raise UnsupportedError(
                "this VEVENT is STATUS:CANCELLED, a cancelled event has "
                "no occurrences to expand", part="STATUS")
        elif name == "EXRULE":
            raise UnsupportedError(
                "EXRULE is outside the declared subset", part="EXRULE")
        elif name == "RECURRENCE-ID":
            raise UnsupportedError(
                "RECURRENCE-ID overrides are outside the declared subset",
                part="RECURRENCE-ID")
        # SUMMARY, UID, DTSTAMP and friends do not change the recurrence set.
    if dtstart is None:
        raise ParseError("VEVENT has no DTSTART", part="DTSTART")
    if rrule is None:
        raise ParseError("VEVENT has no RRULE", part="RRULE")
    return summary, build_schedule(dtstart, rrule, tzid=tzid,
                                   exdate_texts=exdates,
                                   rdate_texts=rdates)


_CALENDAR_PROPS = {"VERSION", "PRODID", "CALSCALE", "METHOD", "X-WR-CALNAME",
                   "X-WR-TIMEZONE"}


def _check_outside_event(line: str) -> None:
    """Lines outside the VEVENT must be calendar structure, not garbage."""
    upper = line.upper()
    if upper in ("BEGIN:VCALENDAR", "END:VCALENDAR"):
        return
    if upper.startswith(("BEGIN:", "END:")):
        return  # VTIMEZONE and friends: read by name, not needed here
    name = line.partition(":")[0].partition(";")[0].strip().upper()
    if ":" in line and (name in _CALENDAR_PROPS or name.startswith("X-")):
        return
    raise ParseError(
        f"line outside the VEVENT is not calendar structure: {line!r}",
        part="ICS")


def _check_params(params: dict, allowed, part: str) -> None:
    for key in params:
        if key not in allowed:
            raise UnsupportedError(
                f"parameter {key} on {part} is outside the declared subset",
                part=part)


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw.strip())
    return lines


def _split_property(line: str):
    if ":" not in line:
        raise ParseError(f"property line {line!r} has no ':'", part="ICS")
    head, _, value = line.partition(":")
    pieces = head.split(";")
    name = pieces[0].strip().upper()
    params = {}
    for piece in pieces[1:]:
        if "=" not in piece:
            raise ParseError(f"parameter {piece!r} has no '='", part=name)
        key, _, param_value = piece.partition("=")
        key = key.strip().upper()
        if key in params:
            raise ParseError(f"duplicate parameter {key}", part=name)
        params[key] = param_value.strip().strip('"')
    return name, params, value.strip()


def _check_value_param(params: dict, value: str, part: str) -> None:
    declared = params.get("VALUE", "").upper()
    if declared and declared not in ("DATE", "DATE-TIME"):
        raise UnsupportedError(
            f"VALUE={declared} is outside the declared subset", part=part
        )
    if declared == "DATE" and "T" in value:
        raise ParseError(f"{part} declares VALUE=DATE but carries a time", part=part)
    if declared == "DATE-TIME" and "T" not in value:
        raise ParseError(
            f"{part} declares VALUE=DATE-TIME but carries only a date", part=part
        )
