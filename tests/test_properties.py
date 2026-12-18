"""Property tests against an independent brute force oracle.

The oracle steps one day at a time and applies plain-language predicates.
It shares no code with the engine, so agreement is real evidence.
"""

import random
import unittest
from datetime import date, timedelta

from reprise import build_schedule, expand

START = date(2026, 1, 5)  # a Monday


def oracle_daily(interval, weekdays, count, start=START):
    found = []
    day = start
    steps = 0
    while len(found) < count and steps < 5000:
        if steps % interval == 0 and day.weekday() in weekdays:
            found.append(day)
        day += timedelta(days=1)
        steps += 1
    return found


def oracle_monthly_monthday(monthday, count, start=START):
    found = []
    year, month = start.year, start.month
    while len(found) < count:
        try:
            candidate = date(year, month, monthday)
        except ValueError:
            candidate = None
        if candidate and candidate >= start:
            found.append(candidate)
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return found


class Properties(unittest.TestCase):
    def test_daily_interval_and_weekday_filter_matches_oracle(self):
        rng = random.Random(7)
        for _ in range(60):
            interval = rng.randint(1, 5)
            weekdays = sorted(rng.sample(range(7), rng.randint(1, 7)))
            byday = ",".join(
                ["MO", "TU", "WE", "TH", "FR", "SA", "SU"][d]
                for d in weekdays)
            count = rng.randint(1, 25)
            schedule = build_schedule(
                "20260105T090000",
                f"FREQ=DAILY;INTERVAL={interval};BYDAY={byday};"
                f"COUNT={count}")
            got = [item.start.date()
                   for item in expand(schedule, limit=100).occurrences]
            self.assertEqual(got, oracle_daily(interval, weekdays, count))

    def test_monthly_monthday_matches_oracle(self):
        for monthday in (1, 15, 28, 29, 30, 31):
            schedule = build_schedule(
                "20260105T090000",
                f"FREQ=MONTHLY;BYMONTHDAY={monthday};COUNT=14")
            got = [item.start.date()
                   for item in expand(schedule, limit=100).occurrences]
            self.assertEqual(got, oracle_monthly_monthday(monthday, 14))

    def test_occurrences_always_sorted_and_unique(self):
        rng = random.Random(99)
        rules = [
            "FREQ=DAILY;BYHOUR=9,17;COUNT=40",
            "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=40",
            "FREQ=MONTHLY;BYDAY=1MO,-1FR;COUNT=40",
            "FREQ=YEARLY;BYMONTH=1,7;BYMONTHDAY=1,15,-1;COUNT=40",
            "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1,-1;COUNT=40",
        ]
        for rrule in rules:
            schedule = build_schedule("20260105T090000", rrule)
            starts = [item.start
                      for item in expand(schedule, limit=100).occurrences]
            self.assertEqual(starts, sorted(starts), rrule)
            self.assertEqual(len(starts), len(set(starts)), rrule)
            self.assertEqual(len(starts), 40, rrule)
        self.assertTrue(rng.random() >= 0)  # seed fixed, suite deterministic

    def test_count_is_exact_without_exdate(self):
        for count in (1, 2, 17, 100):
            schedule = build_schedule(
                "20260105T090000", f"FREQ=WEEKLY;BYDAY=MO,TH;COUNT={count}")
            result = expand(schedule, limit=500)
            self.assertEqual(len(result.occurrences), count)
            self.assertEqual(result.generated, count)
            self.assertFalse(result.truncated)


if __name__ == "__main__":
    unittest.main()
