"""Hostile input: empty, malformed, huge, and ambiguous values must fail
loudly with the offending part named, or be bounded. No tracebacks, no
hangs, no silent guesses."""

import random
import string
import unittest

from reprise import build_schedule, expand, parse_ics, parse_rrule
from reprise.errors import RepriseError


class HostileRules(unittest.TestCase):
    def assert_rejected(self, rrule, needle):
        with self.assertRaises(RepriseError) as caught:
            parse_rrule(rrule)
        self.assertIn(needle, str(caught.exception))

    def test_empty_and_blank(self):
        self.assert_rejected("", "empty")
        self.assert_rejected("   ", "empty")
        self.assert_rejected(";", "empty rule part")
        self.assert_rejected("FREQ=DAILY;", "empty rule part")

    def test_missing_freq(self):
        self.assert_rejected("COUNT=3", "FREQ")

    def test_unknown_freq_and_part(self):
        self.assert_rejected("FREQ=FORTNIGHTLY", "FREQ")
        self.assert_rejected("FREQ=DAILY;BYMAGIC=1", "BYMAGIC")

    def test_unsupported_named_not_ignored(self):
        self.assert_rejected("FREQ=DAILY;BYEASTER=0", "BYEASTER")
        self.assert_rejected("FREQ=MONTHLY;BYWEEKNO=20", "BYWEEKNO")
        self.assert_rejected("FREQ=DAILY;BYYEARDAY=100", "BYYEARDAY")
        self.assert_rejected("FREQ=WEEKLY;BYDAY=2TU", "ordinal BYDAY")

    def test_duplicate_part_and_value(self):
        self.assert_rejected("FREQ=DAILY;FREQ=WEEKLY", "duplicate")
        # Duplicate BY values are a set in RFC 5545, deduplicated.
        self.assertEqual(parse_rrule("FREQ=DAILY;BYMONTH=1,1").bymonth, (1,))

    def test_count_and_until_together(self):
        self.assert_rejected(
            "FREQ=DAILY;COUNT=3;UNTIL=20261231T000000", "must not both")

    def test_out_of_range_values(self):
        cases = [
            ("FREQ=DAILY;INTERVAL=0", "INTERVAL"),
            ("FREQ=DAILY;INTERVAL=-2", "INTERVAL"),
            ("FREQ=MONTHLY;BYMONTH=13", "BYMONTH"),
            ("FREQ=MONTHLY;BYMONTHDAY=0", "BYMONTHDAY"),
            ("FREQ=MONTHLY;BYMONTHDAY=32", "BYMONTHDAY"),
            ("FREQ=MONTHLY;BYDAY=0FR", "BYDAY"),
            ("FREQ=MONTHLY;BYDAY=54FR", "BYDAY"),
            ("FREQ=MONTHLY;BYDAY=XX", "BYDAY"),
            ("FREQ=MONTHLY;BYSETPOS=0", "BYSETPOS"),
            ("FREQ=DAILY;BYHOUR=24", "BYHOUR"),
            ("FREQ=DAILY;BYMINUTE=60", "BYMINUTE"),
            ("FREQ=DAILY;BYSECOND=60", "BYSECOND"),
            ("FREQ=WEEKLY;WKST=XX", "WKST"),
        ]
        for rrule, needle in cases:
            with self.subTest(rrule=rrule):
                self.assert_rejected(rrule, needle)

    def test_huge_values_bounded(self):
        self.assert_rejected("FREQ=DAILY;COUNT=999999999", "COUNT")
        self.assert_rejected("FREQ=DAILY;INTERVAL=999999999", "INTERVAL")
        self.assert_rejected("FREQ=DAILY;" + "BYMONTH=1;" * 2000, "RRULE")

    def test_huge_count_expansion_is_capped_by_limit(self):
        schedule = build_schedule("20261219T090000",
                                  "FREQ=DAILY;COUNT=1000000")
        result = expand(schedule, limit=10)
        self.assertEqual(len(result.occurrences), 10)
        self.assertTrue(result.truncated)

    def test_open_ended_rule_is_capped(self):
        schedule = build_schedule("20261219T090000", "FREQ=DAILY")
        result = expand(schedule, limit=5)
        self.assertEqual(len(result.occurrences), 5)
        self.assertTrue(result.truncated)

    def test_impossible_rule_terminates(self):
        # February 30 never happens; the walk must end, not hang.
        schedule = build_schedule(
            "20260101T090000", "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3")
        result = expand(schedule, limit=10, trace_limit=10)
        self.assertEqual(result.occurrences, [])
        self.assertTrue(result.truncated)

    def test_case_insensitive_and_whitespace(self):
        rule = parse_rrule(" freq = monthly ; byday = -1fr ; count = 2 ")
        self.assertEqual(rule.freq, "MONTHLY")
        self.assertEqual(rule.describe(), "FREQ=MONTHLY;COUNT=2;BYDAY=-1FR")

    def test_round_trip_describe(self):
        text = ("FREQ=WEEKLY;INTERVAL=2;COUNT=8;BYDAY=TU,TH;WKST=SU")
        self.assertEqual(parse_rrule(text).describe(), text)


class HostileSchedules(unittest.TestCase):
    def assert_schedule_rejected(self, needle, *args, **kwargs):
        with self.assertRaises(RepriseError) as caught:
            build_schedule(*args, **kwargs)
        self.assertIn(needle, str(caught.exception))

    def test_impossible_dates(self):
        self.assert_schedule_rejected(
            "impossible", "20260230T090000", "FREQ=DAILY;COUNT=1")
        self.assert_schedule_rejected(
            "impossible", "20261301T090000", "FREQ=DAILY;COUNT=1")
        self.assert_schedule_rejected(
            "23:59:59", "20261219T250000", "FREQ=DAILY;COUNT=1")

    def test_ambiguous_slash_date_refused(self):
        self.assert_schedule_rejected(
            "ambiguous", "12/19/2026", "FREQ=DAILY;COUNT=1")

    def test_unknown_zone_named(self):
        self.assert_schedule_rejected(
            "unknown time zone", "20261219T090000", "FREQ=DAILY;COUNT=1",
            tzid="Mars/Olympus")

    def test_until_type_mismatch(self):
        self.assert_schedule_rejected(
            "UNTIL", "20261219T090000", "FREQ=DAILY;UNTIL=20261231",
            tzid="Asia/Jakarta")
        self.assert_schedule_rejected(
            "UNTIL", "20261219", "FREQ=DAILY;UNTIL=20261231T000000")
        # UNTIL before DTSTART is an empty set, not an error.
        empty = build_schedule("20261219T090000",
                               "FREQ=DAILY;UNTIL=20261201T090000")
        self.assertEqual(expand(empty, limit=5).occurrences, [])
        # COUNT is positive in RFC 5545; zero is rejected by name.
        with self.assertRaises(RepriseError) as caught:
            build_schedule("20261219T090000", "FREQ=DAILY;COUNT=0")
        self.assertEqual(caught.exception.part, "COUNT")

    def test_byhour_needs_datetime_start(self):
        self.assert_schedule_rejected(
            "BYHOUR", "20261219", "FREQ=DAILY;BYHOUR=9;COUNT=2")

    def test_tzid_with_offset_refused(self):
        self.assert_schedule_rejected(
            "TZID", "2026-12-19T09:00:00+07:00", "FREQ=DAILY;COUNT=1",
            tzid="Asia/Jakarta")


class HostileIcs(unittest.TestCase):
    def test_empty_and_no_event(self):
        for text in ("", "BEGIN:VCALENDAR\nEND:VCALENDAR"):
            with self.assertRaises(RepriseError):
                parse_ics(text)

    def test_two_events_refused_by_name_in_single_entry_point(self):
        # parse_ics is the exactly-one entry point; multi-event
        # files expand per event through parse_ics_events and the
        # expand command, never silently merged into one schedule.
        event = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
                 "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT\n")
        with self.assertRaises(RepriseError) as caught:
            parse_ics(event + event)
        self.assertIn("parse_ics_events", str(caught.exception))

    def test_folded_lines_and_params(self):
        text = (
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Weekly sync\n"
            "DTSTART;TZID=Asia/Jakarta:20261219T090000\n"
            "RRULE:FREQ=WEEKLY;COUNT=2;\n BYDAY=SA\n"
            "EXDATE;TZID=Asia/Jakarta:20261226T090000\n"
            "END:VEVENT\nEND:VCALENDAR\n"
        )
        schedule = parse_ics(text)
        result = expand(schedule)
        self.assertEqual(len(result.occurrences), 1)
        self.assertEqual(result.occurrences[0].start.day, 19)
        # A Google or Outlook VTIMEZONE block, nested STANDARD and
        # DAYLIGHT included, is skipped whole, not rejected.
        with_vtimezone = (
            "BEGIN:VCALENDAR\nBEGIN:VTIMEZONE\n"
            "TZID:America/New_York\nBEGIN:DAYLIGHT\n"
            "TZOFFSETFROM:-0500\nTZOFFSETTO:-0400\nTZNAME:EDT\n"
            "DTSTART:19700308T020000\n"
            "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU\nEND:DAYLIGHT\n"
            "BEGIN:STANDARD\nTZOFFSETFROM:-0400\n"
            "TZOFFSETTO:-0500\nTZNAME:EST\n"
            "DTSTART:19701101T020000\n"
            "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU\n"
            "END:STANDARD\nEND:VTIMEZONE\nBEGIN:VEVENT\n"
            "DTSTART;TZID=America/New_York:20260306T023000\n"
            "RRULE:FREQ=DAILY;COUNT=4\nEND:VEVENT\n"
            "END:VCALENDAR\n")
        zoned = expand(parse_ics(with_vtimezone))
        self.assertEqual(
            [item.start.isoformat() for item in zoned.occurrences],
            ["2026-03-06T02:30:00-05:00",
             "2026-03-07T02:30:00-05:00",
             "2026-03-09T02:30:00-04:00",
             "2026-03-10T02:30:00-04:00"])


class ParserFuzzer(unittest.TestCase):
    def test_random_garbage_never_crashes(self):
        rng = random.Random(20261219)
        alphabet = string.printable
        for _ in range(3000):
            text = "".join(rng.choice(alphabet)
                           for _ in range(rng.randint(0, 60)))
            try:
                parse_rrule(text)
            except RepriseError:
                pass
            # Any other exception type fails this test by escaping.

    def test_mutated_valid_rules_never_crash(self):
        rng = random.Random(42)
        base = "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6;INTERVAL=2"
        for _ in range(3000):
            chars = list(base)
            for _ in range(rng.randint(1, 4)):
                pos = rng.randrange(len(chars))
                chars[pos] = rng.choice(string.ascii_letters + "=;,-0123456789")
            try:
                rule = parse_rrule("".join(chars))
                schedule = build_schedule("20260130T090000",
                                          rule.describe())
                expand(schedule, limit=20, trace_limit=20)
            except RepriseError:
                pass


class ReviewRegressions(unittest.TestCase):
    def test_bysetpos_needs_another_by_part(self):
        with self.assertRaises(RepriseError) as caught:
            parse_rrule("FREQ=MONTHLY;BYSETPOS=-1")
        self.assertIn("BYSETPOS", str(caught.exception))

    def test_until_offset_must_be_utc(self):
        with self.assertRaises(RepriseError) as caught:
            build_schedule(
                "20261219T090000", "FREQ=DAILY;UNTIL=20261231T090000+07:00",
                tzid="Asia/Jakarta")
        self.assertIn("UNTIL", str(caught.exception))

    def test_exdate_in_utc_matches_zoned_occurrence(self):
        schedule = build_schedule(
            "20261219T090000", "FREQ=DAILY;COUNT=3", tzid="Asia/Jakarta",
            exdate_texts=["20261220T020000Z"])
        days = [item.start.day for item in expand(schedule).occurrences]
        self.assertEqual(days, [19, 21])

    def test_next_after_decades_into_open_series(self):
        from datetime import datetime

        from reprise import next_after

        schedule = build_schedule("20261219T090000", "FREQ=DAILY")
        found = next_after(schedule, datetime(2060, 1, 1))
        self.assertEqual(found.start, datetime(2060, 1, 1, 9, 0))

    def test_limit_not_starved_by_exdate(self):
        schedule = build_schedule(
            "20261219T090000", "FREQ=DAILY;COUNT=6",
            exdate_texts=["20261219T090000", "20261220T090000"])
        days = [item.start.day
                for item in expand(schedule, limit=2).occurrences]
        self.assertEqual(days, [21, 22])


if __name__ == "__main__":
    unittest.main()
