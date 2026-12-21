"""Multi-event .ics files and the full floating year range.

A calendar file holding several VEVENTs expands each event under
its own SUMMARY name, in the Python engine, the CLI, and the
playground port, with one bad event rejecting the file by event
number. Floating, DATE, and UTC years run 1 to 9999 in the
playground exactly as in Python, with no occurrence emitted
past 9999 or past 2200 in a named zone. Named-zone years stay
1900 to 2200 there and are refused by name outside that; even
inside that range, historical offsets from the browser Intl
data can differ from the IANA database by seconds, so the
Python CLI is the exact answer for historical dates.
"""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from reprise.engine import expand
from reprise.errors import RepriseError
from reprise.parser import parse_ics, parse_ics_events

ROOT = Path(__file__).resolve().parent.parent

MULTI = (
    "BEGIN:VCALENDAR\nVERSION:2.0\n"
    "BEGIN:VEVENT\nSUMMARY:Payday\n"
    "DTSTART;TZID=Asia/Jakarta:20260130T090000\n"
    "RRULE:FREQ=MONTHLY;BYDAY=-1FR;COUNT=3\nEND:VEVENT\n"
    "BEGIN:VEVENT\nSUMMARY:Rent\n"
    "DTSTART:20260131T090000\n"
    "RRULE:FREQ=MONTHLY;COUNT=3\nEND:VEVENT\n"
    "END:VCALENDAR\n"
)


class MultiEventPython(unittest.TestCase):
    def test_each_event_expands_under_its_own_name(self):
        events = parse_ics_events(MULTI)
        self.assertEqual([name for name, _ in events],
                         ["Payday", "Rent"])
        starts = [[occ.start.isoformat()
                   for occ in expand(schedule).occurrences]
                  for _, schedule in events]
        self.assertEqual(starts[0][0], "2026-01-30T09:00:00+07:00")
        self.assertEqual(starts[1], ["2026-01-31T09:00:00",
                                     "2026-03-31T09:00:00",
                                     "2026-05-31T09:00:00"])

    def test_single_entry_point_refuses_multi_by_name(self):
        with self.assertRaises(RepriseError) as caught:
            parse_ics(MULTI)
        self.assertIn("parse_ics_events", str(caught.exception))

    def test_one_bad_event_rejects_file_with_event_named(self):
        bad = MULTI.replace("RRULE:FREQ=MONTHLY;COUNT=3",
                            "RRULE:FREQ=MONTHLY;BYFOO=1;COUNT=3")
        with self.assertRaises(RepriseError) as caught:
            parse_ics_events(bad)
        self.assertIn("event 2 of 2", str(caught.exception))
        self.assertEqual(caught.exception.part, "BYFOO")

    def test_event_cap_is_stated(self):
        one = ("BEGIN:VEVENT\nDTSTART:20260101T090000\n"
               "RRULE:FREQ=DAILY;COUNT=1\nEND:VEVENT\n")
        with self.assertRaises(RepriseError) as caught:
            parse_ics_events(one * 51)
        self.assertIn("limit is 50", str(caught.exception))

    def test_cli_expand_prints_each_event_named(self):
        proc = subprocess.run(
            [sys.executable, "-m", "reprise", "expand",
             "--ics", "-", "--json"],
            input=MULTI, capture_output=True, text=True, timeout=60,
            cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual([e["summary"] for e in payload["events"]],
                         ["Payday", "Rent"])
        self.assertEqual(
            len(payload["events"][0]["occurrences"]), 3)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class PlaygroundYearsAndEvents(unittest.TestCase):
    def run_node(self, script):
        proc = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True,
            timeout=60, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_floating_year_range_matches_python(self):
        out = self.run_node(
            "const m=require('./docs/playground.js');"
            "const a=m.expandPlayground({dtstart:'0001-01-01T09:00',"
            "rrule:'FREQ=DAILY;COUNT=2'});"
            "const b=m.expandPlayground({dtstart:'9999-12-31T09:00',"
            "rrule:'FREQ=DAILY;COUNT=3'});"
            "console.log(JSON.stringify({"
            "a:a.occurrences.map(o=>o.start),"
            "b:b.occurrences.map(o=>o.start),end:b.endReason}))")
        self.assertEqual(out["a"], ["0001-01-01T09:00:00",
                                    "0001-01-02T09:00:00"])
        self.assertEqual(out["b"], ["9999-12-31T09:00:00"])
        self.assertEqual(out["end"], "window_end")
        # No occurrence leaks past 9999, or past 2200 in a named
        # zone, and historical offset seconds are spelled.
        out = self.run_node(
            "const m=require('./docs/playground.js');"
            "const w=m.expandPlayground({dtstart:'9999-12-27T09:00',"
            "rrule:'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;"
            "COUNT=10'});"
            "const e=m.expandPlayground({dtstart:'9999-01-01T09:00',"
            "rrule:'FREQ=YEARLY;BYEASTER=366;COUNT=2'});"
            "const z=m.expandPlayground({dtstart:'2200-12-30T09:00',"
            "tzid:'America/New_York',rrule:'FREQ=DAILY;COUNT=5'});"
            "const h=m.expandPlayground({dtstart:'1970-06-01T09:00',"
            "tzid:'Africa/Monrovia',rrule:'FREQ=DAILY;COUNT=1'});"
            "console.log(JSON.stringify({"
            "w:w.occurrences.map(o=>o.start),wend:w.endReason,"
            "e:e.occurrences.map(o=>o.start),eend:e.endReason,"
            "z:z.occurrences.map(o=>o.start),zend:z.endReason,"
            "h:h.occurrences.map(o=>o.start)}))")
        self.assertEqual(out["w"][-1], "9999-12-31T09:00:00")
        self.assertEqual(out["wend"], "window_end")
        self.assertEqual(out["e"], [])
        self.assertEqual(out["eend"], "window_end")
        self.assertEqual(out["z"], ["2200-12-30T09:00:00-05:00",
                                    "2200-12-31T09:00:00-05:00"])
        self.assertEqual(out["zend"], "window_end")
        self.assertEqual(out["h"], ["1970-06-01T09:00:00-00:44:30"])

    def test_named_zone_year_outside_range_refused_by_name(self):
        out = self.run_node(
            "const m=require('./docs/playground.js');"
            "try{m.expandPlayground({dtstart:'1850-06-15T09:00',"
            "tzid:'America/New_York',rrule:'FREQ=DAILY;COUNT=2'});"
            "console.log(JSON.stringify({error:null}))}"
            "catch(e){console.log(JSON.stringify({error:e.message}))}")
        self.assertIn("1900 to 2200", out["error"])
        self.assertIn("second", out["error"])

    def test_playground_multi_event_matches_python(self):
        out = self.run_node(
            "const m=require('./docs/playground.js');"
            "const r=m.expandPlayground({ics:"
            + json.dumps(MULTI) + "});"
            "console.log(JSON.stringify(r.events.map(e=>({"
            "summary:e.summary,"
            "starts:e.occurrences.map(o=>o.start)}))))")
        self.assertEqual([e["summary"] for e in out],
                         ["Payday", "Rent"])
        self.assertEqual(out[1]["starts"],
                         ["2026-01-31T09:00:00",
                          "2026-03-31T09:00:00",
                          "2026-05-31T09:00:00"])


class ByeasterWording(unittest.TestCase):
    def test_readme_declares_extension_precisely(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("BYEASTER` is not part of RFC 5545", readme)
        self.assertIn("declared extension", readme)
        self.assertIn("191 case differential", readme)
        self.assertIn("14 tests", readme)
        self.assertIn("212 of the 226 tests run", readme)


if __name__ == "__main__":
    unittest.main()
