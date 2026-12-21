"""Recurrence expansion with a per-candidate explanation trace.

Algorithm: walk one period at a time (year, month, week, day, hour,
minute, or second, stepped by INTERVAL on the wall clock). Inside a
period, every plausible candidate is tested against each rule part in
RFC 5545 evaluation order, so a rejection can name the first part that
decided it. BYSETPOS then selects from the survivors of that period.
Sub-daily periods that a limit part rejects wholesale are jumped over
arithmetically, never stepped through one second at a time, so a
SECONDLY rule limited to one day a year stays fast and bounded.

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
import math
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .errors import LimitError, ParseError
from .model import WEEKDAYS, Expansion, Occurrence, Schedule, TraceEntry

MAX_LIMIT = 10_000
MAX_TRACE = 5_000
MAX_PERIODS = 250_000
SUBDAILY_FREQS = ("HOURLY", "MINUTELY", "SECONDLY")
# A sub-daily pattern with no instance for a century cannot occur in
# the Gregorian cycle in any combination the limit parts can express,
# the same horizon the DAILY walk uses. Jumps keep reaching it cheap.
SUBDAILY_HORIZON = timedelta(days=36525)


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
                TraceEntry(candidate.isoformat(), status, reason, detail,
                           human_explanation(schedule, candidate, status,
                                             reason, detail))
            )
        else:
            result.trace_truncated = True

    def trace_open() -> bool:
        return trace_limit > 0 and len(result.trace) < trace_limit

    generated: list[Occurrence] = []
    generated_keys: set = set()
    last_key_prune = None
    after_moment = _comparable(after) if after is not None else None
    # Overfetch by the number of exclusions so EXDATE cannot starve the
    # caller of the limit they asked for.
    effective_limit = limit + len(schedule.exdates)
    count_target = rule.count

    def accept(candidate: datetime):
        """One candidate that survived every rule part.

        Returns (stop, end_reason). Shared by the date walk and the
        sub-daily walk so COUNT, UNTIL, DST gap, duplicate, and limit
        semantics cannot drift between frequencies.
        """
        nonlocal last_key_prune
        if candidate < start_wall:
            trace(candidate, "rejected", "BEFORE_DTSTART",
                  "earlier than DTSTART, the recurrence set starts there")
            return False, ""
        moment, notes, gap, offset = _localize(candidate, schedule, zone,
                                       explicit=False)
        if gap:
            trace(candidate, "rejected", "DST_GAP",
                  "this local time does not exist in "
                  f"{schedule.tzid} (clocks jump forward), ignored and "
                  "not counted per RFC 5545 section 3.3.10")
            return False, ""
        comparable = candidate - offset if offset is not None \
            else candidate
        if until_moment is not None and comparable > until_moment:
            trace(candidate, "rejected", "UNTIL",
                  "later than UNTIL, which is inclusive")
            return True, "until"
        if count_target is not None and result.generated >= count_target:
            return True, "count"
        if len(generated) >= effective_limit:
            result.truncated = True
            return True, "limit"
        # Duplicates are checked whether or not the instant will be
        # returned: two Easter years can name the same day, and a
        # duplicate at or before `after` must not count toward
        # COUNT a second time, or next_after and why would lose
        # the real last instance. The key set is pruned to a
        # window far wider than any duplicate can span (BYEASTER
        # offsets reach 366 days either side of Easter, so a
        # duplicate arrives within about 800 days), which keeps a
        # far-future next_after walk from building an unbounded set.
        if comparable in generated_keys:
            trace(candidate, "rejected", "DUPLICATE",
                  "same instant already generated, kept once")
            return False, ""
        generated_keys.add(comparable)
        if len(generated_keys) > 20_000 and (
                last_key_prune is None
                or comparable - last_key_prune > timedelta(days=1)):
            last_key_prune = comparable
            horizon = comparable - timedelta(days=800)
            generated_keys.intersection_update(
                [key for key in generated_keys if key >= horizon])
        append = after is None or comparable > after_moment
        if append:
            source = "DTSTART+RRULE" if candidate == start_wall else "RRULE"
            generated.append(Occurrence(moment, source, notes))
        result.generated += 1
        if trace_limit:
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
            return True, "count"
        return False, ""

    stop = False
    end_reason = ""
    if count_target == 0:
        # An empty series by definition; do not scan for instances
        # COUNT already forbids.
        end_reason = "count"
    elif rule.freq in SUBDAILY_FREQS:
        end_reason = _expand_subdaily(
            schedule, zone, start_wall, until_moment, accept, trace,
            trace_open, trace_limit, result)
    times = _times(schedule) if rule.freq not in SUBDAILY_FREQS else []
    no_progress_limit = {"YEARLY": 402, "MONTHLY": 1200,
                         "WEEKLY": 5200, "DAILY": 36525}.get(rule.freq, 0)
    periods_without_progress = 0
    periods = 0
    previous_period_start = None

    date_periods = _periods(schedule) \
        if rule.freq not in SUBDAILY_FREQS and not end_reason else ()
    for period_year, period_dates in date_periods:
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
            reason = _date_rejection(schedule, day, period_year)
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
            stop, reason = accept(candidate)
            if stop:
                end_reason = reason
        # A period entirely past UNTIL ends the walk even if every date in
        # it was filtered out before reaching the UNTIL check above.
        if until_moment is not None and period_dates and not stop:
            first = datetime.combine(period_dates[0], time(0, 0, 0))
            first_moment, _, _, _ = _localize(first, schedule, zone,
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

    existing = _apply_exdates_and_rdates(
        schedule, zone, generated, result, trace, after)
    # DTSTART entering through RDATE is in the set, so it must not
    # also carry a false DTSTART_NOT_MATCHING row.
    _note_dtstart(schedule, generated_keys | existing, trace, after)

    generated.sort(key=lambda item: _comparable(item.start))
    if len(generated) > limit:
        generated = generated[:limit]
        result.truncated = True
        if result.end_reason in ("count", "until"):
            result.end_reason = "limit"
    result.occurrences = generated
    result.trace.sort(key=lambda entry: entry.candidate)
    return result


def _expand_subdaily(schedule, zone, start_wall, until_moment, accept,
                     trace, trace_open, trace_limit, result) -> str:
    """Walk HOURLY, MINUTELY, or SECONDLY periods on the wall clock.

    The period grid is anchored at the DTSTART hour, minute, or second
    and stepped by INTERVAL in wall time, so a spring forward gap hour
    is generated, ignored, and not counted, and a fall back hour is
    generated once at its first occurrence, exactly as the date walk
    treats those local times. Limit parts (BYMONTH, BYYEARDAY,
    BYMONTHDAY, BYDAY, and the time limits at or above the frequency)
    reject whole periods; those spans are jumped over arithmetically
    instead of stepped, which keeps a SECONDLY rule limited to one
    second a day bounded by days scanned, not seconds.
    """
    rule = schedule.rule
    unit = {"HOURLY": timedelta(hours=1),
            "MINUTELY": timedelta(minutes=1),
            "SECONDLY": timedelta(seconds=1)}[rule.freq]
    step = unit * rule.interval
    if rule.freq == "HOURLY":
        anchor = start_wall.replace(minute=0, second=0)
    elif rule.freq == "MINUTELY":
        anchor = start_wall.replace(second=0)
    else:
        anchor = start_wall
    offsets = _subdaily_offsets(schedule)
    total_candidates = len(offsets)
    selected = _bysetpos_indexes(total_candidates, rule.bysetpos)
    selected_indexes = range(total_candidates) if selected is None \
        else sorted(selected)

    if selected is not None and not selected:
        # The candidate count per period is fixed for sub-daily
        # frequencies, so an empty selection can never fill.
        wanted = ", ".join(str(p) for p in rule.bysetpos)
        trace(start_wall, "rejected", "BYSETPOS",
              f"each period has {total_candidates} candidate(s), "
              f"BYSETPOS wants {wanted}")
        result.truncated = True
        return "no_occurrence"
    if not _time_limits_reachable(schedule, anchor):
        code = "BYHOUR" if rule.byhour else \
            "BYMINUTE" if rule.byminute else "BYSECOND"
        trace(start_wall, "rejected", code,
              "no period on the INTERVAL grid can satisfy the BYHOUR, "
              "BYMINUTE, and BYSECOND limits together")
        result.truncated = True
        return "no_occurrence"

    until_wall = None
    if until_moment is not None and isinstance(rule.until, datetime):
        if schedule.tzid and rule.until.tzinfo is not None:
            until_wall = rule.until.astimezone(zone).replace(tzinfo=None)
        else:
            until_wall = rule.until.replace(tzinfo=None)

    def trace_period_candidates(period, code, detail):
        if trace_limit == 0:
            return
        for offset in offsets:
            if not trace_open():
                result.trace_truncated = True
                return
            candidate = period + offset
            if candidate < start_wall:
                trace(candidate, "rejected", "BEFORE_DTSTART",
                      "earlier than DTSTART, the recurrence set starts "
                      "there")
            else:
                trace(candidate, "rejected", code, detail)

    def advance_trace(previous, following, jump_reason=None):
        """Trace unit periods between two visited grid periods.

        Off-grid unit periods were skipped by INTERVAL. Grid periods
        jumped over were rejected by the limit part that caused the
        jump, which is valid for every one of them because jumps never
        cross the boundary of the unit that part decides. Emission is
        bounded by the trace cap, never by the span jumped.
        """
        if trace_limit == 0 or following <= previous + unit:
            return
        cursor = previous + unit
        while cursor < following:
            if not trace_open():
                result.trace_truncated = True
                return
            if jump_reason is not None and (cursor - anchor) % step == 0:
                code, detail = jump_reason
                if code in ("BYHOUR", "BYMINUTE", "BYSECOND"):
                    current = _time_limit_rejection(schedule, cursor)
                    if current is not None:
                        code, detail = current
                trace(cursor, "rejected", code, detail)
            elif rule.interval > 1:
                trace(cursor, "rejected", "INTERVAL",
                      f"whole period skipped by INTERVAL={rule.interval}, "
                      f"the rule visits one {rule.freq.lower()} period "
                      f"in every {rule.interval}")
            else:
                code, detail = jump_reason
                trace(cursor, "rejected", code, detail)
            try:
                cursor += unit
            except OverflowError:
                return

    def jump_to(period, target, jump_reason):
        following = _next_grid(anchor, step, target)
        if following <= period:
            following = period + step
        advance_trace(period, following, jump_reason)
        return following

    period = anchor
    periods = 0
    last_progress = anchor
    while True:
        periods += 1
        if periods > MAX_PERIODS:
            result.truncated = True
            return "limit"
        if period - last_progress > SUBDAILY_HORIZON:
            result.truncated = True
            return "no_occurrence"
        if until_wall is not None and period > anchor \
                and period > until_wall:
            moment, _, gap, _ = _localize(period, schedule, zone,
                                       explicit=True)
            if not gap and _comparable(moment) > until_moment:
                return "until"
        before_period = result.generated
        try:
            rejection = _date_rejection(schedule, period.date())
            if rejection is not None:
                trace_period_candidates(period, *rejection)
                target = datetime.combine(
                    period.date() + timedelta(days=1), time.min)
                period = jump_to(period, target, rejection)
                continue
            rejection = _time_limit_rejection(schedule, period)
            if rejection is not None:
                trace_period_candidates(period, *rejection)
                target = _limit_jump_target(schedule, period, rejection[0])
                period = jump_to(period, target, rejection)
                continue
        except OverflowError:
            result.truncated = True
            return "window_end"
        if selected is not None and trace_open():
            wanted = ", ".join(str(p) for p in rule.bysetpos)
            for index in range(total_candidates):
                if index in selected:
                    continue
                candidate = period + offsets[index]
                if candidate >= start_wall:
                    trace(candidate, "rejected", "BYSETPOS",
                          f"position {index + 1} of {total_candidates} "
                          f"in its period, BYSETPOS wants {wanted}")
                if not trace_open():
                    break
        for index in selected_indexes:
            stop, reason = accept(period + offsets[index])
            if stop:
                return reason
        if result.generated > before_period:
            last_progress = period
        try:
            following = period + step
        except OverflowError:
            result.truncated = True
            return "window_end"
        advance_trace(period, following)
        period = following


def _subdaily_offsets(schedule: Schedule) -> list:
    """Candidate offsets inside one sub-daily period, in order.

    Components finer than the frequency expand: BYMINUTE and BYSECOND
    inside an hour, BYSECOND inside a minute. Without a BY part the
    DTSTART component is used, as RFC 5545 section 3.3.10 derives
    unspecified information from DTSTART.
    """
    rule = schedule.rule
    start = schedule.dtstart
    if rule.freq == "HOURLY":
        minutes = rule.byminute or (start.minute,)
        seconds = rule.bysecond or (start.second,)
        return [timedelta(minutes=m, seconds=s)
                for m in minutes for s in seconds]
    if rule.freq == "MINUTELY":
        seconds = rule.bysecond or (start.second,)
        return [timedelta(seconds=s) for s in seconds]
    return [timedelta(0)]


def _time_limit_rejection(schedule: Schedule, period: datetime):
    """None if the period passes the time limits, else (code, detail).

    A BY part at or above the frequency limits: BYHOUR limits HOURLY,
    MINUTELY, and SECONDLY; BYMINUTE limits MINUTELY and SECONDLY;
    BYSECOND limits SECONDLY. Finer parts expand instead and are
    handled by _subdaily_offsets.
    """
    rule = schedule.rule
    if rule.byhour and period.hour not in rule.byhour:
        return "BYHOUR", f"hour {period.hour} is not in BYHOUR=" \
            + ",".join(map(str, rule.byhour))
    if rule.freq in ("MINUTELY", "SECONDLY") and rule.byminute \
            and period.minute not in rule.byminute:
        return "BYMINUTE", f"minute {period.minute} is not in BYMINUTE=" \
            + ",".join(map(str, rule.byminute))
    if rule.freq == "SECONDLY" and rule.bysecond \
            and period.second not in rule.bysecond:
        return "BYSECOND", f"second {period.second} is not in BYSECOND=" \
            + ",".join(map(str, rule.bysecond))
    return None


def _time_limits_reachable(schedule: Schedule, anchor: datetime) -> bool:
    """Can any grid period satisfy the time limits together?

    The time of day of grid periods cycles with period
    units_per_day / gcd(INTERVAL, units_per_day) steps, so checking one
    cycle proves reachability or its absence. Without this, a rule
    such as MINUTELY INTERVAL=90 BYHOUR=9 BYMINUTE=0, whose parts are
    each reachable alone but never together, would scan to the
    horizon before answering.
    """
    rule = schedule.rule
    if not (rule.byhour or rule.byminute or rule.bysecond):
        return True
    units_per_day, unit_seconds = {
        "HOURLY": (24, 3600), "MINUTELY": (1440, 60),
        "SECONDLY": (86400, 1)}[rule.freq]
    cycle = units_per_day // math.gcd(rule.interval, units_per_day)
    anchor_tod = anchor.hour * 3600 + anchor.minute * 60 + anchor.second
    step_seconds = rule.interval * unit_seconds
    byhour = set(rule.byhour)
    byminute = set(rule.byminute)
    bysecond = set(rule.bysecond)
    for k in range(cycle):
        tod = (anchor_tod + k * step_seconds) % 86400
        hour, remainder = divmod(tod, 3600)
        minute, second = divmod(remainder, 60)
        if byhour and hour not in byhour:
            continue
        if rule.freq in ("MINUTELY", "SECONDLY") and byminute \
                and minute not in byminute:
            continue
        if rule.freq == "SECONDLY" and bysecond \
                and second not in bysecond:
            continue
        return True
    return False


def _next_grid(anchor: datetime, step: timedelta, target: datetime):
    """First grid period at or after target."""
    if target <= anchor:
        return anchor
    delta = target - anchor
    count = -(-delta // step)
    return anchor + count * step


def _limit_jump_target(schedule: Schedule, period: datetime, code: str):
    """Where to jump when a time limit rejects this period.

    The jump never crosses the boundary of the coarser unit the
    deciding part belongs to, so every grid period jumped over is
    rejected by that same part: a BYHOUR jump stays inside the day,
    a BYMINUTE jump inside the hour, a BYSECOND jump inside the
    minute. Within that bound, a part at the frequency itself jumps
    straight to the next grid period whose component matches.
    """
    rule = schedule.rule
    if code == "BYHOUR":
        midnight = datetime.combine(
            period.date() + timedelta(days=1), time.min)
        if rule.freq == "HOURLY":
            return min(_residue_jump(period, rule, period.hour, 24,
                                     rule.byhour, timedelta(hours=1)),
                       midnight)
        return period.replace(minute=0, second=0) + timedelta(hours=1)
    if code == "BYMINUTE":
        next_hour = period.replace(minute=0, second=0) \
            + timedelta(hours=1)
        if rule.freq == "MINUTELY":
            return min(_residue_jump(period, rule, period.minute, 60,
                                     rule.byminute, timedelta(minutes=1)),
                       next_hour)
        return period.replace(second=0) + timedelta(minutes=1)
    # BYSECOND, only SECONDLY reaches here.
    next_minute = period.replace(second=0) + timedelta(minutes=1)
    return min(_residue_jump(period, rule, period.second, 60,
                             rule.bysecond, timedelta(seconds=1)),
               next_minute)


def _residue_jump(period, rule, component, cycle, values, unit):
    """Next grid period whose component is in values.

    Reachability was proved before the walk, so a matching step
    exists within one component cycle.
    """
    wanted = set(values)
    for k in range(1, cycle + 1):
        if (component + k * rule.interval) % cycle in wanted:
            return period + k * rule.interval * unit
    return period + rule.interval * unit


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


MAX_CONFLICTS = 100_000


def conflicts(
    first: Schedule,
    second: Schedule,
    duration_minutes: int = 60,
    limit: int = 200,
) -> list[dict]:
    """Overlapping occurrence pairs, each lasting duration_minutes.

    Both occurrence lists are sorted and the duration is fixed, so
    a sliding window over the second list finds every pair in
    linear time plus the pairs themselves, never the quadratic
    cross product. The pair list itself is capped: more than
    MAX_CONFLICTS overlapping pairs is rejected by name instead
    of building an unbounded answer, so a SECONDLY pair with a
    31 day duration fails fast and named, not slow and huge.
    """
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
    right_keys = [_comparable(item.start) for item in right]
    found = []
    window_start = 0
    for a in left:
        a_key = _comparable(a.start)
        # A second occurrence ending at or before a starts cannot
        # overlap a or any later first occurrence. Touching is
        # not overlapping.
        while window_start < len(right) and \
                right_keys[window_start] + span <= a_key:
            window_start += 1
        index = window_start
        while index < len(right) and right_keys[index] < a_key + span:
            found.append({
                "first": a.start.isoformat(),
                "second": right[index].start.isoformat(),
                "duration_minutes": duration_minutes,
            })
            if len(found) > MAX_CONFLICTS:
                raise LimitError(
                    f"more than {MAX_CONFLICTS} overlapping pairs, "
                    "reduce --limit or --duration",
                    part="conflicts")
            index += 1
    return found



# Week numbers and Easter ---------------------------------------------------
#
# BYWEEKNO follows RFC 5545 section 3.3.10: week 1 is the first week,
# starting on WKST, that contains at least four days of the year (the
# ISO 8601 rule when WKST is Monday). BYEASTER is not in RFC 5545; it
# is the widely implemented extension (python-dateutil) naming a day
# by its offset from Western Easter Sunday, declared as an extension
# in the README. Both are YEARLY only, enforced by the parser.

def easter_sunday(year: int) -> date:
    """Western Easter Sunday by the Gregorian computus."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _week1_start(year: int, wkst: int) -> date:
    """First day of week 1 of the given week-numbering year."""
    jan1 = date(year, 1, 1)
    try:
        start = jan1 - timedelta(days=(jan1.weekday() - wkst) % 7)
    except OverflowError:
        start = date.min
    if (jan1 - start).days > 3:
        # Fewer than four days of this week fall inside the year.
        start += timedelta(days=7)
    return start


def _weeks_in_year(year: int, wkst: int) -> int:
    if year >= 9999:
        return 52
    return (_week1_start(year + 1, wkst) - _week1_start(year, wkst)).days // 7


def _week_year_of(day: date, wkst: int) -> int:
    for year in (day.year + 1, day.year, day.year - 1):
        if 1 <= year <= 9999 and _week1_start(year, wkst) <= day:
            return year
    return day.year


def _week_number(day: date, year: int, wkst: int) -> int:
    return (day - _week1_start(year, wkst)).days // 7 + 1


def _attribution_year(schedule: Schedule, day: date) -> int:
    """The YEARLY period a day belongs to, for INTERVAL and filters."""
    rule = schedule.rule
    if rule.byweekno:
        return _week_year_of(day, rule.wkst)
    if rule.byeaster:
        for year in (day.year - 1, day.year, day.year + 1):
            if 1 <= year <= 9999 and \
                    (day - easter_sunday(year)).days in rule.byeaster:
                return year
    return day.year


def _year_period_days(schedule: Schedule, year: int) -> list:
    rule = schedule.rule
    if rule.byweekno:
        first = _week1_start(year, rule.wkst)
        if year >= 9999:
            last = date.max
        else:
            last = _week1_start(year + 1, rule.wkst) - timedelta(days=1)
        count = (last - first).days + 1
        return [first + timedelta(days=i) for i in range(count)]
    if rule.byeaster:
        easter = easter_sunday(year)
        try:
            first = easter + timedelta(days=min(rule.byeaster))
        except OverflowError:
            first = date.max if min(rule.byeaster) > 0 else date.min
        try:
            last = easter + timedelta(days=max(rule.byeaster))
        except OverflowError:
            last = date.max if max(rule.byeaster) > 0 else date.min
        count = (last - first).days + 1
        return [first + timedelta(days=i) for i in range(count)]
    months = rule.bymonth or range(1, 13)
    days = []
    for month in months:
        count = calendar.monthrange(year, month)[1]
        days.extend(date(year, month, d) for d in range(1, count + 1))
    return days

# Period walking ------------------------------------------------------------

def _periods(schedule: Schedule):
    rule = schedule.rule
    start = schedule.dtstart.date()
    if rule.freq == "DAILY":
        day = start
        while day.year <= 9999:
            yield None, [day]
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
            yield None, days
            try:
                week_start += timedelta(days=7 * rule.interval)
            except OverflowError:
                return
    elif rule.freq == "MONTHLY":
        year, month = start.year, start.month
        while year <= 9999:
            days = calendar.monthrange(year, month)[1]
            yield None, [date(year, month, d) for d in range(1, days + 1)]
            month += rule.interval
            year += (month - 1) // 12
            month = (month - 1) % 12 + 1
    else:  # YEARLY
        # With BYWEEKNO or BYEASTER the period is attributed to a
        # week-numbering year or an Easter year, whose days can spill
        # into the neighbouring calendar years. The walk starts one
        # period earlier when DTSTART itself spills, so an instance
        # in the first days of January that belongs to the previous
        # week-year is still generated exactly once.
        year = _attribution_year(schedule, start)
        while year <= 9999:
            yield year, _year_period_days(schedule, year)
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


def _date_rejection(schedule: Schedule, day: date, period_year=None):
    """None if the date survives, else (reason code, detail)."""
    rule = schedule.rule
    start = schedule.dtstart
    if rule.bymonth and day.month not in rule.bymonth:
        return "BYMONTH", f"month {day.month} is not in BYMONTH"
    if rule.byweekno:
        year = period_year if period_year is not None \
            else _week_year_of(day, rule.wkst)
        number = _week_number(day, year, rule.wkst)
        weeks = _weeks_in_year(year, rule.wkst)
        wanted = {value if value > 0 else weeks + value + 1
                  for value in rule.byweekno}
        if number not in wanted:
            return "BYWEEKNO", f"week {number} of week-year {year} " \
                f"({weeks} weeks) is not in BYWEEKNO=" \
                + ",".join(map(str, rule.byweekno))
    if rule.byyearday and not _yearday_matches(day, rule.byyearday):
        ordinal = day.timetuple().tm_yday
        return "BYYEARDAY", f"day {ordinal} of {day.year} is not in " \
            "BYYEARDAY=" + ",".join(map(str, rule.byyearday))
    if rule.bymonthday and not _monthday_matches(day, rule.bymonthday):
        return "BYMONTHDAY", f"day {day.day} is not in BYMONTHDAY"
    if rule.byday and not _byday_matches(schedule, day):
        wanted = ", ".join(str(item) for item in rule.byday)
        return "BYDAY", f"{WEEKDAYS[day.weekday()]} {day.isoformat()} " \
                        f"does not match BYDAY={wanted}"
    if rule.byeaster:
        year = period_year if period_year is not None \
            else _attribution_year(schedule, day)
        easter = easter_sunday(year)
        offset = (day - easter).days
        if offset not in rule.byeaster:
            return "BYEASTER", f"{day.isoformat()} is {offset} days " \
                f"from Easter Sunday {easter.isoformat()}, BYEASTER " \
                "wants " + ",".join(map(str, rule.byeaster))
    # Defaults taken from DTSTART when the rule names no day selector.
    if rule.freq == "YEARLY" and not rule.byday and not rule.bymonthday \
            and not rule.byyearday and not rule.byweekno \
            and not rule.byeaster:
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


def _yearday_matches(day: date, values) -> bool:
    ordinal = day.timetuple().tm_yday
    days_in_year = 366 if calendar.isleap(day.year) else 365
    for value in values:
        resolved = value if value > 0 else days_in_year + value + 1
        if ordinal == resolved:
            return True
    return False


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
    """Attach the schedule zone.

    Returns (moment, notes, is_gap, utc_offset). The offset is handed
    back so callers can compute the UTC comparable by subtraction
    instead of paying for another zoneinfo lookup per candidate.
    """
    if schedule.tzid and zone is not None:
        first = wall.replace(tzinfo=zone, fold=0)
        second = wall.replace(tzinfo=zone, fold=1)
        offset = first.utcoffset()
        if offset == second.utcoffset():
            # Ordinary local time. The round trip below is only needed
            # where the folds disagree, which is exactly the gap and
            # overlap windows; skipping it elsewhere keeps a SECONDLY
            # walk in a named zone fast.
            return first, (), False, offset
        round_trip = first.astimezone(timezone.utc).astimezone(zone)
        if round_trip.replace(tzinfo=None) != wall:
            if explicit:
                return first, ("explicit time inside a daylight saving gap, "
                               "read with the offset from before the gap",), \
                    False, offset
            return first, (), True, offset
        return first, ("ambiguous local time, first occurrence used",), \
            False, offset
    if schedule.dtstart.tzinfo is not None:
        return wall.replace(tzinfo=timezone.utc), (), False, timedelta(0)
    return wall, (), False, None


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
        # UTC wall clock by arithmetic, cheaper than astimezone on a
        # quarter million SECONDLY candidates and exactly equal to it.
        return moment.replace(tzinfo=None) - moment.utcoffset()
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
    moment, _, _, _ = _localize(wall, schedule, zone, explicit=True)
    if after is not None and _comparable(moment) <= _comparable(after):
        return
    if _key(moment) not in generated_keys:
        trace(wall, "rejected", "DTSTART_NOT_MATCHING",
              "DTSTART does not match the rule pattern, so the set starts "
              "at the first matching date, as in the RFC 5545 examples")


def _apply_exdates_and_rdates(schedule, zone, generated, result, trace, after=None):
    excluded = set()
    for value in schedule.exdates:
        moment, _, _, _ = _localize(value.replace(tzinfo=None), schedule, zone,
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
        moment, notes, _, _ = _localize(value.replace(tzinfo=None), schedule,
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
    return existing


# Plain human explanations --------------------------------------------------
#
# The trace detail speaks rule parts; the explanation speaks like a
# person answering "why is this date not there?". Same verdict, same
# deciding part, concrete numbers from the candidate itself.

_MONTH_NAMES = ("January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November",
                "December")
_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday")
_ORDINALS = ("first", "second", "third", "fourth", "fifth")


def _human_date(day: date) -> str:
    return f"{day.day} {_MONTH_NAMES[day.month - 1]} {day.year}"


def _ordinal_word(number: int) -> str:
    if 1 <= number <= 5:
        return _ORDINALS[number - 1]
    return f"{number}th"


def _byday_wanted_text(schedule: Schedule) -> str:
    parts = []
    for item in schedule.rule.byday:
        name = _WEEKDAY_NAMES[item.weekday]
        if item.ordinal is None:
            parts.append(f"every {name}")
        elif item.ordinal > 0:
            parts.append(f"the {_ordinal_word(item.ordinal)} {name}")
        elif item.ordinal == -1:
            parts.append(f"the last {name}")
        else:
            parts.append(f"the {_ordinal_word(-item.ordinal)} "
                         f"{name} from the end")
    return " or ".join(parts)


def human_explanation(schedule: Schedule, candidate: datetime,
                      status: str, reason: str, detail: str) -> str:
    """One plain sentence for a kept or dropped candidate."""
    rule = schedule.rule
    day = candidate.date()
    when = _human_date(day)
    kept = status == "accepted"
    verb = "is kept" if kept else "is dropped"
    if reason == "BYDAY" and rule.byday:
        wanted = _byday_wanted_text(schedule)
        if not any(item.ordinal for item in rule.byday):
            scope = ""
            position = (day.day - 1) // 7 + 1
            where = _MONTH_NAMES[day.month - 1]
        elif rule.freq == "YEARLY" and not rule.bymonth:
            # An ordinal BYDAY in a YEARLY rule with no BYMONTH
            # counts within the year, not the month: -1FR is the
            # last Friday of the year, 20MO the twentieth Monday.
            scope = "of the year"
            position, _ = _ordinal_in_year(day)
            where = str(day.year)
        else:
            scope = "of the month"
            position = (day.day - 1) // 7 + 1
            where = _MONTH_NAMES[day.month - 1]
        return (f"{when} {verb} because the rule asks for {wanted} "
                f"{scope}, and {when} is the "
                f"{_ordinal_word(position)} "
                f"{_WEEKDAY_NAMES[day.weekday()]} of "
                f"{where}.").replace("  ", " ")
    if reason == "BYWEEKNO" or (kept and rule.byweekno):
        year = _week_year_of(day, rule.wkst)
        number = _week_number(day, year, rule.wkst)
        weeks = _weeks_in_year(year, rule.wkst)
        return (f"{when} {verb} because it falls in week {number} of "
                f"week-year {year}, which has {weeks} weeks, and the "
                f"rule names week "
                + ", ".join(str(v) for v in rule.byweekno) + ".")
    if reason == "BYEASTER" or (kept and rule.byeaster):
        year = _attribution_year(schedule, day)
        easter = easter_sunday(year)
        offset = (day - easter).days
        if offset == 0:
            relation = f"it is Easter Sunday itself ({_human_date(easter)})"
        elif offset < 0:
            relation = (f"it is {-offset} day"
                        f"{'s' if offset != -1 else ''} before Easter "
                        f"Sunday ({_human_date(easter)})")
        else:
            relation = (f"it is {offset} day"
                        f"{'s' if offset != 1 else ''} after Easter "
                        f"Sunday ({_human_date(easter)})")
        return (f"{when} {verb} because {relation}, and the rule "
                f"names offset "
                + ", ".join(str(v) for v in rule.byeaster) + ".")
    if reason == "BYMONTHDAY":
        return (f"{when} {verb} because the rule names day "
                + ", ".join(str(v) for v in rule.bymonthday)
                + f" of the month, and this is day {day.day}.")
    if reason == "BYMONTH":
        return (f"{when} {verb} because the rule only runs in "
                + ", ".join(_MONTH_NAMES[v - 1] for v in rule.bymonth)
                + f", and this is {_MONTH_NAMES[day.month - 1]}.")
    if reason == "BYYEARDAY":
        ordinal = day.timetuple().tm_yday
        return (f"{when} {verb} because it is day {ordinal} of "
                f"{day.year}, and the rule names day "
                + ", ".join(str(v) for v in rule.byyearday) + ".")
    if reason == "BYSETPOS":
        return f"{when} {verb} because {detail}."
    if reason == "COUNT":
        if kept:
            noun = "occurrence" if rule.count == 1 else "occurrences"
            return (f"{when} is kept and completes the series: "
                    f"the rule asked for {rule.count} {noun} and "
                    f"this is the last one.")
        return (f"{when} {verb} because the rule already produced "
                f"its {rule.count} occurrences before this date.")
    if reason == "UNTIL":
        return f"{when} {verb} because it is after the rule end date."
    if reason == "INTERVAL":
        return (f"{when} {verb} because the rule only visits one "
                f"{rule.freq.lower()} period in every {rule.interval}, "
                f"and this period is skipped.")
    if reason == "EXDATE":
        return f"{when} {verb} because it is listed as an exception."
    if reason == "RDATE":
        return f"{when} {verb} because it was added explicitly."
    if reason == "DST_GAP":
        return (f"{when} {verb} because that local time never happens "
                f"in {schedule.tzid}: the clocks jump forward over it.")
    if reason == "BEFORE_DTSTART":
        return f"{when} {verb} because it is before the series starts."
    if reason in ("BYHOUR", "BYMINUTE", "BYSECOND"):
        return (f"{when} at {candidate:%H:%M:%S} {verb} because "
                f"{detail}.")
    if kept:
        return f"{when} {verb} because it matches every part of the rule."
    return f"{when} {verb} because {detail}."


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
                  "reason": reason, "detail": detail,
                  "explanation": human_explanation(
                      schedule, wall, status, reason, detail)}
        answer.update(extra)
        return answer

    moment, notes, gap, _ = _localize(wall, schedule, zone, explicit=True)
    # An aware candidate names an instant, which may be the second
    # occurrence of an ambiguous wall time. Match EXDATE and RDATE
    # against that instant, not against the first occurrence the
    # wall clock alone would resolve to.
    candidate_key = _key(candidate) if candidate.tzinfo is not None \
        else _key(moment)
    # EXDATE and RDATE decide before the rule pattern does.
    for value in schedule.exdates:
        excluded, _, _, _ = _localize(value.replace(tzinfo=None), schedule,
                                   zone, explicit=True)
        if value.tzinfo is not None:
            excluded = value
        if _key(excluded) == candidate_key:
            return verdict("rejected", "EXDATE",
                           "removed by EXDATE, exclusions win over the "
                           "rule and over RDATE")
    for value in schedule.rdates:
        added, _, _, _ = _localize(value.replace(tzinfo=None), schedule,
                                zone, explicit=True)
        if value.tzinfo is not None:
            added = value
        if _key(added) == candidate_key:
            return verdict("accepted", "RDATE",
                           "added by RDATE, outside the rule pattern")
    if wall.microsecond:
        raise ParseError(
            "the candidate must be a whole second, recurrence "
            "instances have second precision", part="candidate")
    if wall < start_wall:
        return verdict("rejected", "BEFORE_DTSTART",
                       "earlier than DTSTART, the recurrence set starts "
                       "there")
    if candidate.tzinfo is not None and candidate_key != _key(moment):
        return verdict("rejected", "DST_AMBIGUOUS",
                       "this is the second occurrence of an ambiguous "
                       f"local time in {schedule.tzid}; the first "
                       "occurrence is used, so this instant is not "
                       "generated")
    if not _on_interval_grid(schedule, wall):
        return verdict("rejected", "INTERVAL",
                       f"this {rule.freq.lower()} period is skipped by "
                       f"INTERVAL={rule.interval}, the rule visits one "
                       f"period in every {rule.interval}")
    rejection = _date_rejection(
        schedule, wall.date(), _attribution_year(schedule, wall.date()))
    if rejection is not None:
        code, detail = rejection
        return verdict("rejected", code, detail)
    times = _times(schedule) if rule.freq not in SUBDAILY_FREQS else []
    rejection = _candidate_time_rejection(schedule, wall, times)
    if rejection is not None:
        code, detail = rejection
        return verdict("rejected", code, detail)
    if rule.bysetpos:
        position, total = _candidate_position(schedule, wall, times)
        chosen = _bysetpos_indexes(total, rule.bysetpos) or set()
        if position - 1 not in chosen:
            wanted = ", ".join(str(p) for p in rule.bysetpos)
            return verdict("rejected", "BYSETPOS",
                           f"position {position} of {total} in its "
                           f"period, BYSETPOS wants {wanted}",
                           position=position, period_candidates=total)
    _, _, is_gap, _ = _localize(wall, schedule, zone, explicit=False)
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


def _candidate_time_rejection(schedule: Schedule, wall: datetime, times):
    """None if the candidate time survives, else (code, detail).

    Mirrors the expansion order BYHOUR, BYMINUTE, BYSECOND. Parts at
    or above the frequency limit; finer parts expand, or default to
    the DTSTART component when the rule does not name them.
    """
    rule = schedule.rule
    start = schedule.dtstart
    if rule.freq in SUBDAILY_FREQS:
        rejection = _time_limit_rejection(schedule, wall)
        if rejection is not None:
            return rejection
        if rule.freq == "HOURLY":
            if rule.byminute and wall.minute not in rule.byminute:
                return "BYMINUTE", f"minute {wall.minute} is not in " \
                    "BYMINUTE=" + ",".join(map(str, rule.byminute))
            if not rule.byminute and wall.minute != start.minute:
                return "DTSTART_DEFAULT", "no BYMINUTE given, so the " \
                    f"DTSTART minute {start.minute} is used"
        if rule.freq in ("HOURLY", "MINUTELY"):
            if rule.bysecond and wall.second not in rule.bysecond:
                return "BYSECOND", f"second {wall.second} is not in " \
                    "BYSECOND=" + ",".join(map(str, rule.bysecond))
            if not rule.bysecond and wall.second != start.second:
                return "DTSTART_DEFAULT", "no BYSECOND given, so the " \
                    f"DTSTART second {start.second} is used"
        return None
    if (wall.hour, wall.minute, wall.second) in times:
        return None
    if rule.byhour and wall.hour not in rule.byhour:
        return "BYHOUR", f"hour {wall.hour} is not in BYHOUR=" \
            + ",".join(map(str, rule.byhour))
    if rule.byminute and wall.minute not in rule.byminute:
        return "BYMINUTE", f"minute {wall.minute} is not in BYMINUTE=" \
            + ",".join(map(str, rule.byminute))
    if rule.bysecond and wall.second not in rule.bysecond:
        return "BYSECOND", f"second {wall.second} is not in BYSECOND=" \
            + ",".join(map(str, rule.bysecond))
    return "DTSTART_DEFAULT", "no BYHOUR, BYMINUTE, or BYSECOND " \
        f"given, so the DTSTART time {start:%H:%M:%S} is used"


def _on_interval_grid(schedule: Schedule, wall: datetime) -> bool:
    rule = schedule.rule
    if rule.interval == 1:
        return True
    start_wall = schedule.dtstart.replace(tzinfo=None)
    if rule.freq == "HOURLY":
        delta = wall.replace(minute=0, second=0) \
            - start_wall.replace(minute=0, second=0)
        return (delta // timedelta(hours=1)) % rule.interval == 0
    if rule.freq == "MINUTELY":
        delta = wall.replace(second=0) - start_wall.replace(second=0)
        return (delta // timedelta(minutes=1)) % rule.interval == 0
    if rule.freq == "SECONDLY":
        delta = wall - start_wall
        return (delta // timedelta(seconds=1)) % rule.interval == 0
    day = wall.date()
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
    return (_attribution_year(schedule, day)
            - _attribution_year(schedule, start)) % rule.interval == 0


def _candidate_position(schedule: Schedule, wall: datetime, times):
    """1-based position of a matching candidate inside its period."""
    rule = schedule.rule
    if rule.freq in SUBDAILY_FREQS:
        offsets = _subdaily_offsets(schedule)
        if rule.freq == "HOURLY":
            period_start = wall.replace(minute=0, second=0)
        elif rule.freq == "MINUTELY":
            period_start = wall.replace(second=0)
        else:
            period_start = wall
        return offsets.index(wall - period_start) + 1, len(offsets)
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
        period_year = _attribution_year(schedule, day)
        period = _year_period_days(schedule, period_year)
    surviving = [d for d in period
                 if _date_rejection(
                     schedule, d,
                     _attribution_year(schedule, day)
                     if rule.freq == "YEARLY" else None) is None]
    total = len(surviving) * len(times)
    day_index = surviving.index(day)
    time_index = times.index((wall.hour, wall.minute, wall.second))
    return day_index * len(times) + time_index + 1, total
