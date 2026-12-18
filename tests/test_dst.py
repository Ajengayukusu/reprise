"""Daylight saving behaviour, checked against known transition dates.

America/New_York springs forward 2026-03-08 (02:00 to 03:00) and falls
back 2026-11-01 (02:00 to 01:00). Europe/London springs forward
2026-03-29 and falls back 2026-10-25.
"""

import unittest
from datetime import timezone

from reprise import build_schedule, expand


def run(dtstart, rrule, tzid):
    schedule = build_schedule(dtstart, rrule, tzid=tzid)
    return expand(schedule, limit=50)


class Dst(unittest.TestCase):
    def test_weekly_wall_clock_survives_spring_forward(self):
        result = run("20260302T090000", "FREQ=WEEKLY;COUNT=3",
                     "America/New_York")
        offsets = [item.start.utcoffset().total_seconds() / 3600
                   for item in result.occurrences]
        self.assertEqual(offsets, [-5, -4, -4])
        self.assertTrue(all(item.start.hour == 9
                            for item in result.occurrences))

    def test_gap_instance_ignored_and_not_counted(self):
        result = run("20260306T023000", "FREQ=DAILY;COUNT=4",
                     "America/New_York")
        days = [item.start.day for item in result.occurrences]
        self.assertEqual(days, [6, 7, 9, 10])
        gap = [e for e in result.trace if e.reason == "DST_GAP"]
        self.assertEqual(len(gap), 1)
        self.assertEqual(gap[0].candidate, "2026-03-08T02:30:00")

    def test_ambiguous_time_uses_first_occurrence(self):
        result = run("20261031T013000", "FREQ=DAILY;COUNT=3",
                     "America/New_York")
        nov1 = result.occurrences[1]
        self.assertEqual(nov1.start.day, 1)
        # First 01:30 is still daylight time, UTC-4, so 05:30 UTC.
        self.assertEqual(
            nov1.start.astimezone(timezone.utc).strftime("%H:%M"), "05:30")
        self.assertTrue(any("ambiguous" in note for note in nov1.notes))

    def test_london_spring_forward_gap(self):
        result = run("20260328T013000", "FREQ=DAILY;COUNT=3",
                     "Europe/London")
        days = [item.start.day for item in result.occurrences]
        self.assertEqual(days, [28, 30, 31])

    def test_london_fall_back_first_occurrence(self):
        result = run("20261024T013000", "FREQ=DAILY;COUNT=3",
                     "Europe/London")
        oct25 = result.occurrences[1]
        # First 01:30 in London is BST, UTC+1, so 00:30 UTC.
        self.assertEqual(
            oct25.start.astimezone(timezone.utc).strftime("%H:%M"), "00:30")

    def test_no_dst_zone_stays_fixed(self):
        result = run("20260306T023000", "FREQ=DAILY;COUNT=4",
                     "Asia/Jakarta")
        offsets = {item.start.utcoffset().total_seconds() / 3600
                   for item in result.occurrences}
        self.assertEqual(offsets, {7})

    def test_utc_dtstart_stays_utc(self):
        schedule = build_schedule("20261219T090000Z", "FREQ=DAILY;COUNT=2")
        result = expand(schedule)
        self.assertEqual(result.occurrences[0].start.isoformat(),
                         "2026-12-19T09:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
