"""ICS export and import round trip proof.

The schedule itself, not its occurrences, is exported to canonical
iCalendar text, read back, and exported again. Two claims are
checked on every case: the second export is byte for byte the
first, and the occurrences (instants, sources, generated count,
end reason) are identical. The cases cover every frequency, every
BY part, EXDATE and RDATE, floating, UTC, DATE, and zoned starts,
and the daylight saving edges where a wall time names zero or two
instants.
"""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from reprise import build_schedule, expand, parse_ics, schedule_to_ics
from reprise.cli import main
from reprise.errors import RepriseError
from reprise.model import Rule, Schedule

# (dtstart, rrule, tzid, exdates, rdates)
CASES = [
    # Every frequency, plain and with its expanding BY parts.
    ("20260105T090000", "FREQ=YEARLY;COUNT=4", None, (), ()),
    ("20240229T090000", "FREQ=YEARLY;COUNT=3", None, (), ()),
    ("20260131T090000", "FREQ=MONTHLY;COUNT=6", None, (), ()),
    ("20260130T090000", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
     "Asia/Jakarta", (), ()),
    ("20260105T090000", "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=9", None, (), ()),
    ("20260105T090000", "FREQ=DAILY;INTERVAL=3;COUNT=8", None, (), ()),
    ("20260105T090000", "FREQ=HOURLY;BYMINUTE=0,30;COUNT=8", None, (), ()),
    ("20260105T090000", "FREQ=MINUTELY;INTERVAL=15;BYSECOND=0,30;COUNT=8",
     None, (), ()),
    ("20260105T090000", "FREQ=SECONDLY;BYSECOND=0,30;COUNT=6", None, (), ()),
    # Every BY part.
    ("20260105T090000",
     "FREQ=YEARLY;BYMONTH=1,7;BYMONTHDAY=1,15,-1;COUNT=12", None, (), ()),
    ("20260105T090000", "FREQ=YEARLY;BYWEEKNO=1,20,-1;BYDAY=MO,FR;COUNT=12",
     None, (), ()),
    ("20260105T090000", "FREQ=YEARLY;BYWEEKNO=53;BYDAY=SU;WKST=SU;COUNT=3",
     None, (), ()),
    ("20260101T090000", "FREQ=YEARLY;BYYEARDAY=1,60,-1;COUNT=9", None, (), ()),
    ("20260101T090000", "FREQ=YEARLY;BYEASTER=-46,-2,0,1,49;COUNT=10",
     "Europe/London", (), ()),
    ("20260105T090000",
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1,-1;COUNT=10",
     None, (), ()),
    ("20260105T090000", "FREQ=DAILY;BYHOUR=9,17;BYMINUTE=15;BYSECOND=30;"
     "COUNT=8", None, (), ()),
    ("20260105T090000", "FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY=SU,SA;COUNT=8",
     None, (), ()),
    ("20260105T090000",
     "FREQ=YEARLY;INTERVAL=2;BYMONTH=1,2,3,4,5,6,7,8,9,10,11,12;"
     "BYMONTHDAY=1,15,-1;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9,17;BYMINUTE=0,30;"
     "BYSECOND=0;COUNT=40", None, (), ()),
    # UNTIL in each type.
    ("20260105T090000", "FREQ=DAILY;UNTIL=20260110T090000", None, (), ()),
    ("20260105T090000", "FREQ=DAILY;UNTIL=20260110T020000Z",
     "Asia/Jakarta", (), ()),
    ("20260105", "FREQ=DAILY;UNTIL=20260110", None, (), ()),
    # DATE start with EXDATE and RDATE.
    ("20260105", "FREQ=WEEKLY;BYDAY=MO,WE;COUNT=6", None,
     ("20260107",), ("20260110",)),
    # UTC start with EXDATE and RDATE.
    ("20260105T090000Z", "FREQ=HOURLY;BYMINUTE=0,30;COUNT=8", None,
     ("20260105T100000Z",), ("20260106T090000Z",)),
    # Floating EXDATE and RDATE, one exclusion winning over an addition.
    ("20260105T090000", "FREQ=DAILY;COUNT=5", None,
     ("20260107T090000",), ("20260107T090000", "20260120T090000")),
    # Zoned, ordinary.
    ("20261219T090000", "FREQ=WEEKLY;BYDAY=SA;COUNT=4", "Asia/Jakarta",
     ("20261226T090000",), ("20270101T090000",)),
    ("20260105T090000", "FREQ=DAILY;COUNT=5", "Asia/Kathmandu", (), ()),
    # Daylight saving: spring forward gap, fall back overlap.
    ("20260306T023000", "FREQ=DAILY;COUNT=4", "America/New_York", (), ()),
    ("20260329T013000", "FREQ=DAILY;COUNT=4", "Europe/London", (), ()),
    ("20261101T013000", "FREQ=DAILY;COUNT=3", "America/New_York",
     ("20261102T013000",), ("20261105T013000",)),
    ("20261025T013000", "FREQ=DAILY;COUNT=3", "Europe/London", (), ()),
    ("20260308T003000", "FREQ=HOURLY;COUNT=6", "America/New_York", (), ()),
    ("20261101T003000", "FREQ=HOURLY;COUNT=6", "America/New_York", (), ()),
    # Half hour and skipped day zones.
    ("20261004T013000", "FREQ=DAILY;COUNT=3", "Australia/Lord_Howe", (), ()),
    ("20111229T090000", "FREQ=DAILY;COUNT=3", "Pacific/Apia", (), ()),
    # Sub-daily in a zone across the gap.
    ("20260308T013000", "FREQ=MINUTELY;INTERVAL=30;COUNT=8",
     "America/New_York", (), ()),
    # A rule that cannot occur: the empty set round trips too.
    ("20260105T090000", "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3",
     None, (), ()),
]


def comparable(moment):
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def occurrence_keys(schedule):
    result = expand(schedule, limit=500, trace_limit=0)
    keys = [(comparable(item.start), item.source)
            for item in result.occurrences]
    return keys, result.generated, result.end_reason, result.truncated


class RoundTrip(unittest.TestCase):
    def assert_round_trip(self, schedule):
        text = schedule_to_ics(schedule)
        again = parse_ics(text)
        self.assertEqual(schedule_to_ics(again), text)
        self.assertEqual(again.rule, schedule.rule)
        self.assertEqual(again.dtstart, schedule.dtstart)
        self.assertEqual(again.tzid, schedule.tzid)
        self.assertEqual(again.is_date, schedule.is_date)
        self.assertEqual(occurrence_keys(again),
                         occurrence_keys(schedule))
        return text, again

    def test_broad_deterministic_cases(self):
        for dtstart, rrule, tzid, exdates, rdates in CASES:
            with self.subTest(rrule=rrule, tzid=tzid):
                schedule = build_schedule(
                    dtstart, rrule, tzid=tzid,
                    exdate_texts=exdates, rdate_texts=rdates)
                self.assert_round_trip(schedule)

    def test_export_is_canonical_text(self):
        schedule = build_schedule(
            "20260105T090000",
            "FREQ=YEARLY;INTERVAL=2;BYMONTH=1,2,3,4,5,6,7,8,9,10,11,12;"
            "BYMONTHDAY=1,15,-1;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9,17;"
            "BYMINUTE=0,30;BYSECOND=0;COUNT=40")
        text = schedule_to_ics(schedule)
        self.assertTrue(text.endswith("\r\n"))
        self.assertNotIn("\n", text.replace("\r\n", ""))
        for line in text.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75, line)
        # Deterministic: the same schedule exports to the same bytes.
        self.assertEqual(schedule_to_ics(schedule), text)

    def test_gap_rdate_instant_preserved_presentation_canonical(self):
        # 02:30 on 8 March 2026 does not exist in New York. The
        # explicit RDATE is read with the pre-gap offset, an instant
        # whose real local time is 03:30 EDT. The round trip keeps
        # the instant exactly and spells that real local time.
        schedule = build_schedule(
            "20260306T023000", "FREQ=DAILY;COUNT=4",
            tzid="America/New_York", rdate_texts=("20260308T023000",))
        _, again = self.assert_round_trip(schedule)
        starts = [item.start.isoformat()
                  for item in expand(again).occurrences]
        self.assertIn("2026-03-08T03:30:00-04:00", starts)

    def test_second_overlap_rdate_spelled_in_utc(self):
        # 06:30Z on 1 November 2026 is the second 01:30 in New York.
        # No wall spelling in that zone names it, so UTC carries it.
        schedule = build_schedule(
            "20261101T013000", "FREQ=DAILY;COUNT=2",
            tzid="America/New_York", rdate_texts=("20261101T063000Z",))
        text, _ = self.assert_round_trip(schedule)
        self.assertIn("RDATE:20261101T063000Z", text)

    def test_foreign_zone_rdate_canonicalised_to_schedule_zone(self):
        schedule = parse_ics(
            "BEGIN:VEVENT\n"
            "DTSTART;TZID=Asia/Jakarta:20261219T090000\n"
            "RRULE:FREQ=DAILY;COUNT=1\n"
            "RDATE;TZID=America/New_York:20261225T090000\n"
            "END:VEVENT")
        text, _ = self.assert_round_trip(schedule)
        self.assertIn("RDATE;TZID=Asia/Jakarta:20261225T210000", text)

    def test_microseconds_rejected_by_name_not_dropped(self):
        schedule = Schedule(
            dtstart=datetime(2026, 1, 5, 9, 0, 0, 500),
            rule=Rule(freq="DAILY", count=2))
        with self.assertRaises(RepriseError) as caught:
            schedule_to_ics(schedule)
        self.assertIn("microseconds", str(caught.exception))

    def test_aware_until_describe_converts_to_utc(self):
        # Regression: describe() used to relabel an aware UNTIL wall
        # time with Z without converting, moving the series end by
        # the offset. 09:00 at +07:00 is 02:00 UTC.
        rule = Rule(freq="DAILY", until=datetime(
            2026, 1, 10, 9, 0,
            tzinfo=timezone(timedelta(hours=7))))
        self.assertIn("UNTIL=20260110T020000Z", rule.describe())

    def test_cli_ics_rule_out_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "rule.ics")
            with redirect_stdout(io.StringIO()):
                code = main([
                    "expand", "--dtstart", "2026-01-30T09:00", "--tz",
                    "Asia/Jakarta", "--rrule",
                    "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
                    "--exdate", "2026-02-27T09:00",
                    "--ics-rule-out", path])
            self.assertEqual(code, 0)
            text = Path(path).read_bytes().decode("utf-8")
            schedule = parse_ics(text)
            self.assertEqual(schedule_to_ics(schedule), text)
            starts = [item.start.isoformat()
                      for item in expand(schedule).occurrences]
            self.assertEqual(len(starts), 5)
            self.assertNotIn("2026-02-27T09:00:00+07:00", starts)


if __name__ == "__main__":
    unittest.main()
