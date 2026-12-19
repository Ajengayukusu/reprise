"""Data model for schedules, occurrences, and the explanation trace."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


@dataclass(frozen=True)
class ByDay:
    """One BYDAY entry. ordinal is None for a plain weekday such as FR."""

    weekday: int  # Monday is 0, matching datetime.weekday()
    ordinal: int | None = None

    def __str__(self) -> str:
        head = "" if self.ordinal is None else str(self.ordinal)
        return head + WEEKDAYS[self.weekday]


@dataclass(frozen=True)
class Rule:
    """A parsed RRULE restricted to the subset declared in the README."""

    freq: str
    interval: int = 1
    count: int | None = None
    until: date | datetime | None = None
    bymonth: tuple[int, ...] = ()
    byweekno: tuple[int, ...] = ()
    byyearday: tuple[int, ...] = ()
    byeaster: tuple[int, ...] = ()
    bymonthday: tuple[int, ...] = ()
    byday: tuple[ByDay, ...] = ()
    bysetpos: tuple[int, ...] = ()
    byhour: tuple[int, ...] = ()
    byminute: tuple[int, ...] = ()
    bysecond: tuple[int, ...] = ()
    wkst: int = 0

    def describe(self) -> str:
        """Render back to canonical RRULE text, for round-trip checks."""
        parts = [f"FREQ={self.freq}"]
        if self.interval != 1:
            parts.append(f"INTERVAL={self.interval}")
        if self.count is not None:
            parts.append(f"COUNT={self.count}")
        if self.until is not None:
            parts.append("UNTIL=" + _format_until(self.until))
        if self.bymonth:
            parts.append("BYMONTH=" + ",".join(map(str, self.bymonth)))
        if self.byweekno:
            parts.append("BYWEEKNO=" + ",".join(map(str, self.byweekno)))
        if self.byyearday:
            parts.append("BYYEARDAY=" + ",".join(map(str, self.byyearday)))
        if self.byeaster:
            parts.append("BYEASTER=" + ",".join(map(str, self.byeaster)))
        if self.bymonthday:
            parts.append("BYMONTHDAY=" + ",".join(map(str, self.bymonthday)))
        if self.byday:
            parts.append("BYDAY=" + ",".join(str(item) for item in self.byday))
        if self.bysetpos:
            parts.append("BYSETPOS=" + ",".join(map(str, self.bysetpos)))
        if self.byhour:
            parts.append("BYHOUR=" + ",".join(map(str, self.byhour)))
        if self.byminute:
            parts.append("BYMINUTE=" + ",".join(map(str, self.byminute)))
        if self.bysecond:
            parts.append("BYSECOND=" + ",".join(map(str, self.bysecond)))
        if self.wkst != 0:
            parts.append("WKST=" + WEEKDAYS[self.wkst])
        return ";".join(parts)


def _format_until(value: date | datetime) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            # An aware UNTIL is spelled in UTC. Converting first is
            # what keeps the instant: relabelling a +07:00 wall time
            # with Z would move the end of the series by seven hours.
            from datetime import timezone

            return value.astimezone(timezone.utc).strftime(
                "%Y%m%dT%H%M%SZ")
        return value.strftime("%Y%m%dT%H%M%S")
    return value.strftime("%Y%m%d")


@dataclass(frozen=True)
class Schedule:
    """DTSTART plus one RRULE plus EXDATE and RDATE values.

    dtstart is stored as a naive wall-clock datetime. When tzid is set the
    wall clock is read in that zone; when dtstart carries tzinfo it is a UTC
    instant; otherwise it is floating local time. Keeping the wall clock is
    what makes a weekly 09:00 stay 09:00 across a daylight saving change.
    """

    dtstart: datetime
    rule: Rule
    tzid: str | None = None
    is_date: bool = False
    exdates: tuple[datetime, ...] = ()
    rdates: tuple[datetime, ...] = ()

    @property
    def is_aware(self) -> bool:
        return self.tzid is not None or self.dtstart.tzinfo is not None


@dataclass(frozen=True)
class Occurrence:
    start: datetime
    source: str  # DTSTART, RRULE, RDATE, or DTSTART+RRULE
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "source": self.source,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class TraceEntry:
    """Why one candidate was accepted or rejected, in rule-part terms."""

    candidate: str
    status: str  # accepted or rejected
    reason: str  # stable machine-readable code, for example BYDAY
    detail: str
    explanation: str = ""  # the same verdict in plain human words

    def to_dict(self) -> dict:
        return {
            "candidate": self.candidate,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "explanation": self.explanation,
        }


@dataclass
class Expansion:
    occurrences: list[Occurrence] = field(default_factory=list)
    trace: list[TraceEntry] = field(default_factory=list)
    truncated: bool = False
    trace_truncated: bool = False
    generated: int = 0  # instances the rule produced before EXDATE removal
    # Why the walk stopped: count, until, limit, no_occurrence, or
    # window_end. Stated plainly so no surface has to guess whether
    # more occurrences exist.
    end_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "occurrences": [item.to_dict() for item in self.occurrences],
            "trace": [item.to_dict() for item in self.trace],
            "truncated": self.truncated,
            "trace_truncated": self.trace_truncated,
            "generated": self.generated,
            "end_reason": self.end_reason,
        }
