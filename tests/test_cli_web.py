"""CLI and web surface tests, run the way a judge would run them."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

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
