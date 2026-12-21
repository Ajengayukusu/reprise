"""BYWEEKNO (RFC 5545) and BYEASTER (declared extension), plus the
plain human explanation sentences.

Expected dates are independently known calendar facts, not engine
output: ISO week numbers from the ISO 8601 calendar (2026 and 2032
have 53 weeks, 2025 and 2027 have 52), the RFC 5545 worked example
for week 20, and published Western Easter Sundays (31 March 2024,
20 April 2025, 5 April 2026, 28 March 2027, 16 April 2028,
23 April 2000, 25 April 2038)."""

import unittest
from datetime import datetime

from reprise.engine import (easter_sunday, expand,
                            explain_candidate, next_after)
from reprise.errors import RepriseError
from reprise.parser import build_schedule, parse_rrule


def starts(dtstart, rrule, tzid=None, limit=20):
    result = expand(build_schedule(dtstart, rrule, tzid=tzid), limit=limit)
    return [item.start.date().isoformat() for item in result.occurrences], result


class ByWeekNo(unittest.TestCase):
    def test_rfc_example_monday_in_week_20(self):
        got, _ = starts("19970512T090000",
                        "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3")
        self.assertEqual(got, ["1997-05-12", "1998-05-11", "1999-05-17"])

    def test_week_one_spills_into_previous_december(self):
        # ISO week 1 of 2025 starts Monday 30 December 2024, and of
        # 2026 on Monday 29 December 2025.
        got, _ = starts("20240101T090000",
                        "FREQ=YEARLY;BYWEEKNO=1;BYDAY=MO;COUNT=3")
        self.assertEqual(got, ["2024-01-01", "2024-12-30", "2025-12-29"])

    def test_last_week_negative_and_53_week_years(self):
        # 2026 has 53 ISO weeks ending Sunday 3 January 2027; 2027
        # has 52 ending Sunday 2 January 2028.
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYWEEKNO=-1;BYDAY=SU;COUNT=3")
        self.assertEqual(got, ["2027-01-03", "2028-01-02", "2028-12-31"])

    def test_week_53_only_in_53_week_years(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYWEEKNO=53;BYDAY=MO;COUNT=2")
        self.assertEqual(got, ["2026-12-28", "2032-12-27"])

    def test_whole_week_without_byday(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYWEEKNO=1;COUNT=7")
        # Days of week 1 before DTSTART are not generated.
        self.assertEqual(got[:4], ["2026-01-01", "2026-01-02",
                                   "2026-01-03", "2026-01-04"])
        self.assertEqual(got[-1], "2027-01-06")
        self.assertEqual(len(got), 7)

    def test_interval_and_until_and_bymonth_filter(self):
        got, _ = starts("19970512T090000",
                        "FREQ=YEARLY;INTERVAL=2;BYWEEKNO=20;BYDAY=MO;COUNT=3")
        self.assertEqual(got, ["1997-05-12", "1999-05-17", "2001-05-14"])
        got, result = starts(
            "19970512T090000",
            "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;UNTIL=19990517T090000")
        self.assertEqual(got, ["1997-05-12", "1998-05-11", "1999-05-17"])
        self.assertEqual(result.end_reason, "until")

    def test_wkst_sunday_week_numbering(self):
        # With a Sunday week start, the week containing 1 January
        # 2026 starts 28 December 2025 but holds only three days of
        # 2026, so week 1 of 2026 starts Sunday 4 January 2026. For
        # 2027 it starts Sunday 3 January 2027.
        got, _ = starts("20251201T090000",
                        "FREQ=YEARLY;BYWEEKNO=1;BYDAY=SU;WKST=SU;COUNT=2")
        self.assertEqual(got, ["2026-01-04", "2027-01-03"])

    def test_bysetpos_inside_week_year(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYWEEKNO=1;BYDAY=MO,TU,WE,TH,FR;"
                        "BYSETPOS=-1;COUNT=2")
        self.assertEqual(got, ["2026-01-02", "2027-01-08"])

    def test_parser_restrictions_named(self):
        for rule, part in [
                ("FREQ=MONTHLY;BYWEEKNO=20", "BYWEEKNO"),
                ("FREQ=DAILY;BYWEEKNO=20", "BYWEEKNO"),
                ("FREQ=YEARLY;BYWEEKNO=0", "BYWEEKNO"),
                ("FREQ=YEARLY;BYWEEKNO=54", "BYWEEKNO"),
                ("FREQ=YEARLY;BYWEEKNO=-54", "BYWEEKNO"),
                ("FREQ=YEARLY;BYWEEKNO=20;BYDAY=2TU", "BYDAY")]:
            with self.subTest(rule=rule):
                with self.assertRaises(RepriseError) as caught:
                    parse_rrule(rule)
                self.assertIn(part, str(caught.exception))

    def test_describe_round_trip(self):
        rule = parse_rrule("FREQ=YEARLY;BYWEEKNO=20,-1;BYDAY=MO;COUNT=3")
        self.assertEqual(parse_rrule(rule.describe()).byweekno, (-1, 20))

    def test_why_and_trace_name_the_week(self):
        schedule = build_schedule("19970512T090000",
                                  "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3")
        kept = explain_candidate(schedule, datetime(1998, 5, 11, 9))
        self.assertEqual(kept["status"], "accepted")
        self.assertIn("week 20", kept["explanation"])
        dropped = explain_candidate(schedule, datetime(1998, 5, 18, 9))
        self.assertEqual(dropped["reason"], "BYWEEKNO")
        self.assertIn("week 21", dropped["explanation"])
        result = expand(schedule, limit=3, trace_limit=800)
        reasons = {entry.reason for entry in result.trace}
        self.assertIn("BYWEEKNO", reasons)


class ByEaster(unittest.TestCase):
    def test_computus_known_easters(self):
        known = {2000: "2000-04-23", 2024: "2024-03-31",
                 2025: "2025-04-20", 2026: "2026-04-05",
                 2027: "2027-03-28", 2028: "2028-04-16",
                 2038: "2038-04-25"}
        for year, iso in known.items():
            with self.subTest(year=year):
                self.assertEqual(easter_sunday(year).isoformat(), iso)
                self.assertEqual(easter_sunday(year).weekday(), 6)

    def test_easter_sunday_series(self):
        got, _ = starts("20260101T090000", "FREQ=YEARLY;BYEASTER=0;COUNT=3")
        self.assertEqual(got, ["2026-04-05", "2027-03-28", "2028-04-16"])

    def test_good_friday_and_easter_monday(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYEASTER=-2,1;COUNT=4")
        self.assertEqual(got, ["2026-04-03", "2026-04-06",
                               "2027-03-26", "2027-03-29"])

    def test_ash_wednesday_and_pentecost(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYEASTER=-46,49;COUNT=2")
        self.assertEqual(got, ["2026-02-18", "2026-05-24"])

    def test_interval_until_and_byday_filter(self):
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;INTERVAL=2;BYEASTER=0;COUNT=3")
        self.assertEqual(got, ["2026-04-05", "2028-04-16", "2030-04-21"])
        got, _ = starts("20260101T090000",
                        "FREQ=YEARLY;BYEASTER=0;BYDAY=SU;COUNT=2")
        self.assertEqual(got, ["2026-04-05", "2027-03-28"])
        got, result = starts(
            "20260101T090000",
            "FREQ=YEARLY;BYEASTER=0;UNTIL=20270328T090000")
        self.assertEqual(got, ["2026-04-05", "2027-03-28"])
        self.assertEqual(result.end_reason, "until")

    def test_impossible_combination_stops_honestly(self):
        # Easter Sunday is never a Monday.
        got, result = starts("20260101T090000",
                             "FREQ=YEARLY;BYEASTER=0;BYDAY=MO;COUNT=2")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "no_occurrence")

    def test_parser_restrictions_named(self):
        for rule in ("FREQ=DAILY;BYEASTER=0", "FREQ=MONTHLY;BYEASTER=1",
                     "FREQ=YEARLY;BYEASTER=367", "FREQ=YEARLY;BYEASTER=-367"):
            with self.subTest(rule=rule):
                with self.assertRaises(RepriseError) as caught:
                    parse_rrule(rule)
                self.assertIn("BYEASTER", str(caught.exception))

    def test_calendar_edges_do_not_scan_forever(self):
        got, result = starts("99990101T090000",
                             "FREQ=YEARLY;BYEASTER=366;COUNT=2")
        self.assertEqual(got, [])
        self.assertEqual(result.end_reason, "window_end")

    def test_same_instant_from_two_easter_years_kept_once(self):
        # Easter 2026 is 5 April and Easter 2027 is 28 March, 357
        # days apart, so BYEASTER=178 from 2026 and BYEASTER=-179
        # from 2027 name the same day, 30 September 2026. The
        # instant is generated by two yearly periods and must be
        # kept once, without consuming COUNT twice. Found by
        # tools/mutation_check.py: removing the duplicate guard
        # survived the suite until this test pinned it down.
        got, result = starts(
            "20260101T090000",
            "FREQ=YEARLY;BYEASTER=-179,178;COUNT=4", limit=10)
        self.assertEqual(got, ["2026-09-30", "2027-09-22",
                               "2027-10-20", "2028-10-11"])
        self.assertEqual(result.generated, 4)
        self.assertEqual(len(got), len(set(got)))
        # The duplicate arrives before the `after` moment here; it
        # must not count toward COUNT twice, or next and why lose
        # the real fourth instance.
        schedule = build_schedule(
            "20260101T090000",
            "FREQ=YEARLY;BYEASTER=-179,178;COUNT=4")
        found = next_after(schedule, datetime(2027, 10, 20, 9, 0))
        self.assertEqual(found.start, datetime(2028, 10, 11, 9, 0))
        answer = explain_candidate(schedule,
                                   datetime(2028, 10, 11, 9, 0))
        self.assertEqual(answer["status"], "accepted")
        self.assertEqual(answer["instance"], 4)

    def test_describe_round_trip(self):
        rule = parse_rrule("FREQ=YEARLY;BYEASTER=-2,0,1;COUNT=3")
        self.assertEqual(parse_rrule(rule.describe()).byeaster, (-2, 0, 1))

    def test_why_and_trace_name_easter(self):
        schedule = build_schedule("20260101T090000",
                                  "FREQ=YEARLY;BYEASTER=-2,0;COUNT=4")
        kept = explain_candidate(schedule, datetime(2026, 4, 3, 9))
        self.assertEqual(kept["status"], "accepted")
        self.assertIn("2 days before Easter Sunday", kept["explanation"])
        dropped = explain_candidate(schedule, datetime(2026, 4, 4, 9))
        self.assertEqual(dropped["reason"], "BYEASTER")
        self.assertIn("Easter Sunday", dropped["explanation"])
        result = expand(schedule, limit=4, trace_limit=100)
        self.assertIn("BYEASTER", {entry.reason for entry in result.trace})


class HumanExplanation(unittest.TestCase):
    def test_last_friday_sentence(self):
        schedule = build_schedule("2026-01-30T09:00",
                                  "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6")
        answer = explain_candidate(schedule, datetime(2026, 2, 20, 9))
        self.assertEqual(
            answer["explanation"],
            "20 February 2026 is dropped because the rule asks for "
            "the last Friday of the month, and 20 February 2026 is "
            "the third Friday of February.")

        # YEARLY with no BYMONTH counts ordinals within the year.
        schedule = build_schedule("2026-01-01T09:00",
                                  "FREQ=YEARLY;BYDAY=-1FR;COUNT=2")
        answer = explain_candidate(schedule, datetime(2026, 1, 30, 9))
        self.assertEqual(
            answer["explanation"],
            "30 January 2026 is dropped because the rule asks for "
            "the last Friday of the year, and 30 January 2026 is "
            "the fifth Friday of 2026.")
        twentieth = build_schedule("1997-01-01T09:00",
                                   "FREQ=YEARLY;BYDAY=20MO;COUNT=3")
        answer = explain_candidate(twentieth, datetime(1997, 5, 12, 9))
        self.assertIn("the 20th Monday of the year",
                      answer["explanation"])
        self.assertIn("the 19th Monday of 1997",
                      answer["explanation"])
        # With BYMONTH the scope is the month again.
        monthly_scope = build_schedule(
            "2026-01-01T09:00",
            "FREQ=YEARLY;BYMONTH=1;BYDAY=-1FR;COUNT=2")
        answer = explain_candidate(monthly_scope,
                                   datetime(2026, 1, 23, 9))
        self.assertIn("the last Friday of the month",
                      answer["explanation"])

    def test_kept_count_and_exdate_sentences(self):
        schedule = build_schedule("2026-01-30T09:00",
                                  "FREQ=MONTHLY;BYDAY=-1FR;COUNT=1")
        kept = explain_candidate(schedule, datetime(2026, 1, 30, 9))
        self.assertIn("is kept because", kept["explanation"])
        after = explain_candidate(schedule, datetime(2026, 2, 27, 9))
        self.assertEqual(after["reason"], "COUNT")
        self.assertIn("already produced its 1 occurrences",
                      after["explanation"])

    def test_trace_entries_carry_explanation(self):
        result = expand(build_schedule(
            "2026-01-30T09:00", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=2"),
            limit=2, trace_limit=100)
        self.assertTrue(result.trace)
        count_rows = [entry for entry in result.trace
                      if entry.reason == "COUNT"]
        self.assertEqual(len(count_rows), 1)
        self.assertEqual(count_rows[0].status, "accepted")
        self.assertIn("completes the series",
                      count_rows[0].explanation)
        self.assertNotIn("already produced",
                         count_rows[0].explanation)
        for entry in result.trace:
            self.assertTrue(entry.explanation)
            self.assertNotIn("\u2014", entry.explanation)
            self.assertEqual(entry.to_dict()["explanation"],
                             entry.explanation)


if __name__ == "__main__":
    unittest.main()
