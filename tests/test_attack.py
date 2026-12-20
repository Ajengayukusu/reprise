"""The hostile battery the playground button runs, held to proof.

Section 7 of the live playground, "Attack this engine", runs the
Precision judging classes (empty, malformed, huge, ambiguous,
daylight saving edges, impossible patterns, an ICS round trip)
against the JavaScript engine in the visitor's browser, each case
stating its expectation before it runs. This module runs that
exact battery under Node and requires every attack to hold, holds
the Python engine to the same named rejections, and reads the
browser exporter's ICS back with the Python parser to prove the
two exporters describe the same occurrences. Skipped when Node is
not installed; the Python engine itself never depends on Node.
"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from reprise.engine import expand
from reprise.errors import RepriseError
from reprise.parser import build_schedule, parse_ics

ROOT = Path(__file__).resolve().parent.parent

# The rejection attacks, as (dtstart, tzid, rrule, named part).
# The Python engine must name the same deciding part the browser
# battery expects.
REJECTIONS = [
    ("2026-01-01T09:00", None, "", "RRULE"),
    ("", None, "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT", "RRULE"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYFOO=1;COUNT=3", "BYFOO"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;FREQ=WEEKLY;COUNT=3", "FREQ"),
    ("2026-01-01T09:00", None,
     "FREQ=DAILY;COUNT=3;UNTIL=20260110T090000", "COUNT"),
    ("03/04/2026", None, "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("2026-02-30T09:00", None, "FREQ=DAILY;COUNT=3", "DTSTART"),
    ("2026-01-01T09:00", "Nowhere/Special",
     "FREQ=DAILY;COUNT=3", "TZID"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=999999999", "COUNT"),
    ("2026-01-01T09:00", None,
     "FREQ=DAILY;BYHOUR=" + ",".join(["1"] * 400) + ";COUNT=3",
     "BYHOUR"),
    ("2026-01-01T09:00", "Asia/Jakarta",
     "FREQ=DAILY;UNTIL=20260110T090000", "UNTIL"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYSECOND=60;COUNT=3",
     "BYSECOND"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;INTERVAL=0;COUNT=3",
     "INTERVAL"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYDAY=54MO;COUNT=3",
     "BYDAY"),
    ("2026-01-01T09:00", None, "FREQ=MONTHLY;BYDAY=0MO;COUNT=3",
     "BYDAY"),
    ("2026-01-01T09:00", None,
     "FREQ=DAILY;INTERVAL=999999999;COUNT=3", "INTERVAL"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;INTERVAL=-2;COUNT=3",
     "INTERVAL"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=-3", "COUNT"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;BYMONTHDAY=-32;COUNT=3",
     "BYMONTHDAY"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=3\x00", "COUNT"),
    ("2026-01-01T09:00", None, "FREQ=DAILY;COUNT=\u0663", "COUNT"),
    ("2026-01-01T09:00", None, "FREQ=YEARLY;BYEASTER=367;COUNT=2",
     "BYEASTER"),
]


def run_battery():
    proc = subprocess.run(
        ["node", str(ROOT / "tests" / "attack_battery.js")],
        capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise AssertionError("attack battery runner failed: "
                             + proc.stderr)
    return json.loads(proc.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class AttackBattery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.output = run_battery()

    def test_every_attack_holds_in_the_browser_engine(self):
        battery = self.output["battery"]
        self.assertEqual(battery["total"], 39)
        failures = [row for row in battery["rows"] if not row["pass"]]
        self.assertEqual(failures, [])
        self.assertEqual(battery["passed"], battery["total"])

    def test_battery_covers_the_judging_classes(self):
        names = {row["name"] for row in self.output["battery"]["rows"]}
        for required in ("Empty rule", "Malformed part",
                         "Ambiguous date", "Huge COUNT",
                         "Legal but enormous", "Spring forward gap",
                         "Fall back overlap",
                         "Pattern that cannot occur",
                         "ICS round trip, byte for byte"):
            self.assertIn(required, names)

    def test_browser_export_reads_back_in_python(self):
        # The zoned schedule with EXDATE and RDATE across the gap.
        schedule = parse_ics(self.output["exports"][0])
        starts = [item.start.isoformat()
                  for item in expand(schedule, limit=60).occurrences]
        self.assertEqual(starts, [
            "2026-03-06T02:30:00-05:00",
            "2026-03-07T02:30:00-05:00",
            "2026-03-10T02:30:00-04:00",
            "2026-03-11T02:30:00-04:00",
            "2026-03-12T02:30:00-04:00",
        ])

    def test_every_browser_export_parses_and_expands(self):
        for text in self.output["exports"]:
            with self.subTest(export=text.splitlines()[5]):
                result = expand(parse_ics(text), limit=60)
                self.assertTrue(result.occurrences)


class PythonEngineSameRejections(unittest.TestCase):
    def test_named_parts_match_the_battery(self):
        for dtstart, tzid, rrule, part in REJECTIONS:
            with self.subTest(rrule=rrule or dtstart):
                with self.assertRaises(RepriseError) as caught:
                    build_schedule(dtstart, rrule, tzid)
                self.assertEqual(caught.exception.part, part)


if __name__ == "__main__":
    unittest.main()
