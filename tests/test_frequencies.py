"""HOURLY, MINUTELY, SECONDLY, and BYYEARDAY.

Expected values are computed by hand from RFC 5545 section 3.3.10:
a BY part at or above the frequency limits, a finer part expands,
and unspecified finer components come from DTSTART. DST cases use
America/New_York 2026: spring forward March 8, fall back November 1.
"""

import calendar
import unittest
from datetime import datetime, timedelta

from reprise import build_schedule, expand, parse_ics, parse_rrule
from reprise.engine import explain_candidate, next_after
from reprise.errors import LimitError, RepriseError
from reprise.parser import parse_datetime_value


def starts(dtstart, rrule, tzid=None, limit=20, **kwargs):
    schedule = build_schedule(dtstart, rrule, tzid=tzid, **kwargs)
    result = expand(schedule, limit=limit)
    return [item.start.isoformat() for item in result.occurrences], result


def ask(dtstart, rrule, candidate, tzid=None):
    schedule = build_schedule(dtstart, rrule, tzid=tzid)
    return explain_candidate(schedule, parse_datetime_value(candidate))


class SubdailyBasics(unittest.TestCase):
    def test_hourly_count_and_interval(self):
        got, result = starts("20261219T090000", "FREQ=HOURLY;COUNT=4")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T10:00:00",
                               "2026-12-19T11:00:00", "2026-12-19T12:00:00"])
        self.assertEqual(result.end_reason, "count")
        got, _ = starts("20261219T090000", "FREQ=HOURLY;INTERVAL=3;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T12:00:00",
                               "2026-12-19T15:00:00"])

    def test_minutely_and_secondly_interval(self):
        got, _ = starts("20261219T090000", "FREQ=MINUTELY;INTERVAL=15;COUNT=5")
        self.assertEqual(got[-1], "2026-12-19T10:00:00")
        self.assertEqual(len(got), 5)
        got, _ = starts("20261219T090000", "FREQ=SECONDLY;INTERVAL=30;COUNT=4")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T09:00:30",
                               "2026-12-19T09:01:00", "2026-12-19T09:01:30"])

    def test_finer_components_default_to_dtstart(self):
        got, _ = starts("20261219T093045", "FREQ=HOURLY;COUNT=2")
        self.assertEqual(got, ["2026-12-19T09:30:45", "2026-12-19T10:30:45"])
        got, _ = starts("20261219T093045", "FREQ=MINUTELY;COUNT=2")
        self.assertEqual(got, ["2026-12-19T09:30:45", "2026-12-19T09:31:45"])

    def test_finer_parts_expand(self):
        got, _ = starts("20261219T090000",
                        "FREQ=HOURLY;BYMINUTE=0,30;BYSECOND=15;COUNT=4")
        self.assertEqual(got, ["2026-12-19T09:00:15", "2026-12-19T09:30:15",
                               "2026-12-19T10:00:15", "2026-12-19T10:30:15"])
        got, _ = starts("20261219T090000",
                        "FREQ=MINUTELY;BYSECOND=0,30;COUNT=4")
        self.assertEqual(got[1], "2026-12-19T09:00:30")

    def test_parts_at_frequency_limit(self):
        # BYHOUR limits HOURLY; the DTSTART minute is kept.
        got, _ = starts("20261219T083000", "FREQ=HOURLY;BYHOUR=9,17;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:30:00", "2026-12-19T17:30:00",
                               "2026-12-20T09:30:00"])
        # BYMINUTE limits MINUTELY, BYSECOND limits SECONDLY.
        got, _ = starts("20261219T085900",
                        "FREQ=MINUTELY;BYMINUTE=0,30;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T09:30:00",
                               "2026-12-19T10:00:00"])
        got, _ = starts("20261219T085959",
                        "FREQ=SECONDLY;BYHOUR=9;BYMINUTE=0;BYSECOND=0,30;"
                        "COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T09:00:30",
                               "2026-12-20T09:00:00"])

    def test_date_parts_limit_subdaily(self):
        # 2026-12-19 is a Saturday; the next Monday is December 21.
        got, _ = starts("20261219T090000", "FREQ=HOURLY;BYDAY=MO;COUNT=2")
        self.assertEqual(got, ["2026-12-21T00:00:00", "2026-12-21T01:00:00"])
        got, _ = starts("20260130T090000",
                        "FREQ=HOURLY;BYMONTHDAY=-1;BYHOUR=9;COUNT=3")
        self.assertEqual(got, ["2026-01-31T09:00:00", "2026-02-28T09:00:00",
                               "2026-03-31T09:00:00"])
        got, _ = starts("20261231T230000",
                        "FREQ=HOURLY;BYMONTH=1;BYHOUR=0;COUNT=2")
        self.assertEqual(got, ["2027-01-01T00:00:00", "2027-01-02T00:00:00"])
        got, _ = starts("20261231T230000",
                        "FREQ=HOURLY;BYYEARDAY=1;COUNT=2")
        self.assertEqual(got, ["2027-01-01T00:00:00", "2027-01-01T01:00:00"])

    def test_first_period_candidates_before_dtstart_dropped(self):
        got, result = starts("20261219T093000",
                             "FREQ=HOURLY;BYMINUTE=0,45;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:45:00", "2026-12-19T10:00:00",
                               "2026-12-19T10:45:00"])
        reasons = {(e.candidate, e.reason) for e in result.trace}
        self.assertIn(("2026-12-19T09:00:00", "BEFORE_DTSTART"), reasons)


class BysetposSubdaily(unittest.TestCase):
    def test_hourly_bysetpos_last_minute(self):
        got, _ = starts("20261219T090000",
                        "FREQ=HOURLY;BYMINUTE=0,15,30,45;BYSETPOS=-1;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:45:00", "2026-12-19T10:45:00",
                               "2026-12-19T11:45:00"])

    def test_minutely_bysetpos(self):
        got, _ = starts("20261219T090000",
                        "FREQ=MINUTELY;BYSECOND=0,30;BYSETPOS=2;COUNT=3")
        self.assertEqual(got, ["2026-12-19T09:00:30", "2026-12-19T09:01:30",
                               "2026-12-19T09:02:30"])

    def test_bysetpos_positions_count_from_period_start(self):
        # Position 1 of the first hour is 09:00, before DTSTART, so the
        # first kept instance is 10:00, as in the RFC worked examples.
        got, _ = starts("20261219T093000",
                        "FREQ=HOURLY;BYMINUTE=0,45;BYSETPOS=1;COUNT=2")
        self.assertEqual(got, ["2026-12-19T10:00:00", "2026-12-19T11:00:00"])

    def test_secondly_bysetpos_beyond_period_never_occurs(self):
        got, result = starts("20261219T090000",
                             "FREQ=SECONDLY;BYSECOND=0;BYSETPOS=2;COUNT=3")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")


class CountUntilSubdaily(unittest.TestCase):
    def test_until_inclusive(self):
        got, result = starts("20261219T090000",
                             "FREQ=HOURLY;UNTIL=20261219T120000")
        self.assertEqual(len(got), 4)
        self.assertEqual(got[-1], "2026-12-19T12:00:00")
        self.assertEqual(result.end_reason, "until")

    def test_until_ends_walk_even_when_periods_filtered(self):
        got, result = starts("20261219T090000",
                             "FREQ=HOURLY;BYHOUR=9;UNTIL=20261221T080000")
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-20T09:00:00"])
        self.assertEqual(result.end_reason, "until")

    def test_until_before_dtstart_and_count_zero(self):
        got, result = starts("20261219T090000",
                             "FREQ=HOURLY;UNTIL=20261219T080000")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "until")
        got, result = starts("20261219T090000", "FREQ=HOURLY;BYHOUR=9;COUNT=0")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "count")

    def test_exdate_does_not_refill_count(self):
        got, result = starts("20261219T090000",
                             "FREQ=MINUTELY;INTERVAL=20;COUNT=4",
                             exdate_texts=["20261219T092000"])
        self.assertEqual(got, ["2026-12-19T09:00:00", "2026-12-19T09:40:00",
                               "2026-12-19T10:00:00"])
        self.assertEqual(result.generated, 4)

    def test_next_after_subdaily(self):
        schedule = build_schedule("20261219T090000", "FREQ=HOURLY;COUNT=100")
        nxt = next_after(schedule, datetime(2026, 12, 20, 11, 30))
        self.assertEqual(nxt.start, datetime(2026, 12, 20, 12, 0))
        schedule = build_schedule("20261219T090000",
                                  "FREQ=SECONDLY;INTERVAL=45;COUNT=10")
        nxt = next_after(schedule, datetime(2026, 12, 19, 9, 1, 0))
        self.assertEqual(nxt.start, datetime(2026, 12, 19, 9, 1, 30))


class DstSubdaily(unittest.TestCase):
    def test_hourly_spring_forward_gap_not_counted(self):
        got, result = starts("20260308T000000", "FREQ=HOURLY;COUNT=5",
                             tzid="America/New_York")
        self.assertEqual(got, ["2026-03-08T00:00:00-05:00",
                               "2026-03-08T01:00:00-05:00",
                               "2026-03-08T03:00:00-04:00",
                               "2026-03-08T04:00:00-04:00",
                               "2026-03-08T05:00:00-04:00"])
        gap = [e for e in result.trace if e.reason == "DST_GAP"]
        self.assertEqual([e.candidate for e in gap], ["2026-03-08T02:00:00"])

    def test_hourly_fall_back_first_occurrence_only(self):
        schedule = build_schedule("20261101T000000", "FREQ=HOURLY;COUNT=5",
                                  tzid="America/New_York")
        result = expand(schedule, limit=10)
        offsets = [item.start.utcoffset().total_seconds() / 3600
                   for item in result.occurrences]
        self.assertEqual(offsets, [-4, -4, -5, -5, -5])
        self.assertTrue(any("ambiguous" in note
                            for note in result.occurrences[1].notes))

    def test_minutely_spring_forward(self):
        got, _ = starts("20260308T013000", "FREQ=MINUTELY;INTERVAL=30;COUNT=4",
                        tzid="America/New_York")
        self.assertEqual(got, ["2026-03-08T01:30:00-05:00",
                               "2026-03-08T03:00:00-04:00",
                               "2026-03-08T03:30:00-04:00",
                               "2026-03-08T04:00:00-04:00"])

    def test_until_utc_across_gap(self):
        # 07:00 UTC is 03:00 daylight time, inclusive.
        got, result = starts("20260308T000000",
                             "FREQ=HOURLY;UNTIL=20260308T070000Z",
                             tzid="America/New_York")
        self.assertEqual(got[-1], "2026-03-08T03:00:00-04:00")
        self.assertEqual(result.end_reason, "until")

    def test_exdate_second_occurrence_does_not_remove_first(self):
        # 06:00 UTC is the second 01:00 (standard time), which the
        # rule never generates; the first 01:00 stays.
        got, _ = starts("20261101T000000", "FREQ=HOURLY;COUNT=4",
                        tzid="America/New_York",
                        exdate_texts=["20261101T060000Z"])
        self.assertIn("2026-11-01T01:00:00-04:00", got)
        self.assertEqual(len(got), 4)

    def test_ics_hourly_with_exdate(self):
        schedule = parse_ics(
            "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:x\n"
            "DTSTART;TZID=America/New_York:20260308T000000\n"
            "RRULE:FREQ=HOURLY;COUNT=4\n"
            "EXDATE;TZID=America/New_York:20260308T010000\n"
            "END:VEVENT\nEND:VCALENDAR")
        result = expand(schedule, limit=10)
        got = [item.start.isoformat() for item in result.occurrences]
        self.assertEqual(got, ["2026-03-08T00:00:00-05:00",
                               "2026-03-08T03:00:00-04:00",
                               "2026-03-08T04:00:00-04:00"])


class WhySubdaily(unittest.TestCase):
    def test_kept_with_instance(self):
        answer = ask("20261219T090000", "FREQ=HOURLY;INTERVAL=3;COUNT=4",
                     "2026-12-19T12:00")
        self.assertEqual(answer["status"], "accepted")
        self.assertEqual(answer["instance"], 2)

    def test_interval_skipped_period(self):
        answer = ask("20261219T090000", "FREQ=HOURLY;INTERVAL=3;COUNT=4",
                     "2026-12-19T10:00")
        self.assertEqual(answer["reason"], "INTERVAL")
        answer = ask("20261219T090000", "FREQ=SECONDLY;INTERVAL=7;COUNT=20",
                     "2026-12-19T09:00:08")
        self.assertEqual(answer["reason"], "INTERVAL")

    def test_limit_and_default_reasons(self):
        answer = ask("20261219T090000", "FREQ=HOURLY;BYHOUR=9,17;COUNT=4",
                     "2026-12-19T10:00")
        self.assertEqual(answer["reason"], "BYHOUR")
        answer = ask("20261219T093000", "FREQ=HOURLY;COUNT=4",
                     "2026-12-19T10:00")
        self.assertEqual(answer["reason"], "DTSTART_DEFAULT")
        answer = ask("20261219T090000", "FREQ=MINUTELY;BYMINUTE=0;COUNT=4",
                     "2026-12-19T09:30")
        self.assertEqual(answer["reason"], "BYMINUTE")

    def test_bysetpos_position(self):
        answer = ask("20261219T090000",
                     "FREQ=MINUTELY;BYSECOND=0,30;BYSETPOS=-1;COUNT=3",
                     "2026-12-19T09:01:00")
        self.assertEqual(answer["reason"], "BYSETPOS")
        self.assertEqual(answer["position"], 1)
        self.assertEqual(answer["period_candidates"], 2)

    def test_count_exhausted(self):
        answer = ask("20261219T090000", "FREQ=HOURLY;COUNT=2",
                     "2026-12-19T11:00")
        self.assertEqual(answer["reason"], "COUNT")

    def test_gap_and_ambiguous_second_occurrence(self):
        answer = ask("20260308T000000", "FREQ=HOURLY;COUNT=5",
                     "2026-03-08T02:00", tzid="America/New_York")
        self.assertEqual(answer["reason"], "DST_GAP")
        # 06:00 UTC is the second 01:00 in New York on November 1.
        answer = ask("20261101T000000", "FREQ=HOURLY;COUNT=5",
                     "2026-11-01T06:00:00Z", tzid="America/New_York")
        self.assertEqual(answer["status"], "rejected")
        self.assertEqual(answer["reason"], "DST_AMBIGUOUS")
        answer = ask("20261101T000000", "FREQ=HOURLY;COUNT=5",
                     "2026-11-01T01:00", tzid="America/New_York")
        self.assertEqual(answer["status"], "accepted")


class YearDay(unittest.TestCase):
    def test_yearly_first_and_last_day(self):
        got, _ = starts("20260101T090000", "FREQ=YEARLY;BYYEARDAY=1,-1;COUNT=4")
        self.assertEqual(got, ["2026-01-01T09:00:00", "2026-12-31T09:00:00",
                               "2027-01-01T09:00:00", "2027-12-31T09:00:00"])

    def test_day_60_moves_with_leap_year(self):
        got, _ = starts("20240101T090000", "FREQ=YEARLY;BYYEARDAY=60;COUNT=3")
        self.assertEqual(got, ["2024-02-29T09:00:00", "2025-03-01T09:00:00",
                               "2026-03-01T09:00:00"])

    def test_day_366_only_in_leap_years(self):
        got, _ = starts("20230101T090000", "FREQ=YEARLY;BYYEARDAY=366;COUNT=2")
        self.assertEqual(got, ["2024-12-31T09:00:00", "2028-12-31T09:00:00"])
        got, _ = starts("20230601T090000", "FREQ=YEARLY;BYYEARDAY=-366;COUNT=2")
        self.assertEqual(got, ["2024-01-01T09:00:00", "2028-01-01T09:00:00"])

    def test_yearday_intersects_bymonth_and_byday(self):
        # January has no day 60 of the year, in any year.
        got, result = starts("20260101T090000",
                             "FREQ=YEARLY;BYMONTH=1;BYYEARDAY=60;COUNT=1")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")
        # 2026 first and last days are Thursdays; 2027 both Fridays.
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYYEARDAY=1,-1;BYDAY=FR;COUNT=2")
        self.assertEqual(got, ["2027-01-01T09:00:00", "2027-12-31T09:00:00"])

    def test_yearday_with_date_dtstart_and_round_trip(self):
        got, _ = starts("20260101", "FREQ=YEARLY;BYYEARDAY=-1;COUNT=2")
        self.assertEqual(got, ["2026-12-31T00:00:00", "2027-12-31T00:00:00"])
        rule = parse_rrule("FREQ=YEARLY;BYYEARDAY=1,-1;COUNT=2")
        self.assertEqual(parse_rrule(rule.describe()).byyearday, (-1, 1))

    def test_yearday_rejected_where_rfc_forbids_it(self):
        for freq in ("DAILY", "WEEKLY", "MONTHLY"):
            with self.subTest(freq=freq):
                with self.assertRaises(RepriseError) as caught:
                    parse_rrule(f"FREQ={freq};BYYEARDAY=100")
                self.assertIn("BYYEARDAY", str(caught.exception))
        for value in ("0", "367", "-367"):
            with self.subTest(value=value):
                with self.assertRaises(RepriseError):
                    parse_rrule(f"FREQ=YEARLY;BYYEARDAY={value}")


class UnsupportedStillNamed(unittest.TestCase):
    def test_byweekno_and_byeaster_named(self):
        # Both are supported with YEARLY now (tests/test_weekno_easter.py);
        # other frequencies are still rejected by name.
        for rule in ("FREQ=MONTHLY;BYWEEKNO=20", "FREQ=WEEKLY;BYWEEKNO=-1",
                     "FREQ=DAILY;BYEASTER=0"):
            with self.subTest(rule=rule):
                with self.assertRaises(RepriseError) as caught:
                    parse_rrule(rule)
                self.assertIn("only YEARLY", str(caught.exception))

    def test_ordinal_byday_needs_monthly_or_yearly(self):
        for freq in ("HOURLY", "MINUTELY", "SECONDLY"):
            with self.subTest(freq=freq):
                with self.assertRaises(RepriseError) as caught:
                    parse_rrule(f"FREQ={freq};BYDAY=2TU")
                self.assertIn("BYDAY", str(caught.exception))

    def test_subdaily_needs_datetime_dtstart(self):
        with self.assertRaises(RepriseError) as caught:
            build_schedule("20261219", "FREQ=HOURLY;COUNT=3")
        self.assertIn("DATE-TIME", str(caught.exception))


class HostileSubdaily(unittest.TestCase):
    def test_huge_count_capped_by_limit(self):
        schedule = build_schedule("20261219T090000",
                                  "FREQ=SECONDLY;COUNT=1000000")
        result = expand(schedule, limit=10000, trace_limit=0)
        self.assertEqual(len(result.occurrences), 10000)
        self.assertTrue(result.truncated)
        self.assertEqual(result.end_reason, "limit")

    def test_sparse_secondly_pattern_jumps_not_steps(self):
        # One second a year: a stepping walk would need 31 million
        # periods per occurrence.
        got, result = starts(
            "20260601T000000",
            "FREQ=SECONDLY;BYMONTH=1;BYMONTHDAY=1;BYHOUR=0;BYMINUTE=0;"
            "BYSECOND=0;COUNT=2")
        self.assertEqual(got, ["2027-01-01T00:00:00", "2028-01-01T00:00:00"])
        self.assertEqual(result.end_reason, "count")

    def test_impossible_secondly_pattern_stops(self):
        got, result = starts("20260101T000000",
                             "FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")
        self.assertTrue(result.truncated)

    def test_limits_never_together_on_grid(self):
        # Each part is reachable alone, never together: visited
        # minutes are 08:00, 09:30, 11:00, and so on.
        got, result = starts(
            "20261219T080000",
            "FREQ=MINUTELY;INTERVAL=90;BYHOUR=9;BYMINUTE=0;COUNT=3")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")
        # INTERVAL=24 keeps the hour at 10 forever, never 9.
        got, result = starts("20261219T100000",
                             "FREQ=HOURLY;INTERVAL=24;BYHOUR=9;COUNT=3")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")

    def test_huge_interval_trace_capped(self):
        schedule = build_schedule("20261219T090000",
                                  "FREQ=SECONDLY;INTERVAL=100000;COUNT=3")
        result = expand(schedule, limit=10, trace_limit=50)
        self.assertEqual(len(result.occurrences), 3)
        self.assertLessEqual(len(result.trace), 50)
        self.assertTrue(result.trace_truncated)

    def test_far_next_secondly_is_bounded_and_honest(self):
        schedule = build_schedule("20261219T090000",
                                  "FREQ=SECONDLY;COUNT=1000000")
        with self.assertRaises(LimitError):
            next_after(schedule, datetime(2026, 12, 29, 9, 0, 0))

    def test_year_9999_boundary(self):
        got, result = starts("99991231T230000", "FREQ=HOURLY;COUNT=5")
        self.assertEqual(got, ["9999-12-31T23:00:00"])
        self.assertEqual(result.end_reason, "window_end")


class OracleSubdaily(unittest.TestCase):
    """Brute force second stepping, sharing no engine code."""

    def oracle(self, start, rule, hours, count):
        found = []
        moment = start
        end = start + timedelta(hours=hours)
        while moment < end and len(found) < count:
            if self.matches(start, rule, moment):
                found.append(moment)
            moment += timedelta(seconds=1)
        return found

    def matches(self, start, rule, moment):
        if rule.freq == "HOURLY":
            delta = moment.replace(minute=0, second=0) \
                - start.replace(minute=0, second=0)
            if (delta // timedelta(hours=1)) % rule.interval:
                return False
        elif rule.freq == "MINUTELY":
            delta = moment.replace(second=0) - start.replace(second=0)
            if (delta // timedelta(minutes=1)) % rule.interval:
                return False
        else:
            if ((moment - start) // timedelta(seconds=1)) % rule.interval:
                return False
        if rule.bymonth and moment.month not in rule.bymonth:
            return False
        if rule.byyearday:
            ordinal = moment.timetuple().tm_yday
            days = 366 if calendar.isleap(moment.year) else 365
            wanted = {v if v > 0 else days + v + 1 for v in rule.byyearday}
            if ordinal not in wanted:
                return False
        if rule.bymonthday:
            dim = calendar.monthrange(moment.year, moment.month)[1]
            wanted = {v if v > 0 else dim + v + 1 for v in rule.bymonthday}
            if moment.day not in wanted:
                return False
        if rule.byday and moment.weekday() not in {
                item.weekday for item in rule.byday}:
            return False
        if rule.byhour and moment.hour not in rule.byhour:
            return False
        if rule.freq == "HOURLY":
            if moment.minute not in (rule.byminute or (start.minute,)):
                return False
            if moment.second not in (rule.bysecond or (start.second,)):
                return False
        elif rule.freq == "MINUTELY":
            if rule.byminute and moment.minute not in rule.byminute:
                return False
            if moment.second not in (rule.bysecond or (start.second,)):
                return False
        else:
            if rule.byminute and moment.minute not in rule.byminute:
                return False
            if rule.bysecond and moment.second not in rule.bysecond:
                return False
        return True

    def test_against_oracle(self):
        cases = [
            ("2026-01-15T08:20:10",
             "FREQ=HOURLY;INTERVAL=3;BYHOUR=8,11,14,17;BYMINUTE=20,50;"
             "COUNT=8", 30),
            ("2026-01-15T08:20:10",
             "FREQ=MINUTELY;INTERVAL=7;BYSECOND=10,40;COUNT=10", 4),
            ("2026-01-15T08:20:10",
             "FREQ=SECONDLY;INTERVAL=90;BYMINUTE=20,21,22;COUNT=8", 6),
            ("2026-01-15T08:20:10",
             "FREQ=HOURLY;BYDAY=TH,FR;BYMONTHDAY=15,16;BYHOUR=8,9;"
             "COUNT=4", 50),
            ("2026-12-31T22:00:00",
             "FREQ=MINUTELY;INTERVAL=45;BYYEARDAY=1;COUNT=4", 30),
        ]
        for dtstart, rule_text, hours in cases:
            with self.subTest(rule=rule_text):
                start = datetime.fromisoformat(dtstart)
                rule = parse_rrule(rule_text)
                expected = self.oracle(start, rule, hours, rule.count)
                self.assertEqual(len(expected), rule.count)
                schedule = build_schedule(
                    dtstart.replace("-", "").replace(":", ""), rule_text)
                result = expand(schedule, limit=rule.count, trace_limit=0)
                self.assertEqual(
                    [item.start for item in result.occurrences], expected)


if __name__ == "__main__":
    unittest.main()
