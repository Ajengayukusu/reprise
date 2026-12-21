"""Seeded property and fuzz battery.

Deterministic: the same seed generates the same schedules on every
run, so a failure reproduces exactly. Random valid rules across
every frequency, the BY parts, and real time zones must satisfy
the invariants a judge can state without knowing the engine:
occurrences sorted and unique, COUNT and UNTIL honoured, the why
verdict agreeing with expansion membership, and the ICS round trip
preserving bytes and occurrences. Mutated and garbage input must
fail with a named RepriseError or not at all, never a crash.
"""

import random
import unittest
from datetime import datetime, timedelta, timezone

from reprise import build_schedule, expand, parse_ics, schedule_to_ics
from reprise.engine import explain_candidate
from reprise.errors import RepriseError

SEED = 20261219
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
ZONES = (None, "Asia/Jakarta", "America/New_York", "Europe/London",
         "Australia/Lord_Howe", "Asia/Kathmandu", "Pacific/Apia")
# Starts on and around daylight saving transitions, leap day, and
# month ends, so random rules land on the hard dates often.
STARTS = (
    datetime(2026, 1, 5, 9, 0), datetime(2026, 3, 6, 2, 30),
    datetime(2026, 3, 8, 0, 30), datetime(2026, 3, 29, 1, 30),
    datetime(2026, 10, 25, 1, 30), datetime(2026, 11, 1, 1, 30),
    datetime(2026, 1, 31, 9, 0), datetime(2024, 2, 29, 9, 0),
    datetime(2026, 12, 19, 9, 0), datetime(2026, 6, 15, 23, 45),
)


def comparable(moment):
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def pick(rng, values, most=3):
    return sorted(rng.sample(values, rng.randint(1, min(most, len(values)))))


def random_rule(rng, freq, start, zoned):
    parts = [f"FREQ={freq}"]
    if rng.random() < 0.4:
        parts.append(f"INTERVAL={rng.randint(1, 4)}")
    by_parts = []
    if rng.random() < 0.35:
        by_parts.append("BYMONTH=" + ",".join(
            map(str, pick(rng, range(1, 13)))))
    if freq == "YEARLY" and rng.random() < 0.25:
        by_parts.append("BYWEEKNO=" + ",".join(map(
            str, pick(rng, list(range(1, 53)) + [-1, -2]))))
    elif freq == "YEARLY" and rng.random() < 0.2:
        by_parts.append("BYEASTER=" + ",".join(map(
            str, pick(rng, range(-60, 71)))))
    elif freq in ("YEARLY", "HOURLY", "MINUTELY", "SECONDLY") \
            and rng.random() < 0.2:
        by_parts.append("BYYEARDAY=" + ",".join(map(
            str, pick(rng, list(range(1, 366)) + [-1, -60]))))
    if freq != "WEEKLY" and rng.random() < 0.35:
        # BYMONTHDAY is not applicable with WEEKLY (RFC 5545).
        by_parts.append("BYMONTHDAY=" + ",".join(map(
            str, pick(rng, list(range(1, 29)) + [-1, -2, 29, 30, 31]))))
    if rng.random() < 0.45:
        days = pick(rng, range(7))
        ordinal = freq in ("MONTHLY", "YEARLY") \
            and not any(p.startswith("BYWEEKNO") for p in by_parts) \
            and rng.random() < 0.4
        if ordinal:
            by_parts.append("BYDAY=" + ",".join(
                f"{rng.choice((1, 2, 3, 4, -1, -2))}{WEEKDAYS[d]}"
                for d in days))
        else:
            by_parts.append(
                "BYDAY=" + ",".join(WEEKDAYS[d] for d in days))
    if rng.random() < 0.3:
        by_parts.append("BYHOUR=" + ",".join(
            map(str, pick(rng, range(24)))))
    if rng.random() < 0.3:
        by_parts.append("BYMINUTE=" + ",".join(
            map(str, pick(rng, (0, 15, 30, 45)))))
    if rng.random() < 0.2:
        by_parts.append("BYSECOND=" + ",".join(
            map(str, pick(rng, (0, 30)))))
    if by_parts and rng.random() < 0.2:
        by_parts.append("BYSETPOS=" + ",".join(map(
            str, pick(rng, (1, 2, -1, -2), most=2))))
    parts.extend(by_parts)
    if rng.random() < 0.25:
        parts.append("WKST=" + rng.choice(WEEKDAYS))
    if rng.random() < 0.3:
        span = timedelta(days=rng.randint(1, 3)) \
            if freq in ("HOURLY", "MINUTELY", "SECONDLY") \
            else timedelta(days=rng.randint(30, 400))
        until = start + span
        if zoned:
            parts.append("UNTIL=" + until.strftime("%Y%m%dT%H%M%SZ"))
        else:
            parts.append("UNTIL=" + until.strftime("%Y%m%dT%H%M%S"))
    else:
        parts.append(f"COUNT={rng.randint(1, 40)}")
    return ";".join(parts)


def random_schedule(rng):
    freq = rng.choice(("YEARLY", "MONTHLY", "WEEKLY", "DAILY",
                       "HOURLY", "MINUTELY", "SECONDLY"))
    start = rng.choice(STARTS) + timedelta(days=rng.randint(0, 20))
    zone = rng.choice(ZONES)
    rrule = random_rule(rng, freq, start, zone is not None)
    exdates, rdates = (), ()
    if rng.random() < 0.3:
        exdates = ((start + timedelta(days=rng.randint(0, 30)))
                   .strftime("%Y%m%dT%H%M%S"),)
    if rng.random() < 0.3:
        rdates = ((start + timedelta(days=rng.randint(0, 60),
                                      hours=rng.randint(0, 5)))
                  .strftime("%Y%m%dT%H%M%S"),)
    return build_schedule(start.strftime("%Y%m%dT%H%M%S"), rrule,
                          tzid=zone, exdate_texts=exdates,
                          rdate_texts=rdates)


class FuzzInvariants(unittest.TestCase):
    def test_seeded_random_rules_hold_invariants(self):
        rng = random.Random(SEED)
        for case in range(500):
            schedule = random_schedule(rng)
            label = f"case {case}: {schedule.rule.describe()} " \
                    f"tz={schedule.tzid} dtstart={schedule.dtstart}"
            with self.subTest(label=label):
                result = expand(schedule, limit=200, trace_limit=0)
                starts = [comparable(item.start)
                          for item in result.occurrences]
                self.assertEqual(starts, sorted(starts), label)
                self.assertEqual(len(starts), len(set(starts)), label)
                rule = schedule.rule
                if rule.count is not None:
                    self.assertLessEqual(result.generated, rule.count,
                                         label)
                    if result.end_reason == "count":
                        self.assertEqual(result.generated, rule.count,
                                         label)
                if rule.until is not None:
                    until = comparable(rule.until)
                    for item in result.occurrences:
                        if item.source != "RDATE":
                            self.assertLessEqual(
                                comparable(item.start), until, label)
                # The why verdict agrees with membership.
                members = set(starts)
                for item in result.occurrences[:3]:
                    verdict = explain_candidate(schedule, item.start)
                    self.assertEqual(verdict["status"], "accepted",
                                     f"{label} why {item.start}")
                if result.occurrences and not result.truncated \
                        and result.end_reason != "limit":
                    probe = result.occurrences[0].start + timedelta(
                        days=1, hours=1)
                    if comparable(probe) not in members:
                        verdict = explain_candidate(schedule, probe)
                        self.assertEqual(
                            verdict["status"], "rejected",
                            f"{label} why probe {probe}")
                # The ICS round trip preserves bytes and occurrences.
                text = schedule_to_ics(schedule)
                again = parse_ics(text)
                self.assertEqual(schedule_to_ics(again), text, label)
                replay = expand(again, limit=200, trace_limit=0)
                self.assertEqual(
                    [(comparable(i.start), i.source)
                     for i in replay.occurrences],
                    [(comparable(i.start), i.source)
                     for i in result.occurrences], label)
                self.assertEqual(replay.generated, result.generated,
                                 label)
                self.assertEqual(replay.end_reason, result.end_reason,
                                 label)

    def test_mutated_rules_fail_named_or_expand(self):
        rng = random.Random(SEED + 1)
        alphabet = "FREQ=DAILY;COUNT=0123456789,;-+TZ:WKSTBYMONHUREX"
        for case in range(400):
            base = list(random_rule(
                rng, rng.choice(("YEARLY", "MONTHLY", "WEEKLY", "DAILY",
                                 "HOURLY", "MINUTELY", "SECONDLY")),
                datetime(2026, 1, 5, 9, 0), False))
            for _ in range(rng.randint(1, 4)):
                action = rng.random()
                if not base:
                    break
                index = rng.randrange(len(base))
                if action < 0.4:
                    base[index] = rng.choice(alphabet)
                elif action < 0.7:
                    del base[index]
                else:
                    base.insert(index, rng.choice(alphabet))
            text = "".join(base)
            try:
                schedule = build_schedule("20260105T090000", text)
                expand(schedule, limit=50, trace_limit=0)
            except RepriseError as exc:
                self.assertTrue(str(exc), f"case {case}: {text!r}")
            # Any other exception type fails the test as a crash.

    def test_garbage_ics_fails_named_or_expands(self):
        rng = random.Random(SEED + 2)
        pieces = ("BEGIN:VEVENT", "END:VEVENT", "DTSTART:20260105T090000",
                  "RRULE:FREQ=DAILY;COUNT=3", "EXDATE:20260106T090000",
                  "SUMMARY:x", "BEGIN:VCALENDAR", "END:VCALENDAR",
                  "garbage", "DTSTART;TZID=Nowhere/Special:20260105T090000",
                  "RRULE:FREQ=DAILY;COUNT=999999999", "", " : ", ";;;",
                  "RECURRENCE-ID:20260105T090000")
        for case in range(300):
            text = "\n".join(rng.choice(pieces)
                             for _ in range(rng.randint(0, 10)))
            try:
                schedule = parse_ics(text)
                expand(schedule, limit=50, trace_limit=0)
            except RepriseError as exc:
                self.assertTrue(str(exc), f"case {case}: {text!r}")


if __name__ == "__main__":
    unittest.main()
