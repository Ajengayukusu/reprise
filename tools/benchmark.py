#!/usr/bin/env python3
"""Benchmark the heaviest patterns Reprise claims to handle.

Each case is a pattern that is expensive for a naive implementation:
a rule naming every second of a year (31,536,000 candidates in a
non-leap year) selected with BYSETPOS, a SECONDLY rule that fires
once a year, the maximum expansion limit, a century of Easters,
ISO week numbers, and impossible patterns that must stop and say
so instead of scanning forever. Every timed run also checks the
occurrence count and end reason, so a fast wrong answer fails the
benchmark instead of looking good in it.

Timing covers expansion only. The schedule is parsed once, outside
the timed section, because parsing is a fixed small cost and the
claims being measured are about expansion. Numbers are measured on
the machine that runs this script; they are not a promise about
any other machine.

Usage:
    python3 tools/benchmark.py              # plain table
    python3 tools/benchmark.py --markdown   # Markdown table

Standard library only, like the engine.
"""

from __future__ import annotations

import argparse
import platform
import statistics
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reprise.engine import expand  # noqa: E402
from reprise.parser import build_schedule  # noqa: E402

HOURS = ",".join(str(value) for value in range(24))
MINUTES = ",".join(str(value) for value in range(60))
MONTHS = ",".join(str(value) for value in range(1, 13))
MONTHDAYS = ",".join(str(value) for value in range(1, 32))
EVERY_SECOND_OF_YEAR = (
    f"FREQ=YEARLY;BYMONTH={MONTHS};BYMONTHDAY={MONTHDAYS};"
    f"BYHOUR={HOURS};BYMINUTE={MINUTES};BYSECOND={MINUTES}")

# name, dtstart, tzid, rrule, limit, trace_limit,
# expected occurrences, expected end reason
CASES = [
    ("Every second of a year, BYSETPOS=-1, COUNT=5 "
     "(31,536,000 candidates a year, trace on)",
     "20260101T000000", None,
     EVERY_SECOND_OF_YEAR + ";BYSETPOS=-1;COUNT=5",
     10, 500, 5, "count"),
    ("One second a year, SECONDLY limited to Jan 1 00:00:00, "
     "COUNT=2",
     "20260601T000000", None,
     "FREQ=SECONDLY;BYMONTH=1;BYMONTHDAY=1;BYHOUR=0;BYMINUTE=0;"
     "BYSECOND=0;COUNT=2",
     100, 0, 2, "count"),
    ("SECONDLY COUNT=1000000 at the maximum limit, floating",
     "20261219T090000", None,
     "FREQ=SECONDLY;COUNT=1000000",
     10000, 0, 10000, "limit"),
    ("SECONDLY COUNT=1000000 at the maximum limit, "
     "America/New_York",
     "20261219T090000", "America/New_York",
     "FREQ=SECONDLY;COUNT=1000000",
     10000, 0, 10000, "limit"),
    ("DAILY COUNT=1000000 at the maximum limit",
     "20260101T090000", None,
     "FREQ=DAILY;COUNT=1000000",
     10000, 0, 10000, "limit"),
    ("BYWEEKNO weeks 1, 20, 52, and last, every weekday, "
     "COUNT=200",
     "20260101T090000", None,
     "FREQ=YEARLY;BYWEEKNO=1,20,52,-1;"
     "BYDAY=MO,TU,WE,TH,FR,SA,SU;COUNT=200",
     200, 0, 200, "count"),
    ("BYEASTER Good Friday, Easter, Easter Monday, COUNT=300 "
     "(100 Easters)",
     "20260101T090000", None,
     "FREQ=YEARLY;BYEASTER=-2,0,1;COUNT=300",
     300, 0, 300, "count"),
    ("Impossible SECONDLY pattern, February 30, stops and "
     "reports no_occurrence",
     "20260101T000000", None,
     "FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3",
     100, 0, 0, "no_occurrence"),
    ("Impossible MONTHLY pattern, February 30, stops and "
     "reports no_occurrence",
     "20260101T090000", None,
     "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3",
     100, 0, 0, "no_occurrence"),
]


def measure(case) -> dict:
    (name, dtstart, tzid, rrule, limit, trace_limit,
     expected_occurrences, expected_end) = case
    schedule = build_schedule(dtstart, rrule, tzid=tzid)

    def once() -> float:
        started = time.perf_counter()
        result = expand(schedule, limit=limit,
                        trace_limit=trace_limit)
        elapsed = time.perf_counter() - started
        if len(result.occurrences) != expected_occurrences:
            raise AssertionError(
                f"{name}: expected {expected_occurrences} "
                f"occurrences, got {len(result.occurrences)}")
        if result.end_reason != expected_end:
            raise AssertionError(
                f"{name}: expected end reason {expected_end}, "
                f"got {result.end_reason}")
        return elapsed

    once()  # warm up, and verify before timing anything
    samples = []
    total = 0.0
    while len(samples) < 50 and total < 0.5:
        elapsed = once()
        samples.append(elapsed)
        total += elapsed
    return {
        "name": name,
        "occurrences": expected_occurrences,
        "end_reason": expected_end,
        "repeats": len(samples),
        "median_ms": statistics.median(samples) * 1000,
        "min_ms": min(samples) * 1000,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark the heaviest Reprise patterns.")
    parser.add_argument("--markdown", action="store_true",
                        help="print a Markdown table")
    args = parser.parse_args()

    rows = [measure(case) for case in CASES]
    machine = (f"Python {platform.python_version()} on "
               f"{platform.system()} {platform.machine()}, "
               f"measured {date.today().isoformat()}")
    if args.markdown:
        print(f"Measured with `python3 tools/benchmark.py "
              f"--markdown`, {machine}. Expansion only, schedule "
              f"parsed once outside the timing. Median of the "
              f"repeats shown.")
        print()
        print("| Pattern | Occurrences | End | Median | "
              "Fastest | Repeats |")
        print("| --- | ---: | --- | ---: | ---: | ---: |")
        for row in rows:
            print(f"| {row['name']} | {row['occurrences']} | "
                  f"{row['end_reason']} | "
                  f"{row['median_ms']:.1f} ms | "
                  f"{row['min_ms']:.1f} ms | {row['repeats']} |")
    else:
        print(f"Reprise benchmark, {machine}.")
        print("Expansion only; each run verifies its occurrence "
              "count and end reason.")
        for row in rows:
            print(f"{row['median_ms']:8.1f} ms median, "
                  f"{row['min_ms']:8.1f} ms fastest, "
                  f"{row['repeats']:2d} repeats, "
                  f"{row['occurrences']:5d} occurrences, "
                  f"end={row['end_reason']}: {row['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
