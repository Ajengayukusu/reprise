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

    Candidates are streamed, never materialised as a whole period: a
    rule naming every hour, minute, and second of every day of a year
    is 31 million candidates, and a hostile rule must not be able to
    make the engine build them all before answering.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ParseError("limit must be a positive whole number", part="limit")
    if limit > MAX_LIMIT:
        raise LimitError(f"limit {limit} exceeds the maximum {MAX_LIMIT}",
                         part="limit")
    if not isinstance(trace_limit, int) or isinstance(trace_limit, bool) \
            or trace_limit < 0 or trace_limit > MAX_TRACE:
        raise LimitError(f"trace limit must be 0 to {MAX_TRACE}", part="trace")

    result = Expansion()
    zone = ZoneInfo(schedule.tzid) if schedule.tzid else None
    rule = schedule.rule
    start_wall = schedule.dtstart.replace(tzinfo=None)
    until_moment = _until_moment(schedule, zone)

    def trace(candidate: datetime, status: str, reason: str, detail: str):
        if trace_limit == 0:
            return
        if len(result.trace) < trace_limit:
            result.trace.append(
                TraceEntry(candidate.isoformat(), status, reason, detail)
            )
        else:
            result.trace_truncated = True

    def trace_open() -> bool:
        return trace_limit > 0 and len(result.trace) < trace_limit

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
    end_reason = ""
    previous_period_start = None

    for period_dates in _periods(schedule):
        if stop:
            break
        periods += 1
        if periods > MAX_PERIODS:
            result.truncated = True
            end_reason = "limit"
            break
        if rule.interval > 1 and previous_period_start is not None \
                and period_dates and trace_open():
            skipped = _skipped_period_starts(
                rule, previous_period_start, period_dates[0])
            for skipped_start in skipped:
                trace(datetime.combine(skipped_start, time(0, 0, 0)),
                      "rejected", "INTERVAL",
                      f"whole period skipped by INTERVAL={rule.interval}, "
                      f"the rule visits one {rule.freq.lower()} period "
                      f"in every {rule.interval}")
        if period_dates:
            previous_period_start = period_dates[0]
        before_period = result.generated

        # First pass over dates only: which days survive the date parts.
        # The candidate count is arithmetic, so BYSETPOS positions are
        # known without building every candidate datetime.
        surviving_days = []
        for day in period_dates:
            reason = _date_rejection(schedule, day)
            if reason is not None:
                if trace_open():
                    code, detail = reason
                    for hour, minute, second in times:
                        candidate = datetime.combine(
                            day, time(hour, minute, second))
                        if candidate < start_wall:
                            trace(candidate, "rejected", "BEFORE_DTSTART",
                                  "earlier than DTSTART, the recurrence "
                                  "set starts there")
                        else:
                            trace(candidate, "rejected", code, detail)
                        if not trace_open():
                            break
                continue
            # Days before DTSTART stay in the set: BYSETPOS positions
            # are counted from the start of the period, as in the RFC
            # 5545 worked example, not from DTSTART.
            surviving_days.append(day)

        total_candidates = len(surviving_days) * len(times)
        selected_indexes = _bysetpos_indexes(total_candidates, rule.bysetpos)
        if selected_indexes is not None and trace_open():
            # Name a bounded sample of the unselected, with positions.
            # The rest are counted, not built: BYSETPOS=-1 over every
            # second of a year must not iterate 31 million candidates.
            wanted = ", ".join(str(p) for p in rule.bysetpos)
            for index in range(total_candidates):
                if index in selected_indexes:
                    continue
                day = surviving_days[index // len(times)]
                candidate = datetime.combine(
                    day, time(*times[index % len(times)]))
                if candidate >= start_wall:
                    trace(candidate, "rejected", "BYSETPOS",
                          f"position {index + 1} of {total_candidates} "
                          f"in its period, BYSETPOS wants {wanted}")
                if not trace_open():
                    break
        if selected_indexes is None:
            candidate_indexes = range(total_candidates)
        else:
            candidate_indexes = sorted(selected_indexes)
        for index in candidate_indexes:
            if stop:
                break
            day = surviving_days[index // len(times)]
            candidate = datetime.combine(day, time(*times[index % len(times)]))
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
                end_reason = "until"
                break
            if count_target is not None and result.generated >= count_target:
                stop = True
                end_reason = "count"
                break
            if len(generated) >= effective_limit:
                result.truncated = True
                end_reason = "limit"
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
            detail = "matches every rule part"
            if count_target is not None:
                detail += (f"; instance {result.generated} "
                           f"of COUNT={count_target}")
            if notes:
                detail += f"; {'; '.join(notes)}"
            trace(candidate, "accepted", "RRULE", detail)
            if count_target is not None and result.generated >= count_target:
                trace(candidate, "accepted", "COUNT",
                      f"COUNT={count_target} reached, the series ends here")
                stop = True
                end_reason = "count"
                break
        # A period entirely past UNTIL ends the walk even if every date in
        # it was filtered out before reaching the UNTIL check above.
        if until_moment is not None and period_dates and not stop:
            first = datetime.combine(period_dates[0], time(0, 0, 0))
            first_moment, _, _ = _localize(first, schedule, zone,
                                           explicit=True)
            if _comparable(first_moment) > until_moment \
                    and period_dates[-1] >= start_wall.date():
                stop = True
                end_reason = "until"
        if result.generated == before_period:
            periods_without_progress += 1
            if periods_without_progress > no_progress_limit:
                # A century (four for YEARLY) with no instance means the
                # pattern cannot occur in the Gregorian calendar cycle.
                # Stop and say so instead of scanning to year 9999.
                result.truncated = True
                end_reason = "no_occurrence"
                break
        else:
            periods_without_progress = 0
    if not end_reason:
        end_reason = "window_end"
        result.truncated = True
    result.end_reason = end_reason

    _note_dtstart(schedule, generated_keys, trace, after)
    _apply_exdates_and_rdates(schedule, zone, generated, result, trace,
                              after)

    generated.sort(key=lambda item: _comparable(item.start))
    if len(generated) > limit:
        generated = generated[:limit]
        result.truncated = True
        if result.end_reason in ("count", "until"):
            result.end_reason = "limit"
    result.occurrences = generated
    result.trace.sort(key=lambda entry: entry.candidate)
    return result


def _bysetpos_indexes(total: int, bysetpos) -> set | None:
    """Selected candidate indexes for a period, or None for all."""
    if not bysetpos:
        return None
    chosen = set()
    for position in bysetpos:
        index = position - 1 if position > 0 else total + position
        if 0 <= index < total:
            chosen.add(index)
    return chosen


def _skipped_period_starts(rule, previous_start: date, this_start: date):
    """Starts of the periods INTERVAL stepped over, for the trace."""
    skipped = []
    step = {"DAILY": timedelta(days=1), "WEEKLY": timedelta(days=7)}.get(
        rule.freq)
    if step is not None:
        cursor = previous_start + step
        while cursor < this_start and len(skipped) < rule.interval:
            skipped.append(cursor)
            cursor += step
        return skipped
    if rule.freq == "MONTHLY":
        year, month = previous_start.year, previous_start.month
        for _ in range(rule.interval - 1):
            month += 1
            year += (month - 1) // 12
            month = (month - 1) % 12 + 1
            if year > 9999:
                break
            skipped.append(date(year, month, 1))
        return skipped
    return [date(previous_start.year + offset, 1, 1)
            for offset in range(1, rule.interval)
            if previous_start.year + offset <= 9999]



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
    if expansion.occurrences:
        return expansion.occurrences[0]
    if expansion.end_reason in ("limit", "no_occurrence"):
        raise LimitError(
            "the next occurrence is too far from DTSTART to verify",
            part="after")
    return None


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
        try:
            week_start = start - timedelta(days=offset)
        except OverflowError:
            week_start = date.min
        while week_start.year <= 9999:
            days = []
            for i in range(7):
                try:
                    days.append(week_start + timedelta(days=i))
                except OverflowError:
                    break
            yield days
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
    if rule.freq == "WEEKLY" and not rule.byday and not rule.bymonthday:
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

def explain_candidate(schedule: Schedule, candidate: datetime) -> dict:
    """Answer the question a person actually asks: why is this date
    in, or out?

    The candidate is a wall-clock datetime in the schedule zone (or an
    aware instant, converted to that wall clock). The verdict names
    the first deciding rule part, in the same vocabulary as the trace,
    including the cases a period trace cannot show: a date inside a
    period INTERVAL skipped, and a date after COUNT ran out.
    """
    zone = ZoneInfo(schedule.tzid) if schedule.tzid else None
    rule = schedule.rule
    start_wall = schedule.dtstart.replace(tzinfo=None)
    if candidate.tzinfo is not None:
        if zone is not None:
            wall = candidate.astimezone(zone).replace(tzinfo=None)
        elif schedule.dtstart.tzinfo is not None:
            wall = candidate.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            raise ParseError(
                "the candidate carries a time zone but the schedule is "
                "floating", part="candidate")
    else:
        wall = candidate

    def verdict(status, reason, detail, **extra):
        answer = {"candidate": wall.isoformat(), "status": status,
                  "reason": reason, "detail": detail}
        answer.update(extra)
        return answer

    moment, notes, gap = _localize(wall, schedule, zone, explicit=True)
    # EXDATE and RDATE decide before the rule pattern does.
    for value in schedule.exdates:
        excluded, _, _ = _localize(value.replace(tzinfo=None), schedule,
                                   zone, explicit=True)
        if value.tzinfo is not None:
            excluded = value
        if _key(excluded) == _key(moment):
            return verdict("rejected", "EXDATE",
                           "removed by EXDATE, exclusions win over the "
                           "rule and over RDATE")
    for value in schedule.rdates:
        added, _, _ = _localize(value.replace(tzinfo=None), schedule,
                                zone, explicit=True)
        if value.tzinfo is not None:
            added = value
        if _key(added) == _key(moment):
            return verdict("accepted", "RDATE",
                           "added by RDATE, outside the rule pattern")
    if wall < start_wall:
        return verdict("rejected", "BEFORE_DTSTART",
                       "earlier than DTSTART, the recurrence set starts "
                       "there")
    if not _on_interval_grid(schedule, wall.date()):
        return verdict("rejected", "INTERVAL",
                       f"this {rule.freq.lower()} period is skipped by "
                       f"INTERVAL={rule.interval}, the rule visits one "
                       f"period in every {rule.interval}")
    rejection = _date_rejection(schedule, wall.date())
    if rejection is not None:
        code, detail = rejection
        return verdict("rejected", code, detail)
    times = _times(schedule)
    if (wall.hour, wall.minute, wall.second) not in times:
        if rule.byhour and wall.hour not in rule.byhour:
            return verdict("rejected", "BYHOUR",
                           f"hour {wall.hour} is not in BYHOUR="
                           + ",".join(map(str, rule.byhour)))
        if rule.byminute and wall.minute not in rule.byminute:
            return verdict("rejected", "BYMINUTE",
                           f"minute {wall.minute} is not in BYMINUTE="
                           + ",".join(map(str, rule.byminute)))
        if rule.bysecond and wall.second not in rule.bysecond:
            return verdict("rejected", "BYSECOND",
                           f"second {wall.second} is not in BYSECOND="
                           + ",".join(map(str, rule.bysecond)))
        return verdict("rejected", "DTSTART_DEFAULT",
                       "no BYHOUR, BYMINUTE, or BYSECOND given, so the "
                       f"DTSTART time {start_wall:%H:%M:%S} is used")
    if rule.bysetpos:
        position, total = _candidate_position(schedule, wall, times)
        chosen = _bysetpos_indexes(total, rule.bysetpos) or set()
        if position - 1 not in chosen:
            wanted = ", ".join(str(p) for p in rule.bysetpos)
            return verdict("rejected", "BYSETPOS",
                           f"position {position} of {total} in its "
                           f"period, BYSETPOS wants {wanted}",
                           position=position, period_candidates=total)
    _, _, is_gap = _localize(wall, schedule, zone, explicit=False)
    if is_gap:
        return verdict("rejected", "DST_GAP",
                       "this local time does not exist in "
                       f"{schedule.tzid} (clocks jump forward), ignored "
                       "and not counted per RFC 5545 section 3.3.10")
    until_moment = _until_moment(schedule, zone)
    if until_moment is not None and _comparable(moment) > until_moment:
        return verdict("rejected", "UNTIL",
                       "later than UNTIL, which is inclusive")
    # The pattern matches. Is this instance inside COUNT? Ask the
    # engine for the first occurrence at or after the candidate: it is
    # the candidate itself exactly when COUNT has not run out first.
    probe_after = moment - timedelta(seconds=1)
    if schedule.is_aware and probe_after.tzinfo is None:
        probe_after = probe_after.replace(tzinfo=timezone.utc)
    probe = expand(schedule, limit=1, trace_limit=0, after=probe_after)
    if probe.occurrences and _key(probe.occurrences[0].start) == _key(moment):
        detail = "matches every rule part"
        if rule.count is not None:
            detail += f"; instance {probe.generated} of COUNT={rule.count}"
        if notes:
            detail += f"; {'; '.join(notes)}"
        return verdict("accepted", "RRULE", detail,
                       instance=probe.generated)
    if probe.truncated and not probe.occurrences:
        raise LimitError(
            "the candidate is too far from DTSTART to verify against "
            "COUNT", part="candidate")
    if rule.count is not None:
        return verdict("rejected", "COUNT",
                       f"the pattern matches, but COUNT={rule.count} "
                       "instances were already generated before this date")
    return verdict("rejected", "RRULE",
                   "the pattern matches but the series produced no such "
                   "instance, check the trace for the deciding part")


def _on_interval_grid(schedule: Schedule, day: date) -> bool:
    rule = schedule.rule
    if rule.interval == 1:
        return True
    start = schedule.dtstart.date()
    if rule.freq == "DAILY":
        return (day - start).days % rule.interval == 0
    if rule.freq == "WEEKLY":
        start_week = start - timedelta(days=(start.weekday() - rule.wkst) % 7)
        day_week = day - timedelta(days=(day.weekday() - rule.wkst) % 7)
        return ((day_week - start_week).days // 7) % rule.interval == 0
    if rule.freq == "MONTHLY":
        months = (day.year - start.year) * 12 + day.month - start.month
        return months % rule.interval == 0
    return (day.year - start.year) % rule.interval == 0


def _candidate_position(schedule: Schedule, wall: datetime, times):
    """1-based position of a matching candidate inside its period."""
    rule = schedule.rule
    day = wall.date()
    if rule.freq == "DAILY":
        period = [day]
    elif rule.freq == "WEEKLY":
        week_start = day - timedelta(days=(day.weekday() - rule.wkst) % 7)
        period = [week_start + timedelta(days=i) for i in range(7)]
    elif rule.freq == "MONTHLY":
        count = calendar.monthrange(day.year, day.month)[1]
        period = [date(day.year, day.month, d) for d in range(1, count + 1)]
    else:
        period = []
        for month in rule.bymonth or range(1, 13):
            count = calendar.monthrange(day.year, month)[1]
            period.extend(date(day.year, month, d)
                          for d in range(1, count + 1))
    surviving = [d for d in period
                 if _date_rejection(schedule, d) is None]
    total = len(surviving) * len(times)
    day_index = surviving.index(day)
    time_index = times.index((wall.hour, wall.minute, wall.second))
    return day_index * len(times) + time_index + 1, total
