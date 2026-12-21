"""Adversarial upgrade suite, 19 Dec 2026.

Every test here exists because an audit found the behaviour broken,
untested, or claimed in the README without proof. Mutation targets:
conflicts returning nothing, BYMINUTE or BYSECOND ignored, WKST
ignored, INTERVAL ignored, next_after using >=, trace labels swapped,
source labels flattened, DTSTART_NOT_MATCHING deleted.
"""

import io
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

from reprise.cli import main
from reprise.engine import conflicts, expand, explain_candidate, next_after
from reprise.errors import RepriseError
from reprise.parser import build_schedule, parse_datetime_value, parse_ics, parse_rrule
from reprise.web import Handler, expand_payload, why_payload


def starts(schedule, limit=50):
    return [item.start.isoformat()
            for item in expand(schedule, limit=limit, trace_limit=0).occurrences]


class OffsetAndZoneTruth(unittest.TestCase):
    def test_offset_dtstart_is_normalised_to_utc_not_relabelled(self):
        schedule = build_schedule("2026-12-19T09:00:00+07:00",
                                  "FREQ=DAILY;COUNT=2")
        self.assertEqual(starts(schedule),
                         ["2026-12-19T02:00:00+00:00",
                          "2026-12-20T02:00:00+00:00"])

    def test_negative_offset_dtstart(self):
        schedule = build_schedule("2026-12-19T09:00:00-05:00",
                                  "FREQ=DAILY;COUNT=1")
        self.assertEqual(starts(schedule), ["2026-12-19T14:00:00+00:00"])

    def test_unreal_offset_rejected(self):
        for text in ("2026-12-19T09:00:00+14:59",
                     "2026-12-19T09:00:00+15:00",
                     "2026-12-19T09:00:00-13:00"):
            with self.subTest(text=text):
                with self.assertRaises(RepriseError):
                    build_schedule(text, "FREQ=DAILY;COUNT=1")

    def test_exdate_tzid_in_ics_is_honoured(self):
        ics = ("BEGIN:VEVENT\n"
               "DTSTART;TZID=Asia/Jakarta:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=3\n"
               "EXDATE;TZID=America/New_York:20261220T090000\n"
               "END:VEVENT")
        # 09:00 New York is 21:00 Jakarta, so nothing is removed.
        self.assertEqual(len(starts(parse_ics(ics))), 3)

    def test_exdate_tzid_matching_instant_removes(self):
        ics = ("BEGIN:VEVENT\n"
               "DTSTART;TZID=Asia/Jakarta:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=3\n"
               "EXDATE;TZID=America/New_York:20261219T210000\n"
               "END:VEVENT")
        # 21:00 New York on 19 Dec is 09:00 Jakarta on 20 Dec.
        days = [item[8:10] for item in starts(parse_ics(ics))]
        self.assertEqual(days, ["19", "21"])

    def test_rdate_tzid_in_ics_is_honoured(self):
        ics = ("BEGIN:VEVENT\n"
               "DTSTART;TZID=Asia/Jakarta:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=1\n"
               "RDATE;TZID=America/New_York:20261225T090000\n"
               "END:VEVENT")
        result = starts(parse_ics(ics))
        self.assertIn("2026-12-25T09:00:00-05:00", result)

    def test_unknown_exdate_tzid_rejected(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\n"
               "EXDATE;TZID=Zona/Ngawur:20261220T090000\nEND:VEVENT")
        with self.assertRaises(RepriseError):
            parse_ics(ics)

    def test_apia_skipped_day(self):
        schedule = build_schedule("2011-12-29T09:00", "FREQ=DAILY;COUNT=3",
                                  tzid="Pacific/Apia")
        self.assertEqual(starts(schedule),
                         ["2011-12-29T09:00:00-10:00",
                          "2011-12-31T09:00:00+14:00",
                          "2012-01-01T09:00:00+14:00"])

    def test_lord_howe_half_hour_gap(self):
        schedule = build_schedule("2026-10-03T02:15", "FREQ=DAILY;COUNT=3",
                                  tzid="Australia/Lord_Howe")
        self.assertEqual(starts(schedule),
                         ["2026-10-03T02:15:00+10:30",
                          "2026-10-05T02:15:00+11:00",
                          "2026-10-06T02:15:00+11:00"])

    def test_kathmandu_quarter_hour_offset(self):
        schedule = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=1",
                                  tzid="Asia/Kathmandu")
        self.assertEqual(starts(schedule), ["2026-01-01T09:00:00+05:45"])


class HostileBounds(unittest.TestCase):
    def test_giant_integer_digits_named_error_not_traceback(self):
        giant = "9" * 5000
        for rule in (f"FREQ=DAILY;COUNT={giant}",
                     f"FREQ=DAILY;INTERVAL={giant}",
                     f"FREQ=MONTHLY;BYMONTHDAY={giant}"):
            with self.subTest(rule=rule[:30]):
                with self.assertRaises(RepriseError):
                    parse_rrule(rule)

    def test_unicode_digits_rejected(self):
        with self.assertRaises(RepriseError):
            build_schedule("٢٠٢٦-١٢-١٩T٠٩:٠٠", "FREQ=DAILY;COUNT=2")
        with self.assertRaises(RepriseError):
            parse_rrule("FREQ=DAILY;COUNT=٢")

    def test_every_second_of_a_year_is_streamed_not_built(self):
        hours = ",".join(str(i) for i in range(24))
        minutes = ",".join(str(i) for i in range(60))
        seconds = ",".join(str(i) for i in range(60))
        rule = (f"FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;BYHOUR={hours};"
                f"BYMINUTE={minutes};BYSECOND={seconds};BYSETPOS=-1;COUNT=1")
        began = time.monotonic()
        result = expand(build_schedule("2026-01-01T00:00:00", rule),
                        limit=5, trace_limit=500)
        self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual([o.start.isoformat() for o in result.occurrences],
                         ["2026-12-31T23:59:59"])

    def test_impossible_pattern_end_reason_is_honest(self):
        result = expand(build_schedule(
            "2026-01-01T09:00", "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3"),
            limit=5, trace_limit=0)
        self.assertEqual(result.occurrences, [])
        self.assertEqual(result.end_reason, "no_occurrence")

    def test_trace_limit_zero_does_not_claim_truncation(self):
        result = expand(build_schedule("2026-01-01T09:00",
                                       "FREQ=DAILY;COUNT=3"),
                        limit=5, trace_limit=0)
        self.assertFalse(result.trace_truncated)
        self.assertEqual(result.end_reason, "count")


class IcsStrictness(unittest.TestCase):
    def test_garbage_outside_vevent_rejected(self):
        ics = ("INI BUKAN ICS\nBEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        with self.assertRaises(RepriseError):
            parse_ics(ics)

    def test_cancelled_event_rejected_by_name(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\nSTATUS:CANCELLED\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        with self.assertRaises(RepriseError) as caught:
            parse_ics(ics)
        self.assertIn("CANCELLED", str(caught.exception))

    def test_recurrence_id_rejected_by_name(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RECURRENCE-ID:20261220T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        with self.assertRaises(RepriseError):
            parse_ics(ics)

    def test_duplicate_parameter_rejected(self):
        ics = ("BEGIN:VEVENT\n"
               "DTSTART;TZID=Zona/Ngawur;TZID=Asia/Jakarta:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        with self.assertRaises(RepriseError):
            parse_ics(ics)

    def test_unknown_parameter_on_rrule_rejected(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE;VALUE=TEXT:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        with self.assertRaises(RepriseError):
            parse_ics(ics)

    def test_empty_exdate_list_rejected(self):
        for line in ("EXDATE:", "EXDATE:20261220T090000,,20261221T090000"):
            ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
                   f"RRULE:FREQ=DAILY;COUNT=3\n{line}\nEND:VEVENT")
            with self.subTest(line=line):
                with self.assertRaises(RepriseError):
                    parse_ics(ics)

    def test_valarm_dtstart_is_not_the_event_dtstart(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\nBEGIN:VALARM\n"
               "TRIGGER:-PT15M\nEND:VALARM\nEND:VEVENT")
        self.assertEqual(len(starts(parse_ics(ics))), 2)

    def test_bom_before_vevent_accepted(self):
        ics = ("\ufeffBEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT")
        self.assertEqual(len(starts(parse_ics(ics))), 2)


class MutationKillers(unittest.TestCase):
    def test_conflicts_exact_pairs_and_touching_is_not_overlap(self):
        first = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=2")
        second = build_schedule("2026-01-01T09:30", "FREQ=DAILY;COUNT=2")
        found = conflicts(first, second, duration_minutes=60)
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["first"], "2026-01-01T09:00:00")
        touching = build_schedule("2026-01-01T10:00", "FREQ=DAILY;COUNT=2")
        self.assertEqual(conflicts(first, touching, duration_minutes=60), [])
        # Dense SECONDLY schedules stay fast through the sliding
        # window, and an unbounded pair list is capped by name.
        dense = build_schedule("2026-01-01T09:00:00",
                               "FREQ=SECONDLY;COUNT=10000")
        started = time.perf_counter()
        with self.assertRaises(RepriseError) as caught:
            conflicts(dense, dense, duration_minutes=31 * 24 * 60,
                      limit=10000)
        self.assertEqual(caught.exception.part, "conflicts")
        self.assertLess(time.perf_counter() - started, 5)
        sparse = build_schedule("2026-01-01T09:00:00",
                                "FREQ=SECONDLY;INTERVAL=3600;COUNT=10000")
        started = time.perf_counter()
        self.assertEqual(
            len(conflicts(sparse, sparse, duration_minutes=1,
                          limit=10000)), 10000)
        self.assertLess(time.perf_counter() - started, 5)

    def test_conflicts_awareness_mismatch_rejected(self):
        aware = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=2",
                               tzid="Asia/Jakarta")
        floating = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=2")
        with self.assertRaises(RepriseError):
            conflicts(aware, floating)

    def test_byminute_and_bysecond_expand(self):
        schedule = build_schedule(
            "2026-01-01T09:00:00",
            "FREQ=DAILY;BYMINUTE=0,30;BYSECOND=0,45;COUNT=4")
        self.assertEqual(starts(schedule),
                         ["2026-01-01T09:00:00", "2026-01-01T09:00:45",
                          "2026-01-01T09:30:00", "2026-01-01T09:30:45"])

    def test_wkst_changes_weekly_interval_grid(self):
        base = "FREQ=WEEKLY;INTERVAL=2;BYDAY=SA,SU;COUNT=4"
        monday = starts(build_schedule("2026-12-23T09:00",
                                       base + ";WKST=MO"))
        sunday = starts(build_schedule("2026-12-23T09:00",
                                       base + ";WKST=SU"))
        self.assertEqual(monday[:2], ["2026-12-26T09:00:00",
                                      "2026-12-27T09:00:00"])
        self.assertEqual(sunday[:2], ["2026-12-26T09:00:00",
                                      "2027-01-03T09:00:00"])
        self.assertNotEqual(monday, sunday)

    def test_monthly_and_yearly_interval(self):
        monthly = build_schedule("2026-01-15T09:00",
                                 "FREQ=MONTHLY;INTERVAL=3;COUNT=3")
        self.assertEqual([s[5:7] for s in starts(monthly)],
                         ["01", "04", "07"])
        yearly = build_schedule("2026-06-15T09:00",
                                "FREQ=YEARLY;INTERVAL=2;COUNT=3")
        self.assertEqual([s[:4] for s in starts(yearly)],
                         ["2026", "2028", "2030"])

    def test_bymonth_limits_monthly(self):
        schedule = build_schedule("2026-01-15T09:00",
                                  "FREQ=MONTHLY;BYMONTH=1,3;COUNT=3")
        self.assertEqual([s[5:7] for s in starts(schedule)],
                         ["01", "03", "01"])

    def test_next_is_strictly_after_and_ends(self):
        schedule = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=3")
        found = next_after(schedule, datetime(2026, 1, 2, 9, 0))
        self.assertEqual(found.start.isoformat(), "2026-01-03T09:00:00")
        self.assertIsNone(next_after(schedule, datetime(2026, 1, 3, 9, 0)))

    def test_next_zone_mismatch_rejected(self):
        aware = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=3",
                               tzid="Asia/Jakarta")
        with self.assertRaises(RepriseError):
            next_after(aware, datetime(2026, 1, 2, 9, 0))

    def test_trace_reasons_are_not_swapped(self):
        schedule = build_schedule(
            "2026-01-01T09:00",
            "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=1")
        result = expand(schedule, limit=5, trace_limit=100)
        by_candidate = {e.candidate: e.reason for e in result.trace}
        # 2 Jan 2026 is a Friday but not the 13th.
        self.assertEqual(by_candidate["2026-01-02T09:00:00"], "BYMONTHDAY")
        # 13 Jan 2026 is the 13th but a Tuesday.
        self.assertEqual(by_candidate["2026-01-13T09:00:00"], "BYDAY")

    def test_source_labels_exact(self):
        schedule = build_schedule("2026-01-01T09:00", "FREQ=DAILY;COUNT=2",
                                  rdate_texts=["2026-02-01T09:00"])
        sources = [o.source for o in expand(schedule, limit=5).occurrences]
        self.assertEqual(sources, ["DTSTART+RRULE", "RRULE", "RDATE"])

    def test_dtstart_not_matching_is_traced(self):
        schedule = build_schedule("2026-01-01T09:00",
                                  "FREQ=MONTHLY;BYDAY=-1FR;COUNT=2")
        result = expand(schedule, limit=5, trace_limit=200)
        reasons = {(e.candidate, e.reason) for e in result.trace}
        self.assertIn(("2026-01-01T09:00:00", "DTSTART_NOT_MATCHING"),
                      reasons)
        # DTSTART entering through RDATE is in the set, so no
        # false DTSTART_NOT_MATCHING row for the same instant.
        via_rdate = build_schedule(
            "2026-01-01T09:00", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=2",
            rdate_texts=["2026-01-01T09:00"])
        rows = {(e.candidate, e.reason)
                for e in expand(via_rdate, limit=5,
                                trace_limit=200).trace}
        self.assertIn(("2026-01-01T09:00:00", "RDATE"), rows)
        self.assertNotIn(("2026-01-01T09:00:00",
                          "DTSTART_NOT_MATCHING"), rows)

    def test_interval_and_count_appear_in_trace(self):
        schedule = build_schedule("2026-12-19T09:00",
                                  "FREQ=WEEKLY;INTERVAL=2;COUNT=2")
        result = expand(schedule, limit=5, trace_limit=200)
        reasons = [e.reason for e in result.trace]
        self.assertIn("INTERVAL", reasons)
        self.assertIn("COUNT", reasons)

    def test_bysetpos_trace_names_position(self):
        schedule = build_schedule(
            "2026-01-01T09:00",
            "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=1")
        result = expand(schedule, limit=5, trace_limit=100)
        details = [e.detail for e in result.trace if e.reason == "BYSETPOS"]
        self.assertTrue(any("position 1 of 22" in d for d in details))

    def test_unsupported_subset_named(self):
        for rule in ("FREQ=MONTHLY;BYWEEKNO=20;COUNT=2",
                     "FREQ=DAILY;BYEASTER=0;COUNT=2",
                     "FREQ=DAILY;BYDAY=2TU;COUNT=2"):
            with self.subTest(rule=rule):
                with self.assertRaises(RepriseError):
                    parse_rrule(rule)


class WhyMode(unittest.TestCase):
    def ask(self, schedule, candidate):
        return explain_candidate(schedule, parse_datetime_value(candidate))

    def test_kept_with_instance_index(self):
        schedule = build_schedule("2026-01-30T09:00",
                                  "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
                                  tzid="Asia/Jakarta")
        answer = self.ask(schedule, "2026-02-27T09:00")
        self.assertEqual(answer["status"], "accepted")
        self.assertEqual(answer["instance"], 2)

    def test_interval_skipped_period(self):
        schedule = build_schedule("2026-12-19T09:00",
                                  "FREQ=WEEKLY;INTERVAL=2;COUNT=3")
        answer = self.ask(schedule, "2026-12-26T09:00")
        self.assertEqual(answer["reason"], "INTERVAL")

    def test_count_exhausted(self):
        schedule = build_schedule("2026-12-19T09:00", "FREQ=DAILY;COUNT=3")
        answer = self.ask(schedule, "2026-12-25T09:00")
        self.assertEqual(answer["reason"], "COUNT")

    def test_dst_gap_and_exdate_and_byhour(self):
        gap = build_schedule("2026-03-06T02:30", "FREQ=DAILY;COUNT=4",
                             tzid="America/New_York")
        self.assertEqual(self.ask(gap, "2026-03-08T02:30")["reason"],
                         "DST_GAP")
        excluded = build_schedule("2026-12-19T09:00", "FREQ=DAILY;COUNT=3",
                                  exdate_texts=["2026-12-20T09:00"])
        self.assertEqual(self.ask(excluded, "2026-12-20T09:00")["reason"],
                         "EXDATE")
        hours = build_schedule("2026-12-19T09:00",
                               "FREQ=DAILY;BYHOUR=9,17;COUNT=4")
        self.assertEqual(self.ask(hours, "2026-12-19T12:00")["reason"],
                         "BYHOUR")

    def test_why_cli_and_web_payload(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["why", "--dtstart", "2026-01-30T09:00",
                         "--tz", "Asia/Jakarta",
                         "--rrule", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
                         "--date", "2026-02-20T09:00"])
        self.assertEqual(code, 0)
        self.assertIn("[BYDAY]", out.getvalue())
        answer = why_payload({
            "dtstart": "2026-01-30T09:00", "tzid": "Asia/Jakarta",
            "rrule": "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
            "candidate": "2026-02-27T09:00"})
        self.assertEqual(answer["status"], "accepted")


class WebAndCliSurface(unittest.TestCase):
    def test_unknown_json_field_rejected(self):
        with self.assertRaises(RepriseError):
            expand_payload({"dtstart": "20261219T090000",
                            "rrule": "FREQ=DAILY", "admin": True})
        # candidate belongs to /api/why; on expand it is rejected
        # by name, never silently ignored.
        with self.assertRaises(RepriseError):
            expand_payload({"dtstart": "20261219T090000",
                            "rrule": "FREQ=DAILY",
                            "candidate": "20261220T090000"})

    def test_exdate_string_cap_enforced(self):
        payload = {"dtstart": "20261219T090000", "rrule": "FREQ=DAILY",
                   "exdates": "\n".join("20261220T090000" for _ in range(101))}
        with self.assertRaises(RepriseError):
            expand_payload(payload)

    def test_cli_ics_cannot_combine_with_dtstart(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["expand", "--ics", "examples/weekly-sync.ics",
                         "--dtstart", "19990101T000000"])
        self.assertEqual(code, 2)
        self.assertIn("--ics cannot be combined", err.getvalue())

    def test_cli_giant_count_exit_2_no_traceback(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["expand", "--dtstart", "20261219T090000",
                         "--rrule", "FREQ=DAILY;COUNT=" + "9" * 5000])
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err.getvalue())

    def test_http_surface(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urllib.request.urlopen(base + "/?x=1", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("frame-ancestors", resp.headers["Content-Security-Policy"])
            # HEAD sends headers only, on API paths too.
            for path, status in (("/api/examples", 200),
                                 ("/api/expand", 405),
                                 ("/missing", 404)):
                head = urllib.request.Request(base + path, method="HEAD")
                try:
                    with urllib.request.urlopen(head, timeout=5) as resp:
                        self.assertEqual(resp.status, status)
                        self.assertEqual(resp.read(), b"")
                except urllib.error.HTTPError as err:
                    self.assertEqual(err.code, status)
                    self.assertEqual(err.read(), b"")
            request = urllib.request.Request(
                base + "/api/expand", method="POST",
                data=json.dumps({"dtstart": "20261219T090000",
                                 "rrule": "FREQ=DAILY;COUNT=2"}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as resp:
                body = json.loads(resp.read())
            self.assertEqual(len(body["occurrences"]), 2)
            self.assertEqual(body["end_reason"], "count")
            giant = urllib.request.Request(
                base + "/api/expand", method="POST",
                data=('{"dtstart":"20261219T090000","rrule":"FREQ=DAILY",'
                      '"limit":' + "9" * 5000 + "}").encode(),
                headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(giant, timeout=5)
            self.assertEqual(caught.exception.code, 400)
            wrong_type = urllib.request.Request(
                base + "/api/expand", method="POST", data=b"{}",
                headers={"Content-Type": "text/plain"})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(wrong_type, timeout=5)
            self.assertEqual(caught.exception.code, 415)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()


class EngineAuditRegressions(unittest.TestCase):
    def test_bysetpos_first_period_counts_from_period_start(self):
        # The RFC 5545 worked example itself.
        schedule = build_schedule(
            "19970904T090000",
            "FREQ=MONTHLY;COUNT=3;BYDAY=TU,WE,TH;BYSETPOS=3",
            tzid="America/New_York")
        self.assertEqual([s[:10] for s in starts(schedule)],
                         ["1997-09-04", "1997-10-07", "1997-11-06"])

    def test_weekly_bymonthday_without_byday(self):
        # RFC 5545 marks BYMONTHDAY not applicable with WEEKLY.
        with self.assertRaises(RepriseError) as caught:
            build_schedule("20260115T090000",
                           "FREQ=WEEKLY;BYMONTHDAY=15;COUNT=4")
        self.assertEqual(caught.exception.part, "BYMONTHDAY")

    def test_weekly_at_calendar_edges(self):
        last = build_schedule("99991231T090000", "FREQ=WEEKLY;COUNT=2")
        result = expand(last, limit=5, trace_limit=0)
        self.assertEqual([o.start.isoformat() for o in result.occurrences],
                         ["9999-12-31T09:00:00"])
        first = build_schedule("00010101T090000",
                               "FREQ=WEEKLY;COUNT=2;WKST=SU")
        self.assertEqual([s[:10] for s in starts(first)],
                         ["0001-01-01", "0001-01-08"])

    def test_next_after_too_far_is_named_not_none(self):
        schedule = build_schedule("20260101T090000", "FREQ=DAILY")
        with self.assertRaises(RepriseError):
            next_after(schedule, datetime(2726, 1, 1, 9, 0))

    def test_until_ending_exactly_at_limit_is_not_truncated(self):
        schedule = build_schedule("20260601T090000",
                                  "FREQ=DAILY;UNTIL=20260603T090000")
        result = expand(schedule, limit=3, trace_limit=0)
        self.assertEqual(len(result.occurrences), 3)
        self.assertFalse(result.truncated)
        self.assertEqual(result.end_reason, "until")

    def test_exdate_rdate_zone_type_must_match_dtstart(self):
        with self.assertRaises(RepriseError):
            build_schedule("20260601T090000", "FREQ=DAILY;COUNT=3",
                           exdate_texts=["20260602T090000Z"])
        with self.assertRaises(RepriseError):
            build_schedule("20260601T090000Z", "FREQ=DAILY;COUNT=3",
                           exdate_texts=["20260602T090000"])
        with self.assertRaises(RepriseError):
            build_schedule("20260601T090000", "FREQ=DAILY;COUNT=3",
                           rdate_texts=["20260605T090000Z"])

    def test_exrule_rejected_by_name(self):
        ics = ("BEGIN:VEVENT\nDTSTART:20261219T090000\n"
               "RRULE:FREQ=DAILY;COUNT=3\n"
               "EXRULE:FREQ=DAILY;COUNT=1\nEND:VEVENT")
        with self.assertRaises(RepriseError) as caught:
            parse_ics(ics)
        self.assertIn("EXRULE", str(caught.exception))
