"""Strict parsers for RRULE text, date-time values, and iCalendar events.

The grammar is the subset declared in the README. Anything outside it is
rejected with a named error: never silently ignored, never guessed. That is
the Precision contract of this project.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import LimitError, ParseError, UnsupportedError
from .model import WEEKDAYS, ByDay, Rule, Schedule

MAX_RULE_CHARS = 10_000
MAX_ICS_CHARS = 200_000
MAX_INTERVAL = 100_000
MAX_COUNT = 1_000_000
MAX_LIST_VALUES = 366

SUPPORTED_FREQS = ("YEARLY", "MONTHLY", "WEEKLY", "DAILY")
UNSUPPORTED_FREQS = ("HOURLY", "MINUTELY", "SECONDLY")
UNSUPPORTED_PARTS = ("BYWEEKNO", "BYYEARDAY", "BYEASTER")
KNOWN_PARTS = {
    "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYMONTH", "BYMONTHDAY", "BYDAY",
    "BYSETPOS", "BYHOUR", "BYMINUTE", "BYSECOND", "WKST",
}

_ICAL_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_ICAL_DATETIME = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z)?$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_DATETIME = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?"
    r"(Z|[+-]\d{2}:?\d{2})?$"
)
_BYDAY_TOKEN = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")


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
        if name in UNSUPPORTED_PARTS:
            raise UnsupportedError(
                f"{name} is outside the declared subset, see README",
                part=name,
            )
        if name not in KNOWN_PARTS:
            raise ParseError(f"unknown rule part {name}", part=name)
        raw[name] = value

    if "FREQ" not in raw:
        raise ParseError("FREQ is required", part="FREQ")
    freq = raw["FREQ"].upper()
    if freq in UNSUPPORTED_FREQS:
        raise UnsupportedError(
            f"FREQ={freq} is outside the declared subset, see README",
            part="FREQ",
        )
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
    count = (
        _positive_int(raw["COUNT"], "COUNT", MAX_COUNT, None)
        if "COUNT" in raw
        else None
    )
    until = _parse_until(raw["UNTIL"]) if "UNTIL" in raw else None

    byday = _parse_byday(raw["BYDAY"]) if "BYDAY" in raw else ()
    if freq in ("WEEKLY", "DAILY") and any(item.ordinal for item in byday):
        raise UnsupportedError(
            "ordinal BYDAY such as 2TU needs FREQ=MONTHLY or FREQ=YEARLY",
            part="BYDAY",
        )

    if "BYSETPOS" in raw and not any(
        name in raw for name in
        ("BYMONTH", "BYMONTHDAY", "BYDAY", "BYHOUR", "BYMINUTE", "BYSECOND")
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
    if not re.fullmatch(r"\+?\d+", value):
        raise ParseError(f"{part} must be a positive whole number", part=part)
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
        if not re.fullmatch(r"[+-]?\d+", token):
            raise ParseError(f"{part} value {token!r} is not a whole number", part=part)
        number = int(token)
        if skip_zero and number == 0:
            raise ParseError(f"{part} value 0 is not allowed", part=part)
        if not low <= number <= high:
            raise ParseError(
                f"{part} value {number} is outside {low} to {high}", part=part
            )
        numbers.append(number)
    if len(set(numbers)) != len(numbers):
        raise ParseError(f"{part} repeats a value", part=part)
    return tuple(sorted(numbers))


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
    if len(set(items)) != len(items):
        raise ParseError("BYDAY repeats a value", part="BYDAY")
    return tuple(items)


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
            if hours > 14 or minutes > 59:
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
    exdates = tuple(
        _coerce_moment(text, "EXDATE", is_date, tzid) for text in exdate_texts
    )
    rdates = tuple(
        _coerce_moment(text, "RDATE", is_date, tzid) for text in rdate_texts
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
        if until < dtstart.date():
            raise ParseError("UNTIL is before DTSTART", part="UNTIL")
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
    start_moment = dtstart
    if tzid:
        start_moment = dtstart.replace(tzinfo=validate_zone(tzid))
    if until < start_moment:
        raise ParseError("UNTIL is before DTSTART", part="UNTIL")


def _coerce_moment(text: str, part: str, is_date: bool, tzid) -> datetime:
    value = parse_datetime_value(text, part=part)
    if is_date:
        if isinstance(value, datetime):
            raise ParseError(f"{part} must be a DATE to match DTSTART", part=part)
        return datetime(value.year, value.month, value.day)
    if not isinstance(value, datetime):
        raise ParseError(f"{part} must be a DATE-TIME to match DTSTART", part=part)
    # An aware EXDATE or RDATE in UTC is valid next to a TZID start and
    # matches by instant in the engine. A floating value is read as wall
    # time in the schedule zone.
    return value


def parse_ics(text: str) -> Schedule:
    """Parse one VEVENT with DTSTART, one RRULE, and EXDATE or RDATE lines.

    Other properties such as SUMMARY are ignored. More than one VEVENT or
    more than one RRULE is rejected by name instead of being merged quietly.
    """
    if not isinstance(text, str) or not text.strip():
        raise ParseError("iCalendar input is empty", part="ICS")
    if len(text) > MAX_ICS_CHARS:
        raise LimitError(
            f"iCalendar input is {len(text)} characters, limit is "
            f"{MAX_ICS_CHARS}",
            part="ICS",
        )
    lines = _unfold(text)
    events = []
    current = None
    for line in lines:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            if current is not None:
                raise ParseError("nested VEVENT is not valid", part="ICS")
            current = []
        elif upper == "END:VEVENT":
            if current is None:
                raise ParseError("END:VEVENT without BEGIN:VEVENT", part="ICS")
            events.append(current)
            current = None
        elif current is not None:
            current.append(line)
    if current is not None:
        raise ParseError("VEVENT is not closed with END:VEVENT", part="ICS")
    if not events:
        raise ParseError("no VEVENT found", part="ICS")
    if len(events) > 1:
        raise UnsupportedError(
            f"found {len(events)} VEVENTs, Reprise expands one event at a time",
            part="ICS",
        )

    dtstart = None
    tzid = None
    rrule = None
    exdates: list[str] = []
    rdates: list[str] = []
    for line in events[0]:
        name, params, value = _split_property(line)
        if name == "DTSTART":
            if dtstart is not None:
                raise ParseError("duplicate DTSTART", part="DTSTART")
            dtstart = value
            tzid = params.get("TZID")
            _check_value_param(params, value, "DTSTART")
        elif name == "RRULE":
            if rrule is not None:
                raise UnsupportedError(
                    "multiple RRULE lines are outside the declared subset",
                    part="RRULE",
                )
            rrule = value
        elif name in ("EXDATE", "RDATE"):
            _check_value_param(params, value, name)
            target = exdates if name == "EXDATE" else rdates
            target.extend(item.strip() for item in value.split(",") if item.strip())
        # SUMMARY, UID, DTSTAMP and friends do not change the recurrence set.
    if dtstart is None:
        raise ParseError("VEVENT has no DTSTART", part="DTSTART")
    if rrule is None:
        raise ParseError("VEVENT has no RRULE", part="RRULE")
    return build_schedule(dtstart, rrule, tzid=tzid,
                          exdate_texts=exdates, rdate_texts=rdates)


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
        params[key.strip().upper()] = param_value.strip().strip('"')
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
