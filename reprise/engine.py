"""Recurrence expansion with a per-candidate explanation trace.

Algorithm: walk one period at a time (year, month, week, or day, stepped by
INTERVAL). Inside a period, every plausible date is tested against each
rule part in a fixed order, so a rejection can name the first part that
decided it. BYSETPOS then selects from the survivors of that period.

Daylight saving policy, stated in the README and tested:
- A generated local time that does not exist (spring forward gap) is
  ignored and does not count toward COUNT, RFC 5545 section 3.3.10.
- A generated local time that happens twice (fall back overlap) resolves
  to its first occurrence.
- An explicit DTSTART or RDATE inside a gap is read with the UTC offset
  from before the gap, RFC 5545 section 3.3.5.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .errors import LimitError, ParseError
from .model import WEEKDAYS, Expansion, Occurrence, Schedule, TraceEntry

MAX_LIMIT = 10_000
MAX_TRACE = 5_000
MAX_PERIODS = 250_000


def expand(
    schedule: Schedule,
    limit: int = 100,
    trace_limit: int = 500,
    after: datetime | None = None,
) -> Expansion:
    """Expand a schedule, returning occurrences plus the decision trace.

    With after set, only occurrences strictly after that moment are
    returned, while COUNT still counts from DTSTART. That keeps
    next_after honest for a moment decades into an open ended series.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ParseError("limit must be a positive whole number", part="limit")
    if limit > MAX_LIMIT:
        raise LimitError(f"limit {limit} exceeds the maximum {MAX_LIMIT}",
                         part="limit")
    if trace_limit < 0 or trace_limit > MAX_TRACE:
        raise LimitError(f"trace limit must be 0 to {MAX_TRACE}", part="trace")

    result = Expansion()
    zone = ZoneInfo(schedule.tzid) if schedule.tzid else None
    rule = schedule.rule
    start_wall = schedule.dtstart.replace(tzinfo=None)
    until_moment = _until_moment(schedule, zone)

    def trace(candidate: datetime, status: str, reason: str, detail: str):
        if len(result.trace) < trace_limit:
            result.trace.append(
                TraceEntry(candidate.isoformat(), status, reason, detail)
            )
        else:
            result.trace_truncated = True

    times = _times(schedule)
    no_progress_limit = {"YEARLY": 402, "MONTHLY": 1200,
                         "WEEKLY": 5200, "DAILY": 36525}[rule.freq]
    periods_without_progress = 0
    generated: list[Occurrence] = []
    generated_keys: set = set()
    # Overfetch by the number of exclusions so EXDATE cannot starve the
    # caller of the limit they asked for.
    effective_limit = limit + len(schedule.exdates)
    count_target = rule.count
    periods = 0
    stop = False

    for period_dates in _periods(schedule):
        if stop:
            break
        periods += 1
        if periods > MAX_PERIODS:
            result.truncated = True
            break
        before_period = result.generated
        survivors: list[datetime] = []
        for day in period_dates:
            reason = _date_rejection(schedule, day)
            if reason is not None:
                code, detail = reason
                for hour, minute, second in times:
                    trace(datetime.combine(day, time(hour, minute, second)),
                          "rejected", code, detail)
                continue
            for hour, minute, second in times:
                survivors.append(
                    datetime.combine(day, time(hour, minute, second))
                )
        survivors.sort()
        selected, unselected = _apply_bysetpos(survivors, rule.bysetpos)
        for candidate in unselected:
            trace(candidate, "rejected", "BYSETPOS",
                  "not at a BYSETPOS position in its period")

        for candidate in selected:
            if candidate < start_wall:
                trace(candidate, "rejected", "BEFORE_DTSTART",
                      "earlier than DTSTART, the recurrence set starts there")
                continue
            moment, notes, gap = _localize(candidate, schedule, zone,
                                         explicit=False)
            if gap:
                trace(candidate, "rejected", "DST_GAP",
                      "this local time does not exist in "
                      f"{schedule.tzid} (clocks jump forward), ignored and "
                      "not counted per RFC 5545 section 3.3.10")
                continue
            if until_moment is not None and _comparable(moment) > until_moment:
                trace(candidate, "rejected", "UNTIL",
                      "later than UNTIL, which is inclusive")
                stop = True
                continue
            if count_target is not None and result.generated >= count_target:
                trace(candidate, "rejected", "COUNT",
                      f"COUNT={count_target} instances already generated")
                stop = True
                break
            key = _key(moment)
            if key in generated_keys:
                trace(candidate, "rejected", "DUPLICATE",
                      "same instant already generated, kept once")
                continue
            generated_keys.add(key)
            source = "DTSTART+RRULE" if candidate == start_wall else "RRULE"
            if after is None or _comparable(moment) > _comparable(after):
                generated.append(Occurrence(moment, source, notes))
            result.generated += 1
            trace(candidate, "accepted", "RRULE",
                  "matches every rule part" +
                  (f"; {'; '.join(notes)}" if notes else ""))
            if count_target is not None and result.generated >= count_target:
                stop = True
                break
            if len(generated) >= effective_limit:
                # The caller asked for this many returned occurrences.
                # More may exist unless COUNT or UNTIL already ended it,
                # which the branches above and the period check settle.
                if count_target is None or result.generated < count_target:
                    result.truncated = True
                stop = True
                break
        # A period entirely past UNTIL ends the walk even if every date in
        # it was filtered out before reaching the UNTIL check above.
        if until_moment is not None and period_dates:
            last = datetime.combine(period_dates[-1], time(23, 59, 59))
            first = datetime.combine(period_dates[0], time(0, 0, 0))
            first_moment, _, _ = _localize(first, schedule, zone,
                                           explicit=True)
            if _comparable(first_moment) > until_moment and last >= start_wall:
                stop = True
        if result.generated == before_period:
            periods_without_progress += 1
            if periods_without_progress > no_progress_limit:
                # A century (four for YEARLY) with no instance means the
                # pattern cannot occur in the Gregorian calendar cycle.
                # Stop and say so instead of scanning to year 9999.
                result.truncated = True
                break
        else:
            periods_without_progress = 0
    if not stop and not result.truncated:
        result.truncated = True

    _note_dtstart(schedule, generated_keys, trace, after)
    _apply_exdates_and_rdates(schedule, zone, generated, result, trace,
                              after)

    generated.sort(key=lambda item: _comparable(item.start))
    if len(generated) > limit:
        generated = generated[:limit]
        result.truncated = True
    result.occurrences = generated
    result.trace.sort(key=lambda entry: entry.candidate)
    return result


def next_after(schedule: Schedule, after: datetime) -> Occurrence | None:
    """First occurrence strictly after the given moment, or None if ended."""
    if schedule.is_aware and after.tzinfo is None:
        raise ParseError(
            "the comparison moment needs a time zone for this schedule",
            part="after",
        )
    if not schedule.is_aware and after.tzinfo is not None:
        raise ParseError(
            "the comparison moment must be floating for this schedule",
            part="after",
        )
    expansion = expand(schedule, limit=1, trace_limit=0, after=after)
    return expansion.occurrences[0] if expansion.occurrences else None


def conflicts(
    first: Schedule,
    second: Schedule,
    duration_minutes: int = 60,
    limit: int = 200,
) -> list[dict]:
    """Overlapping occurrence pairs, each lasting duration_minutes."""
    if duration_minutes < 1 or duration_minutes > 60 * 24 * 31:
        raise ParseError("duration must be 1 minute to 31 days",
                         part="duration")
    if first.is_aware != second.is_aware:
        raise ParseError(
            "both schedules must be time zone aware or both floating",
            part="conflicts",
        )
    span = timedelta(minutes=duration_minutes)
    left = expand(first, limit=limit, trace_limit=0).occurrences
    right = expand(second, limit=limit, trace_limit=0).occurrences
    found = []
    for a in left:
        for b in right:
            if _comparable(a.start) < _comparable(b.start) + span and \
                    _comparable(b.start) < _comparable(a.start) + span:
                found.append({
                    "first": a.start.isoformat(),
                    "second": b.start.isoformat(),
                    "duration_minutes": duration_minutes,
                })
    return found


# Period walking ------------------------------------------------------------

def _periods(schedule: Schedule):
    rule = schedule.rule
    start = schedule.dtstart.date()
    if rule.freq == "DAILY":
        day = start
        while day.year <= 9999:
            yield [day]
            try:
                day += timedelta(days=rule.interval)
            except OverflowError:
                return
    elif rule.freq == "WEEKLY":
        offset = (start.weekday() - rule.wkst) % 7
        week_start = start - timedelta(days=offset)
        while week_start.year <= 9999:
            yield [week_start + timedelta(days=i) for i in range(7)]
            try:
                week_start += timedelta(days=7 * rule.interval)
            except OverflowError:
                return
    elif rule.freq == "MONTHLY":
        year, month = start.year, start.month
        while year <= 9999:
            days = calendar.monthrange(year, month)[1]
            yield [date(year, month, d) for d in range(1, days + 1)]
            month += rule.interval
            year += (month - 1) // 12
            month = (month - 1) % 12 + 1
    else:  # YEARLY
        year = start.year
        while year <= 9999:
            months = rule.bymonth or range(1, 13)
            days = []
            for month in months:
                count = calendar.monthrange(year, month)[1]
                days.extend(date(year, month, d) for d in range(1, count + 1))
            yield days
            year += rule.interval


def _times(schedule: Schedule) -> list[tuple[int, int, int]]:
    if schedule.is_date:
        return [(0, 0, 0)]
    rule = schedule.rule
    hours = rule.byhour or (schedule.dtstart.hour,)
    minutes = rule.byminute or (schedule.dtstart.minute,)
    seconds = rule.bysecond or (schedule.dtstart.second,)
    return sorted(
        (h, m, s) for h in hours for m in minutes for s in seconds
    )


def _date_rejection(schedule: Schedule, day: date):
    """None if the date survives, else (reason code, detail)."""
    rule = schedule.rule
    start = schedule.dtstart
    if rule.bymonth and day.month not in rule.bymonth:
        return "BYMONTH", f"month {day.month} is not in BYMONTH"
    if rule.bymonthday and not _monthday_matches(day, rule.bymonthday):
        return "BYMONTHDAY", f"day {day.day} is not in BYMONTHDAY"
    if rule.byday and not _byday_matches(schedule, day):
        wanted = ", ".join(str(item) for item in rule.byday)
        return "BYDAY", f"{WEEKDAYS[day.weekday()]} {day.isoformat()} " \
                        f"does not match BYDAY={wanted}"
    # Defaults taken from DTSTART when the rule names no day selector.
    if rule.freq == "YEARLY" and not rule.byday and not rule.bymonthday:
        if not rule.bymonth and day.month != start.month:
            return "DTSTART_DEFAULT", \
                "no BYMONTH given, so the DTSTART month is used"
        if day.day != start.day:
            return "DTSTART_DEFAULT", \
                "no day selector given, so the DTSTART day is used"
    if rule.freq == "MONTHLY" and not rule.byday and not rule.bymonthday:
        if day.day != start.day:
            return "DTSTART_DEFAULT", \
                "no day selector given, so the DTSTART day is used"
    if rule.freq == "WEEKLY" and not rule.byday:
        if day.weekday() != start.weekday():
            return "DTSTART_DEFAULT", \
                "no BYDAY given, so the DTSTART weekday is used"
    return None


def _monthday_matches(day: date, values) -> bool:
    days_in_month = calendar.monthrange(day.year, day.month)[1]
    for value in values:
        resolved = value if value > 0 else days_in_month + value + 1
        if day.day == resolved:
            return True
    return False


def _byday_matches(schedule: Schedule, day: date) -> bool:
    rule = schedule.rule
    for item in rule.byday:
        if day.weekday() != item.weekday:
            continue
        if item.ordinal is None:
            return True
        if rule.freq == "YEARLY" and not rule.bymonth:
            position, from_end = _ordinal_in_year(day)
        else:
            days_in_month = calendar.monthrange(day.year, day.month)[1]
            position = (day.day - 1) // 7 + 1
            from_end = -((days_in_month - day.day) // 7 + 1)
        if item.ordinal == position or item.ordinal == from_end:
            return True
    return False


def _ordinal_in_year(day: date) -> tuple[int, int]:
    jan1 = date(day.year, 1, 1)
    dec31 = date(day.year, 12, 31)
    first_offset = (day.weekday() - jan1.weekday()) % 7
    position = ((day.timetuple().tm_yday - 1 - first_offset) // 7) + 1
    last_offset = (dec31.weekday() - day.weekday()) % 7
    days_left = (dec31 - day).days - last_offset
    from_end = -(days_left // 7 + 1)
    return position, from_end


def _apply_bysetpos(candidates, bysetpos):
    if not bysetpos:
        return candidates, []
    chosen = set()
    for position in bysetpos:
        index = position - 1 if position > 0 else len(candidates) + position
        if 0 <= index < len(candidates):
            chosen.add(index)
    selected = [item for i, item in enumerate(candidates) if i in chosen]
    unselected = [item for i, item in enumerate(candidates) if i not in chosen]
    return selected, unselected


# Time zone handling --------------------------------------------------------

def _localize(wall: datetime, schedule: Schedule, zone, explicit: bool):
    """Attach the schedule zone. Returns (moment, notes, is_gap)."""
    if schedule.tzid and zone is not None:
        first = wall.replace(tzinfo=zone, fold=0)
        second = wall.replace(tzinfo=zone, fold=1)
        round_trip = first.astimezone(timezone.utc).astimezone(zone)
        if round_trip.replace(tzinfo=None) != wall:
            if explicit:
                return first, ("explicit time inside a daylight saving gap, "
                               "read with the offset from before the gap",), False
            return first, (), True
        if first.utcoffset() != second.utcoffset():
            return first, ("ambiguous local time, first occurrence used",), False
        return first, (), False
    if schedule.dtstart.tzinfo is not None:
        return wall.replace(tzinfo=timezone.utc), (), False
    return wall, (), False


def _until_moment(schedule: Schedule, zone):
    until = schedule.rule.until
    if until is None:
        return None
    if isinstance(until, datetime):
        return _comparable(until)
    # DATE until with a DATE start: the whole day is included.
    end_of_day = datetime.combine(until, time(23, 59, 59))
    return _comparable(end_of_day)


def _comparable(moment: datetime) -> datetime:
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _key(moment: datetime):
    return _comparable(moment)


# DTSTART anchor, EXDATE, RDATE ---------------------------------------------

def _note_dtstart(schedule, generated_keys, trace, after=None):
    """DTSTART joins the set only when it matches the rule pattern.

    RFC 5545 section 3.8.5.2 leaves a non-matching DTSTART undefined, and
    its worked examples start at the first matching date, so Reprise does
    the same and says so in the trace instead of inventing an instance.
    """
    wall = schedule.dtstart.replace(tzinfo=None)
    zone = ZoneInfo(schedule.tzid) if schedule.tzid else None
    moment, _, _ = _localize(wall, schedule, zone, explicit=True)
    if after is not None and _comparable(moment) <= _comparable(after):
        return
    if _key(moment) not in generated_keys:
        trace(wall, "rejected", "DTSTART_NOT_MATCHING",
              "DTSTART does not match the rule pattern, so the set starts "
              "at the first matching date, as in the RFC 5545 examples")


def _apply_exdates_and_rdates(schedule, zone, generated, result, trace, after=None):
    excluded = set()
    for value in schedule.exdates:
        moment, _, _ = _localize(value.replace(tzinfo=None), schedule, zone,
                                 explicit=True)
        if value.tzinfo is not None:
            moment = value
        excluded.add(_key(moment))
    if excluded:
        kept = []
        for occurrence in generated:
            if _key(occurrence.start) in excluded:
                trace(occurrence.start.replace(tzinfo=None), "rejected",
                      "EXDATE", "removed by EXDATE, exclusions win")
            else:
                kept.append(occurrence)
        generated[:] = kept
    existing = {_key(item.start) for item in generated}
    for value in schedule.rdates:
        moment, notes, _ = _localize(value.replace(tzinfo=None), schedule,
                                     zone, explicit=True)
        if value.tzinfo is not None:
            moment = value
        if _key(moment) in excluded:
            trace(value.replace(tzinfo=None), "rejected", "EXDATE",
                  "RDATE removed by EXDATE, exclusions win")
            continue
        if _key(moment) in existing:
            trace(value.replace(tzinfo=None), "rejected", "DUPLICATE",
                  "RDATE duplicates an existing occurrence, kept once")
            continue
        existing.add(_key(moment))
        if after is None or _comparable(moment) > _comparable(after):
            generated.append(Occurrence(moment, "RDATE", notes))
        trace(value.replace(tzinfo=None), "accepted", "RDATE",
              "added by RDATE")
