"""CLI and web surface tests, run the way a judge would run them."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from reprise.cli import main
from reprise.errors import RepriseError
from reprise.web import expand_payload


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class Cli(unittest.TestCase):
    def test_expand_text_and_explain(self):
        code, out, _ = run_cli([
            "expand", "--dtstart", "2026-01-30T09:00", "--tz",
            "Asia/Jakarta", "--rrule", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=2",
            "--explain"])
        self.assertEqual(code, 0)
        self.assertIn("2026-01-30T09:00:00+07:00", out)
        self.assertIn("Trace", out)

        code, out, err = run_cli([
            "expand", "--dtstart", "2026-01-01T09:00", "--rrule",
            "FREQ=YEARLY;INTERVAL=100000;COUNT=5"])
        self.assertEqual(code, 0)
        self.assertIn("2026-01-01", out)
        self.assertIn("edge of the supported window", err)
        # An impossible pattern with an RDATE prints the RDATE and
        # must not claim no occurrence was found.
        code, out, err = run_cli([
            "expand", "--dtstart", "2026-01-01T09:00", "--rrule",
            "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=2",
            "--rdate", "2026-06-01T09:00"])
        self.assertEqual(code, 0)
        self.assertIn("2026-06-01", out)
        self.assertIn("no further occurrence", err)
        self.assertNotIn("no occurrence found", err)

    def test_expand_json_shape(self):
        code, out, _ = run_cli([
            "expand", "--dtstart", "20261219T090000", "--rrule",
            "FREQ=DAILY;COUNT=2", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(len(payload["occurrences"]), 2)
        self.assertEqual(payload["rule"], "FREQ=DAILY;COUNT=2")

    def test_invalid_input_exit_2_named_error(self):
        code, _, err = run_cli([
            "expand", "--dtstart", "20261219T090000", "--rrule",
            "FREQ=MONTHLY;BYWEEKNO=20;COUNT=2"])
        self.assertEqual(code, 2)
        self.assertIn("BYWEEKNO", err)

        root = Path(__file__).resolve().parent.parent
        code, out, err = run_cli([
            "conflicts", "--ics",
            str(root / "examples" / "weekly-sync.ics"),
            "--ics2", str(root / "examples" / "focus-block.ics"),
            "--duration", "60", "--limit", "1"])
        self.assertEqual(code, 0)
        self.assertIn("truncated at --limit 1", err)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "in.ics"
            target = Path(tmp) / "out.ics"
            source.write_text(
                "BEGIN:VCALENDAR\n"
                "BEGIN:VEVENT\nSUMMARY:Pay, day; rent\n"
                "DTSTART;TZID=America/New_York:20261030T013000\n"
                "RRULE:FREQ=DAILY;COUNT=1\n"
                "RDATE:20261101T063000Z\nEND:VEVENT\n"
                "BEGIN:VEVENT\nSUMMARY:Other\n"
                "DTSTART:20261102T090000\n"
                "RRULE:FREQ=DAILY;COUNT=1\nEND:VEVENT\n"
                "END:VCALENDAR\n", encoding="utf-8")
            code, out, err = run_cli([
                "expand", "--ics", str(source),
                "--ics-out", str(target)])
            self.assertEqual(code, 0, err)
            written = target.read_text(encoding="utf-8")
            # SUMMARY text is escaped, and the second fall back
            # occurrence is written in UTC, fold preserved.
            self.assertIn("SUMMARY:Pay\\, day\\; rent", written)
            self.assertIn("DTSTART:20261101T063000Z", written)
        with mock.patch.object(sys, "stdin",
                               io.StringIO("x" * 1_000_001)):
            code, out, err = run_cli(["expand", "--ics", "-"])
        self.assertEqual(code, 2)
        self.assertIn("limit is 1000000", err)

    def test_next_and_check(self):
        code, out, _ = run_cli([
            "next", "--dtstart", "20261219T090000", "--rrule",
            "FREQ=WEEKLY;COUNT=4", "--after", "2026-12-25T00:00:00"])
        self.assertEqual(code, 0)
        self.assertIn("2026-12-26", out)
        code, out, _ = run_cli([
            "check", "--dtstart", "20261219T090000", "--rrule",
            "FREQ=WEEKLY;COUNT=4"])
        self.assertEqual(code, 0)
        self.assertIn("valid schedule", out)


class WebPayload(unittest.TestCase):
    def test_expand_payload_happy_path(self):
        body = expand_payload({
            "dtstart": "2026-03-06T02:30", "tzid": "America/New_York",
            "rrule": "FREQ=DAILY;COUNT=4", "limit": 10})
        self.assertEqual(len(body["occurrences"]), 4)
        self.assertTrue(any(e["reason"] == "DST_GAP" for e in body["trace"]))

    def test_payload_type_checks(self):
        for payload in (
            {"dtstart": 5, "rrule": "FREQ=DAILY"},
            {"dtstart": "20261219T090000"},
            {"dtstart": "20261219T090000", "rrule": "FREQ=DAILY",
             "limit": "many"},
            {"dtstart": "20261219T090000", "rrule": "FREQ=DAILY",
             "exdates": [123]},
            "not an object",
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(RepriseError):
                    expand_payload(payload)

    def test_limit_out_of_range_is_rejected_by_name(self):
        for limit in (0, -5, 501, 999999):
            with self.subTest(limit=limit):
                with self.assertRaises(RepriseError) as caught:
                    expand_payload({
                        "dtstart": "20261219T090000", "rrule": "FREQ=DAILY",
                        "limit": limit})
                self.assertIn("limit", str(caught.exception))
        body = expand_payload({
            "dtstart": "20261219T090000", "rrule": "FREQ=DAILY",
            "limit": 500})
        self.assertEqual(len(body["occurrences"]), 500)


if __name__ == "__main__":
    unittest.main()
