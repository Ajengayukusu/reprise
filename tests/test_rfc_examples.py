"""Worked examples from RFC 5545 section 3.8.5.3, plus calendar edges.

Expected lists are written out by hand from the RFC and from a calendar,
never copied from the program output.
"""

import unittest

from reprise import build_schedule, expand


def dates(dtstart, rrule, tzid="America/New_York", **kwargs):
    schedule = build_schedule(dtstart, rrule, tzid=tzid, **kwargs)
    return [item.start.date().isoformat()
            for item in expand(schedule, limit=500).occurrences]


class RfcExamples(unittest.TestCase):
    def test_daily_for_10_occurrences(self):
        self.assertEqual(
            dates("19970902T090000", "FREQ=DAILY;COUNT=10"),
            [f"1997-09-{day:02d}" for day in range(2, 12)],
        )

    def test_daily_until_christmas_eve_utc(self):
        result = dates("19970902T090000",
                       "FREQ=DAILY;UNTIL=19971224T000000Z")
        self.assertEqual(len(result), 113)
        self.assertEqual(result[0], "1997-09-02")
        self.assertEqual(result[-1], "1997-12-23")

    def test_weekly_for_10_occurrences(self):
        self.assertEqual(
            dates("19970902T090000", "FREQ=WEEKLY;COUNT=10"),
            ["1997-09-02", "1997-09-09", "1997-09-16", "1997-09-23",
             "1997-09-30", "1997-10-07", "1997-10-14", "1997-10-21",
             "1997-10-28", "1997-11-04"],
        )

    def test_every_other_week_until(self):
        self.assertEqual(
            dates("19970902T090000",
                  "FREQ=WEEKLY;INTERVAL=2;WKST=SU;"
                  "UNTIL=19971224T000000Z"),
            ["1997-09-02", "1997-09-16", "1997-09-30", "1997-10-14",
             "1997-10-28", "1997-11-11", "1997-11-25", "1997-12-09",
             "1997-12-23"],
        )

    def test_weekly_tuesday_thursday_eight(self):
        self.assertEqual(
            dates("19970902T090000",
                  "FREQ=WEEKLY;INTERVAL=2;COUNT=8;WKST=SU;BYDAY=TU,TH"),
            ["1997-09-02", "1997-09-04", "1997-09-16", "1997-09-18",
             "1997-09-30", "1997-10-02", "1997-10-14", "1997-10-16"],
        )

    def test_monthly_first_friday_10(self):
        # DTSTART Sep 2 does not match, so the set starts Sep 5, exactly
        # as the RFC example lists it.
        self.assertEqual(
            dates("19970902T090000", "FREQ=MONTHLY;COUNT=10;BYDAY=1FR"),
            ["1997-09-05", "1997-10-03", "1997-11-07", "1997-12-05",
             "1998-01-02", "1998-02-06", "1998-03-06", "1998-04-03",
             "1998-05-01", "1998-06-05"],
        )

    def test_monthly_last_friday(self):
        self.assertEqual(
            dates("20260130T090000", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
                  tzid="Asia/Jakarta"),
            ["2026-01-30", "2026-02-27", "2026-03-27", "2026-04-24",
             "2026-05-29", "2026-06-26"],
        )

    def test_monthly_bysetpos_last_weekday(self):
        self.assertEqual(
            dates("20260101T090000",
                  "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=4",
                  tzid=None),
            ["2026-01-30", "2026-02-27", "2026-03-31", "2026-04-30"],
        )

    def test_monthly_bysetpos_first_and_last(self):
        self.assertEqual(
            dates("20260101T090000",
                  "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1,-1;"
                  "COUNT=4", tzid=None),
            ["2026-01-01", "2026-01-30", "2026-02-02", "2026-02-27"],
        )

    def test_friday_the_thirteenth(self):
        self.assertEqual(
            dates("20260101T120000",
                  "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=4",
                  tzid=None),
            ["2026-02-13", "2026-03-13", "2026-11-13", "2027-08-13"],
        )

    def test_yearly_byday_ordinal_in_year(self):
        # 20th Monday of 2026 is May 18; counted by hand from Jan 5.
        self.assertEqual(
            dates("20260101T090000", "FREQ=YEARLY;BYDAY=20MO;COUNT=2",
                  tzid=None),
            ["2026-05-18", "2027-05-17"],
        )

    def test_yearly_bymonth_and_byday(self):
        # First Monday of January and July.
        self.assertEqual(
            dates("20260105T090000",
                  "FREQ=YEARLY;BYMONTH=1,7;BYDAY=1MO;COUNT=4", tzid=None),
            ["2026-01-05", "2026-07-06", "2027-01-04", "2027-07-05"],
        )

    def test_leap_day_yearly_skips_common_years(self):
        self.assertEqual(
            dates("20240229T080000", "FREQ=YEARLY;COUNT=3", tzid=None),
            ["2024-02-29", "2028-02-29", "2032-02-29"],
        )

    def test_month_end_31_skips_short_months(self):
        self.assertEqual(
            dates("20260131T090000", "FREQ=MONTHLY;COUNT=5", tzid=None),
            ["2026-01-31", "2026-03-31", "2026-05-31", "2026-07-31",
             "2026-08-31"],
        )

    def test_bymonthday_negative_last_day(self):
        self.assertEqual(
            dates("20260131T090000",
                  "FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=5", tzid=None),
            ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30",
             "2026-05-31"],
        )

    def test_daily_byday_weekdays_only(self):
        # 2026-12-19 is a Saturday, so weekdays start Monday Dec 21.
        self.assertEqual(
            dates("20261219T090000",
                  "FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR;COUNT=4", tzid=None),
            ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"],
        )

    def test_byhour_expands_within_day(self):
        schedule = build_schedule(
            "20261219T090000", "FREQ=DAILY;BYHOUR=9,17;COUNT=4")
        result = expand(schedule)
        self.assertEqual(
            [item.start.strftime("%d %H:%M") for item in result.occurrences],
            ["19 09:00", "19 17:00", "20 09:00", "20 17:00"],
        )

    def test_until_is_inclusive(self):
        self.assertEqual(
            dates("20261219T090000",
                  "FREQ=DAILY;UNTIL=20261221T090000", tzid=None),
            ["2026-12-19", "2026-12-20", "2026-12-21"],
        )

    def test_date_only_until_includes_whole_day(self):
        self.assertEqual(
            dates("20261219", "FREQ=DAILY;UNTIL=20261221", tzid=None),
            ["2026-12-19", "2026-12-20", "2026-12-21"],
        )

    def test_exdate_removes_and_count_is_not_replaced(self):
        result = dates(
            "20261219T090000", "FREQ=DAILY;COUNT=4", tzid=None,
            exdate_texts=["20261220T090000"])
        self.assertEqual(result,
                         ["2026-12-19", "2026-12-21", "2026-12-22"])

    def test_rdate_adds_and_deduplicates(self):
        result = dates(
            "20261219T090000", "FREQ=DAILY;COUNT=2", tzid=None,
            rdate_texts=["20261225T090000", "20261219T090000"])
        self.assertEqual(result,
                         ["2026-12-19", "2026-12-20", "2026-12-25"])

    def test_exdate_wins_over_rdate(self):
        result = dates(
            "20261219T090000", "FREQ=DAILY;COUNT=2", tzid=None,
            exdate_texts=["20261225T090000"],
            rdate_texts=["20261225T090000"])
        self.assertEqual(result, ["2026-12-19", "2026-12-20"])

    def test_trace_names_the_deciding_part(self):
        schedule = build_schedule(
            "20260101T120000", "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=1")
        result = expand(schedule, trace_limit=100)
        reasons = {entry.reason for entry in result.trace}
        self.assertIn("BYMONTHDAY", reasons)
        self.assertIn("BYDAY", reasons)
        accepted = [e for e in result.trace if e.status == "accepted"]
        self.assertEqual(accepted[0].candidate, "2026-02-13T12:00:00")


if __name__ == "__main__":
    unittest.main()
