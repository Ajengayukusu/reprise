"""Differential proof for the static playground port.

docs/playground.js re-implements a declared subset of the engine in
plain JavaScript so GitHub Pages can host it with no server. This
test runs that exact file under Node on a battery of expansions and
why verdicts and requires identical answers from the Python engine:
same occurrence list (start, source, notes), same generated count,
same end reason, same truncation flag, same why status, reason, and
instance number. Inputs outside the playground subset must be
rejected by name. Skipped when Node is not installed; the Python
engine itself never depends on Node.
"""

import json
import shutil
import subprocess
import unittest
from datetime import datetime
from pathlib import Path

from reprise.engine import expand, explain_candidate
from reprise.parser import build_schedule, parse_ics

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 60

# (dtstart, tzid, rrule). Every case is inside the playground subset.
EXPAND_CASES = [
    # The page presets.
    ("2026-01-30T09:00", "Asia/Jakarta", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6"),
    ("2026-01-02T07:00", "Asia/Jakarta", "FREQ=DAILY;INTERVAL=3;COUNT=12"),
    ("2026-01-31T09:00", "Asia/Jakarta", "FREQ=MONTHLY;COUNT=6"),
    ("2026-01-01T09:00", "Asia/Jakarta",
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=6"),
    ("2026-03-06T02:30", "America/New_York", "FREQ=DAILY;COUNT=4"),
    ("2026-03-08T00:00", "America/New_York", "FREQ=HOURLY;COUNT=6"),
    ("2026-11-01T00:00", "America/New_York", "FREQ=HOURLY;COUNT=5"),
    # RFC 5545 worked examples and close variants.
    ("19970902T090000", None, "FREQ=DAILY;COUNT=10"),
    ("19970902T090000", None, "FREQ=DAILY;UNTIL=19971224T000000"),
    ("19970902T090000", None, "FREQ=DAILY;INTERVAL=2;COUNT=10"),
    ("19970902T090000", None, "FREQ=WEEKLY;COUNT=10"),
    ("19970902T090000", None, "FREQ=WEEKLY;INTERVAL=2;WKST=SU;COUNT=8"),
    ("19970902T090000", None, "FREQ=WEEKLY;UNTIL=19971224T000000;WKST=SU;BYDAY=TU,TH"),
    ("19970902T090000", None, "FREQ=WEEKLY;INTERVAL=2;COUNT=8;WKST=SU;BYDAY=MO,WE,FR"),
    ("19970905T090000", None, "FREQ=MONTHLY;COUNT=10;BYDAY=1FR"),
    ("19970907T090000", None, "FREQ=MONTHLY;INTERVAL=2;COUNT=10;BYDAY=1SU,-1SU"),
    ("19970928T090000", None, "FREQ=MONTHLY;COUNT=6;BYDAY=-1SU"),
    ("19970930T090000", None, "FREQ=MONTHLY;COUNT=6;BYMONTHDAY=-1"),
    ("19970904T090000", None, "FREQ=MONTHLY;COUNT=3;BYDAY=TU,TH;BYSETPOS=2"),
    ("19970910T090000", None, "FREQ=MONTHLY;COUNT=3;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-2"),
    ("19970610T090000", None, "FREQ=YEARLY;COUNT=10;BYMONTH=6,7"),
    ("19970610T090000", None, "FREQ=YEARLY;INTERVAL=2;COUNT=10;BYMONTH=1,2,3"),
    ("19970101T090000", None, "FREQ=YEARLY;COUNT=3;BYDAY=20MO"),
    ("19970601T090000", None, "FREQ=YEARLY;COUNT=4;BYMONTH=6;BYDAY=SU"),
    ("19970310T090000", None, "FREQ=YEARLY;COUNT=4;BYMONTH=3;BYDAY=2SU"),
    # Defaults from DTSTART, impossible dates, leap years.
    ("2024-02-29T09:00", None, "FREQ=YEARLY;COUNT=3"),
    ("2026-01-31T09:00", None, "FREQ=MONTHLY;BYMONTHDAY=31;COUNT=6"),
    ("2026-01-15T09:00", None, "FREQ=YEARLY;BYMONTH=1,7;COUNT=6"),
    ("2026-01-15T09:00", None, "FREQ=MONTHLY;INTERVAL=2;COUNT=6"),
    ("2026-02-01T09:00", None, "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYDAY=5MO;COUNT=6"),
    ("2026-01-01T09:00", None,
     "FREQ=YEARLY;BYEASTER=-179,178;COUNT=4"),
    ("2026-01-05T09:00", None, "FREQ=WEEKLY;BYDAY=FR;COUNT=4"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYDAY=FR;BYMONTHDAY=13;COUNT=3"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMONTH=2;COUNT=5"),
    ("9999-12-27T09:00", None,
     "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;COUNT=10"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=6"),
    ("2026-06-15T09:00", None, "FREQ=YEARLY;BYMONTH=6;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1,-1;COUNT=6"),
    # BYHOUR, BYMINUTE, BYSECOND expansion on date frequencies.
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=9,17;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMINUTE=0,30;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=DAILY;BYSECOND=0,30;COUNT=5"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=9,12,17;BYSETPOS=2;COUNT=4"),
    ("2026-01-01T09:00", None, "FREQ=WEEKLY;BYDAY=MO,FR;BYHOUR=8,18;COUNT=8"),
    # UNTIL in each type, inclusive boundary.
    ("2026-01-01", None, "FREQ=DAILY;UNTIL=20260110"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;UNTIL=2026-01-05T09:00:00"),
    ("2026-01-01T09:00", "Asia/Jakarta", "FREQ=DAILY;UNTIL=20260105T020000Z"),
    ("2026-01-01T09:00+07:00", None, "FREQ=DAILY;COUNT=4"),
    ("2026-01-01T09:00Z", None, "FREQ=DAILY;COUNT=4"),
    # HOURLY: interval grid, limits, expansion, unreachable parts.
    ("2026-01-01T09:15", None, "FREQ=HOURLY;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;INTERVAL=6;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYHOUR=9,17;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;INTERVAL=2;BYHOUR=9;COUNT=4"),
    ("2026-01-01T10:00", None, "FREQ=HOURLY;INTERVAL=2;BYHOUR=9;COUNT=4"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYMINUTE=0,30;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=HOURLY;BYSECOND=0,45;BYSETPOS=-1;COUNT=4"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYDAY=MO;COUNT=30"),
    ("2026-01-31T22:00", None, "FREQ=HOURLY;BYMONTHDAY=31;COUNT=6"),
    ("2026-01-01T23:00", None, "FREQ=HOURLY;UNTIL=2026-01-02T03:00:00"),
    ("2026-01-01T09:30", None, "FREQ=HOURLY;BYMINUTE=0;COUNT=4"),
    # Daylight saving and fixed offsets in the listed zones.
    ("2026-03-06T09:00", "America/New_York", "FREQ=DAILY;COUNT=5"),
    ("2026-10-30T01:30", "America/New_York", "FREQ=DAILY;COUNT=4"),
    ("2026-03-27T01:30", "Europe/London", "FREQ=DAILY;COUNT=4"),
    ("2026-10-23T01:30", "Europe/London", "FREQ=DAILY;COUNT=4"),
    ("2026-10-25T00:00", "Europe/London", "FREQ=HOURLY;COUNT=6"),
    ("2026-04-04T01:45", "Australia/Lord_Howe", "FREQ=DAILY;COUNT=4"),
    ("2026-10-03T01:45", "Australia/Lord_Howe", "FREQ=DAILY;COUNT=4"),
    ("2026-01-01T09:00", "Asia/Kathmandu", "FREQ=WEEKLY;COUNT=4"),
    ("2026-09-25T02:30", "Pacific/Auckland", "FREQ=DAILY;COUNT=4"),
    ("2026-04-03T02:30", "Pacific/Auckland", "FREQ=DAILY;COUNT=4"),
    ("2026-03-08T00:30", "America/New_York", "FREQ=HOURLY;BYMINUTE=30;COUNT=6"),
    ("2026-11-01T00:30", "America/New_York", "FREQ=HOURLY;INTERVAL=2;COUNT=5"),
    # Open ended series stop at the display limit, honestly truncated.
    ("2026-01-01T09:00", None, "FREQ=DAILY"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;INTERVAL=3"),
    # First period positions count from the period start, not DTSTART.
    ("2026-01-15T09:00", None,
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=4"),
    ("2026-01-15T09:00", None, "FREQ=MONTHLY;BYMONTHDAY=1,15,-1;COUNT=6"),
    ("2026-01-04T09:00", None, "FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY=SU,SA;COUNT=8"),
    ("2026-01-04T09:00", None, "FREQ=WEEKLY;INTERVAL=2;WKST=MO;BYDAY=SU,SA;COUNT=8"),
    ("2024-02-29T09:00", None, "FREQ=YEARLY;INTERVAL=4;COUNT=3"),
    ("2026-01-01", None, "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6"),
    ("2026-01-01", None, "FREQ=WEEKLY;COUNT=6"),
    ("2026-03-08T02:30", "America/New_York", "FREQ=DAILY;COUNT=3"),
    ("2026-11-01T01:30", "America/New_York", "FREQ=DAILY;COUNT=3"),
    ("2026-03-07T09:00", "America/New_York",
     "FREQ=DAILY;BYHOUR=2,3;COUNT=6"),
    ("2026-03-08T00:00", "America/New_York",
     "FREQ=HOURLY;UNTIL=20260308T120000Z"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYMONTH=2;COUNT=5"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMONTHDAY=-1,-2;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYDAY=5SU;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYMONTH=12;BYDAY=-1SU;COUNT=4"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYDAY=-1SU;COUNT=4"),
    ("2026-01-01T09:00", "UTC", "FREQ=DAILY;UNTIL=20260105T090000Z"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;INTERVAL=7;BYDAY=MO;COUNT=6"),

    # MINUTELY and SECONDLY, limits and jumps.
    ("2026-01-01T09:00", None, "FREQ=MINUTELY;INTERVAL=45;COUNT=6"),
    ("2026-01-01T09:00", None, "FREQ=MINUTELY;BYHOUR=9,17;COUNT=6"),
    ("2026-01-01T09:30", None, "FREQ=MINUTELY;BYMINUTE=0,30;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=MINUTELY;BYSECOND=0,45;BYSETPOS=-1;COUNT=4"),
    ("2026-03-08T01:58", "America/New_York", "FREQ=MINUTELY;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;INTERVAL=90;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;BYSECOND=0,30;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;BYMINUTE=0;COUNT=4"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;BYDAY=MO;COUNT=3"),
    ("2026-11-01T00:59:58", "America/New_York", "FREQ=SECONDLY;COUNT=6"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;BYHOUR=9;BYMINUTE=0;BYSECOND=0;COUNT=3"),
    # BYYEARDAY, BYWEEKNO, BYEASTER.
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYYEARDAY=1,-1;COUNT=4"),
    ("2024-01-01T09:00", None, "FREQ=YEARLY;BYYEARDAY=60;COUNT=3"),
    ("2023-01-01T09:00", None, "FREQ=YEARLY;BYYEARDAY=366;COUNT=2"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYYEARDAY=1;COUNT=3"),
    ("19970512T090000", None, "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3"),
    ("20240101T090000", None, "FREQ=YEARLY;BYWEEKNO=1;BYDAY=MO;COUNT=3"),
    ("20260101T090000", None, "FREQ=YEARLY;BYWEEKNO=-1;BYDAY=SU;COUNT=3"),
    ("20260101T090000", None, "FREQ=YEARLY;BYWEEKNO=53;BYDAY=MO;COUNT=2"),
    ("20251201T090000", None, "FREQ=YEARLY;BYWEEKNO=1;BYDAY=SU;WKST=SU;COUNT=2"),
    ("20260101T090000", None, "FREQ=YEARLY;BYEASTER=0;COUNT=3"),
    ("20260101T090000", None, "FREQ=YEARLY;BYEASTER=-2,1;COUNT=4"),
    ("20260101T090000", None, "FREQ=YEARLY;BYEASTER=-46,49;COUNT=2"),
    ("20260101T090000", None, "FREQ=YEARLY;INTERVAL=2;BYEASTER=0;COUNT=3"),
]

# (dtstart, tzid, rrule, candidate wall time)
WHY_CASES = [
    ("2026-01-30T09:00", "Asia/Jakarta", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
     "2026-02-20T09:00"),
    ("2026-01-30T09:00", "Asia/Jakarta", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
     "2026-02-27T09:00"),
    ("2026-01-30T09:00", "Asia/Jakarta", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
     "2026-08-28T09:00"),
    ("2026-01-02T07:00", "Asia/Jakarta", "FREQ=DAILY;INTERVAL=3;COUNT=12",
     "2026-01-06T07:00"),
    ("2026-01-02T07:00", "Asia/Jakarta", "FREQ=DAILY;INTERVAL=3;COUNT=12",
     "2026-01-05T07:00"),
    ("2026-01-31T09:00", "Asia/Jakarta", "FREQ=MONTHLY;COUNT=6",
     "2026-02-28T09:00"),
    ("2026-01-31T09:00", "Asia/Jakarta", "FREQ=MONTHLY;COUNT=6",
     "2026-03-31T10:00"),
    ("2026-01-01T09:00", "Asia/Jakarta",
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=6",
     "2026-02-03T09:00"),
    ("2026-01-01T09:00", "Asia/Jakarta",
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=6",
     "2026-02-02T09:00"),
    ("2026-03-06T02:30", "America/New_York", "FREQ=DAILY;COUNT=4",
     "2026-03-08T02:30"),
    ("2026-03-06T02:30", "America/New_York", "FREQ=DAILY;COUNT=4",
     "2026-03-09T02:30"),
    ("2026-03-08T00:00", "America/New_York", "FREQ=HOURLY;COUNT=6",
     "2026-03-08T02:00"),
    ("2026-11-01T00:00", "America/New_York", "FREQ=HOURLY;COUNT=5",
     "2026-11-01T01:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=5", "2025-12-31T09:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;UNTIL=2026-01-05T09:00:00",
     "2026-01-06T09:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;UNTIL=2026-01-05T09:00:00",
     "2026-01-05T09:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=9,17;COUNT=6",
     "2026-01-02T12:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=9,17;COUNT=6",
     "2026-01-02T17:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMINUTE=0,30;COUNT=6",
     "2026-01-01T09:15"),
    ("2026-01-01T09:00", None, "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=8",
     "2026-01-12T09:00"),
    ("2026-01-01T09:00", None, "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=8",
     "2026-01-14T09:00"),
    ("2026-01-15T09:00", None, "FREQ=MONTHLY;INTERVAL=2;COUNT=6",
     "2026-02-15T09:00"),
    ("2024-02-29T09:00", None, "FREQ=YEARLY;COUNT=3", "2028-02-29T09:00"),
    ("2024-02-29T09:00", None, "FREQ=YEARLY;COUNT=3", "2032-02-29T09:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMONTH=2;COUNT=5",
     "2026-03-01T09:00"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;BYHOUR=9,17;COUNT=6",
     "2026-01-01T12:00"),
    ("2026-01-01T09:30", None, "FREQ=HOURLY;COUNT=6", "2026-01-01T11:00"),
    ("2026-01-01T09:00", None,
     "FREQ=YEARLY;BYEASTER=-179,178;COUNT=4", "2028-10-11T09:00"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYDAY=-1FR;COUNT=2",
     "2026-01-30T09:00"),
    ("19970101T090000", None, "FREQ=YEARLY;COUNT=3;BYDAY=20MO",
     "1997-05-19T09:00"),
    ("19970101T090000", None, "FREQ=YEARLY;COUNT=3;BYDAY=20MO",
     "1997-05-12T09:00"),
    ("2026-11-01T00:00", "America/New_York", "FREQ=HOURLY;COUNT=5",
     "2026-11-01T06:30:00Z"),
    ("2026-11-01T00:00", "America/New_York", "FREQ=HOURLY;COUNT=5",
     "2026-11-01T05:00:00Z"),
    ("2026-01-15T09:00", None,
     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1;COUNT=4",
     "2026-01-01T09:00"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=9,17;BYSETPOS=1;COUNT=4",
     "2026-01-01T17:00"),
    ("2026-01-01T09:00", None, "FREQ=HOURLY;INTERVAL=6;COUNT=6",
     "2026-01-01T12:00"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;INTERVAL=2;COUNT=3",
     "2027-01-01T09:00"),

    ("19970512T090000", None, "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3",
     "1998-05-11T09:00"),
    ("19970512T090000", None, "FREQ=YEARLY;BYWEEKNO=20;BYDAY=MO;COUNT=3",
     "1998-05-18T09:00"),
    ("20260101T090000", None, "FREQ=YEARLY;BYEASTER=-2,0;COUNT=4",
     "2026-04-03T09:00"),
    ("20260101T090000", None, "FREQ=YEARLY;BYEASTER=-2,0;COUNT=4",
     "2026-04-04T09:00"),
    ("2026-01-01T09:00", None, "FREQ=MINUTELY;INTERVAL=45;COUNT=6",
     "2026-01-01T09:45"),
    ("2026-01-01T09:00", None, "FREQ=MINUTELY;INTERVAL=45;COUNT=6",
     "2026-01-01T09:30"),
    ("2026-01-01T09:00:00", None, "FREQ=SECONDLY;BYSECOND=0,30;COUNT=6",
     "2026-01-01T09:00:15"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYYEARDAY=60;COUNT=3",
     "2026-03-01T09:00"),
]

# Outside the playground subset or malformed: named rejection, no answer.
REJECT_CASES = [
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYWEEKNO=20;COUNT=3", "BYWEEKNO"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYEASTER=1;COUNT=3", "BYEASTER"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYYEARDAY=60;COUNT=3", "BYYEARDAY"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYWEEKNO=54;COUNT=3", "BYWEEKNO"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYEASTER=367;COUNT=3", "BYEASTER"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYFOO=1;COUNT=3", "BYFOO"),
    ("2026-01-01T09:00", None, "COUNT=3", "FREQ"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=3;UNTIL=20260110T000000", "COUNT"),
    ("2026-01-01T09:00", None, "FREQ=WEEKLY;BYDAY=2TU;COUNT=3", "BYDAY"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYSETPOS=1;COUNT=3", "BYSETPOS"),
    ("2026-02-30T09:00", None, "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("01/02/2026", None, "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("2026-01-01T09:00", "Asia/Jakarta", "FREQ=DAILY;UNTIL=20260110T000000",
     "UNTIL"),
    ("1850-01-01T09:00", "America/New_York",
     "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;INTERVAL=0;COUNT=3", "INTERVAL"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYMONTHDAY=0;COUNT=3",
     "BYMONTHDAY"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=3;COUNT=4", "COUNT"),
    ("2026-01-01T09:00", None, "FREQ=WEEKLY;WKST=XX;COUNT=3", "WKST"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYHOUR=24;COUNT=3", "BYHOUR"),
    ("2026-01-01T09:00", None,
     "FREQ=WEEKLY;BYMONTHDAY=1,15;COUNT=8", "BYMONTHDAY"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=0", "COUNT"),
    # A fifth element carries EXDATE or RDATE values: floating
    # values next to a UTC DTSTART are a type mismatch.
    ("2026-01-01T09:00Z", None, "FREQ=DAILY;COUNT=3", "EXDATE",
     {"exdates": ["2026-01-02T09:00"]}),
]


# Inputs carrying EXDATE, RDATE, or a whole .ics event. Each dict is
# passed to the playground as is; the Python side builds the same
# schedule through build_schedule or parse_ics.
EXTRA_CASES = [
    {"dtstart": "2026-01-30T09:00", "tzid": "Asia/Jakarta",
     "rrule": "FREQ=MONTHLY;BYDAY=-1FR;COUNT=4",
     "exdates": ["2026-02-27T09:00"],
     "rdates": ["2026-03-01T09:00"]},
    {"dtstart": "2026-01-01T09:00", "tzid": None,
     "rrule": "FREQ=DAILY;COUNT=5",
     "exdates": ["2026-01-02T09:00", "2026-01-04T09:00"],
     "rdates": ["2026-01-10T09:00", "2026-01-03T09:00"]},
    {"dtstart": "2026-01-01", "tzid": None,
     "rrule": "FREQ=WEEKLY;COUNT=4",
     "exdates": ["2026-01-08"], "rdates": ["2026-01-09"]},
    {"ics": "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n"
            "DTSTART;TZID=Asia/Jakarta:20260130T090000\r\n"
            "RRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=4\r\n"
            "EXDATE;TZID=Asia/Jakarta:20260227T090000\r\n"
            "RDATE;TZID=Asia/Jakarta:20260301T090000\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n"},
    {"ics": "BEGIN:VEVENT\nDTSTART:20260101T090000\n"
            "RRULE:FREQ=YEARLY;BYEASTER=-2,0,1;COUNT=3\n"
            "SUMMARY:Easter break\nEND:VEVENT\n"},
    {"ics": "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20260101\n"
            "RRULE:FREQ=YEARLY;BYWEEKNO=1;BYDAY=MO;COUNT=3\n"
            "END:VEVENT\n"},
    # A Google or Outlook style VTIMEZONE block is skipped whole,
    # nested STANDARD and DAYLIGHT included, never rejected.
    {"ics": "BEGIN:VCALENDAR\nBEGIN:VTIMEZONE\n"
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
            "RRULE:FREQ=DAILY;COUNT=4\nSUMMARY:Sync\n"
            "END:VEVENT\nEND:VCALENDAR\n"},
]

# Two rules side by side: only-a, only-b, and both must match the
# Python engine occurrence sets exactly.
COMPARE_CASES = [
    ({"dtstart": "2026-01-30T09:00", "tzid": "Asia/Jakarta",
      "rrule": "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6", "limit": LIMIT},
     {"dtstart": "2026-01-25T09:00", "tzid": "Asia/Jakarta",
      "rrule": "FREQ=MONTHLY;COUNT=6", "limit": LIMIT}),
    ({"dtstart": "2026-01-01T09:00", "tzid": None,
      "rrule": "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=9", "limit": LIMIT},
     {"dtstart": "2026-01-01T09:00", "tzid": None,
      "rrule": "FREQ=WEEKLY;BYDAY=MO,FR;COUNT=6", "limit": LIMIT}),
]


@unittest.skipUnless(shutil.which("node"),
                     "Node is not installed, playground port unproven here")
class PlaygroundDifferential(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        battery = {
            "expand": [{"dtstart": d, "tzid": t, "rrule": r, "limit": LIMIT}
                       for d, t, r in EXPAND_CASES] +
                      [dict(case, limit=LIMIT) for case in EXTRA_CASES],
            "compare": [{"a": a, "b": b} for a, b in COMPARE_CASES],
            "why": [{"dtstart": d, "tzid": t, "rrule": r, "candidate": c}
                    for d, t, r, c in WHY_CASES],
            "reject": [dict({"dtstart": case[0], "tzid": case[1],
                             "rrule": case[2]},
                            **(case[4] if len(case) > 4 else {}))
                       for case in REJECT_CASES],
        }
        proc = subprocess.run(
            ["node", str(ROOT / "tests" / "playground_battery.js")],
            input=json.dumps(battery), capture_output=True, text=True,
            timeout=120)
        if proc.returncode != 0:
            raise AssertionError("battery runner failed: " + proc.stderr)
        cls.results = json.loads(proc.stdout)

    def test_expand_matches_python_engine(self):
        total = len(EXPAND_CASES) + len(EXTRA_CASES)
        self.assertEqual(len(self.results["expand"]), total)
        cases = [(d, t, r, None) for d, t, r in EXPAND_CASES] + \
            [(None, None, None, case) for case in EXTRA_CASES]
        for (dtstart, tzid, rrule, extra), got in zip(
                cases, self.results["expand"]):
            with self.subTest(dtstart=dtstart, tzid=tzid, rrule=rrule,
                              extra=extra):
                self.assertNotIn("error", got, got.get("error"))
                if extra is not None and "ics" in extra:
                    schedule = parse_ics(extra["ics"])
                elif extra is not None:
                    schedule = build_schedule(
                        extra["dtstart"], extra["rrule"],
                        tzid=extra.get("tzid"),
                        exdate_texts=extra.get("exdates", ()),
                        rdate_texts=extra.get("rdates", ()))
                else:
                    schedule = build_schedule(dtstart, rrule, tzid=tzid)
                expected = expand(schedule, limit=LIMIT)
                self.assertEqual(
                    got["occurrences"],
                    [item.to_dict() for item in expected.occurrences])
                self.assertEqual(got["generated"], expected.generated)
                self.assertEqual(got["end_reason"], expected.end_reason)
                self.assertEqual(got["truncated"], expected.truncated)
                self.assertTrue(
                    all(got["trace_explanations"]),
                    "every trace entry carries a human explanation")

    def test_why_matches_python_engine(self):
        self.assertEqual(len(self.results["why"]), len(WHY_CASES))
        for (dtstart, tzid, rrule, candidate), got in zip(
                WHY_CASES, self.results["why"]):
            with self.subTest(dtstart=dtstart, rrule=rrule,
                              candidate=candidate):
                self.assertNotIn("error", got, got.get("error"))
                schedule = build_schedule(dtstart, rrule, tzid=tzid)
                moment = datetime.fromisoformat(candidate)
                expected = explain_candidate(schedule, moment)
                self.assertEqual(got["status"], expected["status"])
                self.assertEqual(got["reason"], expected["reason"])
                self.assertEqual(got["instance"],
                                 expected.get("instance"))
                self.assertEqual(got["explanation"],
                                 expected["explanation"])

    def test_compare_matches_python_engine(self):
        self.assertEqual(len(self.results["compare"]), len(COMPARE_CASES))
        for (input_a, input_b), got in zip(
                COMPARE_CASES, self.results["compare"]):
            with self.subTest(a=input_a["rrule"], b=input_b["rrule"]):
                self.assertNotIn("error", got, got.get("error"))
                sets = []
                for item in (input_a, input_b):
                    schedule = build_schedule(
                        item["dtstart"], item["rrule"],
                        tzid=item.get("tzid"))
                    sets.append({occ.start.isoformat() for occ in
                                 expand(schedule, limit=LIMIT).occurrences})
                self.assertEqual(got["onlyA"], len(sets[0] - sets[1]))
                self.assertEqual(got["onlyB"], len(sets[1] - sets[0]))
                self.assertEqual(got["both"], len(sets[0] & sets[1]))
                for row in got["rows"]:
                    if row["status"] == "only-a":
                        self.assertIn(row["a"], sets[0] - sets[1])
                        self.assertIsNone(row["b"])
                    elif row["status"] == "only-b":
                        self.assertIn(row["b"], sets[1] - sets[0])
                        self.assertIsNone(row["a"])
                    else:
                        self.assertIn(row["a"], sets[0] & sets[1])

    def test_outside_subset_rejected_by_name(self):
        self.assertEqual(len(self.results["reject"]), len(REJECT_CASES))
        for case, got in zip(REJECT_CASES, self.results["reject"]):
            dtstart, tzid, rrule, part = case[:4]
            with self.subTest(rrule=rrule):
                self.assertIsNotNone(got["error"],
                                     "playground answered outside subset")
                self.assertTrue(
                    got["error"].startswith(part + ":"),
                    f"expected named {part} rejection, got {got['error']}")


if __name__ == "__main__":
    unittest.main()
