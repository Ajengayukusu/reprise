"""Deterministic iCalendar export of one schedule.

schedule_to_ics writes the schedule itself, one VEVENT carrying
DTSTART, RRULE, EXDATE, and RDATE, not the expanded occurrences.
The output is canonical: fixed property order, fixed UID and
DTSTAMP, CRLF line endings, and lines folded at 75 octets.
Exporting, reading the result back with parse_ics, and exporting
again therefore yields byte for byte the same text, and the
occurrences are preserved exactly as instants. The test battery
in tests/test_roundtrip.py proves both across every frequency,
the BY parts, time zones, and daylight saving edges.

Canonical choices, stated plainly:

- A zoned DTSTART keeps its TZID and wall clock, so a weekly 09:00
  stays 09:00 across daylight saving changes after the round trip.
- An EXDATE or RDATE in a zoned schedule is spelled in the
  schedule zone when that wall time names the exact instant the
  schedule holds. When it cannot, the second occurrence of a fall
  back overlap, it is spelled in UTC, the only spelling that
  keeps that instant. An explicit time inside a spring forward
  gap names no wall time at all, so it canonicalises to the real
  local time of the instant it was read as; the instant itself
  never moves.
- A floating schedule stays floating, a DATE schedule stays DATE.
- Microseconds cannot be spelled in the declared subset, so a
  schedule carrying them is rejected by name instead of being
  silently truncated.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .errors import UnsupportedError
from .model import Schedule

_STAMP = "%Y%m%dT%H%M%S"


def schedule_to_ics(schedule: Schedule) -> str:
    """Render one schedule as canonical iCalendar text."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Reprise//Schedule//EN",
        "BEGIN:VEVENT",
        "UID:reprise-schedule@reprise.local",
        # Fixed, not the export moment: the export is a pure function
        # of the schedule, so the same schedule always exports to the
        # same bytes.
        "DTSTAMP:19700101T000000Z",
        _dtstart_line(schedule),
        "RRULE:" + schedule.rule.describe(),
    ]
    for name, values in (("EXDATE", schedule.exdates),
                         ("RDATE", schedule.rdates)):
        lines.extend(_moment_lines(schedule, name, values))
    lines += ["SUMMARY:Reprise schedule", "END:VEVENT", "END:VCALENDAR"]
    folded = []
    for line in lines:
        folded.extend(_fold(line))
    return "\r\n".join(folded) + "\r\n"


def _check_seconds(moment: datetime, part: str) -> None:
    if moment.microsecond:
        raise UnsupportedError(
            "microseconds cannot be spelled in iCalendar DATE-TIME "
            "values in the declared subset, refusing to drop them",
            part=part,
        )


def _dtstart_line(schedule: Schedule) -> str:
    start = schedule.dtstart
    _check_seconds(start, "DTSTART")
    if schedule.is_date:
        return "DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d")
    if schedule.tzid:
        return (f"DTSTART;TZID={schedule.tzid}:"
                + start.replace(tzinfo=None).strftime(_STAMP))
    if start.tzinfo is not None:
        return "DTSTART:" + start.astimezone(timezone.utc).strftime(
            _STAMP) + "Z"
    return "DTSTART:" + start.strftime(_STAMP)


def _moment_lines(schedule: Schedule, name: str, values) -> list[str]:
    """One line per spelling, values grouped under their spelling."""
    groups: dict[str, list[str]] = {}
    for value in values:
        param, rendered = _moment_value(schedule, value, name)
        groups.setdefault(param, []).append(rendered)
    return [
        f"{name}{param}:" + ",".join(rendered)
        for param, rendered in groups.items()
    ]


def _moment_value(schedule: Schedule, value: datetime, part: str):
    """Return (parameter text, value text) for one EXDATE or RDATE."""
    _check_seconds(value, part)
    if schedule.is_date:
        return ";VALUE=DATE", value.strftime("%Y%m%d")
    if schedule.tzid:
        zone = ZoneInfo(schedule.tzid)
        if value.tzinfo is not None:
            instant = value.astimezone(timezone.utc)
        else:
            # A naive value next to a zoned DTSTART is wall time in
            # the schedule zone, read the way the engine reads it:
            # fold=0, so a gap time takes the offset from before
            # the gap and an ambiguous time is its first occurrence.
            instant = value.replace(tzinfo=zone, fold=0).astimezone(
                timezone.utc)
        wall = instant.astimezone(zone).replace(tzinfo=None)
        if wall.replace(tzinfo=zone, fold=0).astimezone(
                timezone.utc) == instant:
            return f";TZID={schedule.tzid}", wall.strftime(_STAMP)
        # The second occurrence of an overlap: no wall spelling in
        # this zone names it, UTC does.
        return "", instant.strftime(_STAMP) + "Z"
    if value.tzinfo is not None:
        if schedule.dtstart.tzinfo is None:
            raise UnsupportedError(
                f"{part} carries a time zone but DTSTART is floating, "
                "the types must match", part=part)
        return "", value.astimezone(timezone.utc).strftime(_STAMP) + "Z"
    return "", value.strftime(_STAMP)


def _fold(line: str) -> list[str]:
    """Fold at 75 octets per RFC 5545 section 3.1.

    Every line this module builds is ASCII (zone names, digits, and
    fixed words), so character count and octet count agree.
    """
    if len(line) <= 75:
        return [line]
    pieces = [line[:75]]
    rest = line[75:]
    while rest:
        pieces.append(" " + rest[:74])
        rest = rest[74:]
    return pieces
