"""Command line interface. Exit code 0 means success, 2 means the input
was rejected with a named error printed to stderr. Nothing here tracebacks
on user input."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import conflicts, expand, explain_candidate, next_after
from .errors import RepriseError
from .ics import schedule_to_ics
from .parser import (build_schedule, parse_datetime_value, parse_ics,
                     parse_ics_events)

EXAMPLE = (
    "example: python3 -m reprise expand --dtstart 20261219T090000 "
    "--tz Asia/Jakarta --rrule 'FREQ=WEEKLY;BYDAY=SA;COUNT=4' --explain"
)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except RepriseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reprise",
        description="Reprise: a recurrence rule engine that explains "
                    "every date it accepts or rejects.",
        epilog=EXAMPLE,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    expand_cmd = sub.add_parser("expand", help="expand a rule into dates")
    _schedule_args(expand_cmd)
    expand_cmd.add_argument("--limit", type=int, default=100)
    expand_cmd.add_argument("--explain", action="store_true",
                            help="also print the per-candidate trace")
    expand_cmd.add_argument("--json", action="store_true")
    expand_cmd.add_argument("--trace-limit", type=int, default=500,
                            help="trace entries to print with --explain")
    expand_cmd.add_argument("--ics-out", metavar="FILE",
                            help="also write occurrences as an .ics file")
    expand_cmd.add_argument(
        "--ics-rule-out", metavar="FILE",
        help="also write the schedule itself (DTSTART, RRULE, EXDATE, "
             "RDATE) as a canonical .ics file that reads back exactly")
    expand_cmd.set_defaults(handler=_cmd_expand)

    why_cmd = sub.add_parser(
        "why", help="why is this date kept or dropped")
    _schedule_args(why_cmd)
    why_cmd.add_argument("--date", required=True,
                         help="candidate such as 2026-02-20T09:00")
    why_cmd.add_argument("--json", action="store_true")
    why_cmd.set_defaults(handler=_cmd_why)

    next_cmd = sub.add_parser("next", help="first occurrence after a moment")
    _schedule_args(next_cmd)
    next_cmd.add_argument("--after", required=True,
                          help="moment such as 2026-12-25T00:00:00+07:00")
    next_cmd.add_argument("--json", action="store_true")
    next_cmd.set_defaults(handler=_cmd_next)

    check_cmd = sub.add_parser("check", help="validate a rule and summarise it")
    _schedule_args(check_cmd)
    check_cmd.set_defaults(handler=_cmd_check)

    conflict_cmd = sub.add_parser(
        "conflicts", help="overlaps between two schedules")
    conflict_cmd.add_argument("--ics", required=True, help="first .ics file")
    conflict_cmd.add_argument("--ics2", required=True, help="second .ics file")
    conflict_cmd.add_argument("--duration", type=int, default=60,
                              help="minutes each occurrence lasts")
    conflict_cmd.add_argument("--limit", type=int, default=200)
    conflict_cmd.add_argument("--json", action="store_true")
    conflict_cmd.set_defaults(handler=_cmd_conflicts)

    serve_cmd = sub.add_parser("serve", help="run the web timeline")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8765)
    serve_cmd.set_defaults(handler=_cmd_serve)
    return parser


def _schedule_args(cmd) -> None:
    cmd.add_argument("--dtstart", help="20261219T090000 or 2026-12-19T09:00")
    cmd.add_argument("--tz", help="IANA zone such as America/New_York")
    cmd.add_argument("--rrule", help="for example FREQ=MONTHLY;BYDAY=-1FR")
    cmd.add_argument("--exdate", action="append", default=[],
                     help="excluded date-time, repeatable")
    cmd.add_argument("--rdate", action="append", default=[],
                     help="added date-time, repeatable")
    cmd.add_argument("--ics", help="read VEVENTs from this .ics file, "
                                   "or - for stdin; expand prints each "
                                   "event under its SUMMARY name")


def _schedule_from(args):
    if getattr(args, "ics", None):
        if args.dtstart or args.rrule or args.tz or args.exdate or args.rdate:
            raise RepriseError(
                "--ics cannot be combined with --dtstart, --rrule, --tz, "
                "--exdate, or --rdate", part="arguments")
        text = _read_stdin() if args.ics == "-" else _read_file(args.ics)
        return parse_ics(text)
    if not args.dtstart or not args.rrule:
        raise RepriseError(
            "give --dtstart and --rrule, or --ics FILE. " + EXAMPLE,
            part="arguments",
        )
    return build_schedule(args.dtstart, args.rrule, tzid=args.tz,
                          exdate_texts=args.exdate, rdate_texts=args.rdate)


MAX_ICS_BYTES = 1_000_000


def _read_stdin() -> str:
    """Read stdin with the same cap a file gets, never unbounded."""
    text = sys.stdin.read(MAX_ICS_BYTES + 1)
    if len(text) > MAX_ICS_BYTES:
        raise RepriseError(
            f"stdin is over {MAX_ICS_BYTES} characters, "
            f"limit is {MAX_ICS_BYTES}",
            part="ics")
    return text


def _read_file(path: str) -> str:
    try:
        size = Path(path).stat().st_size
        if size > MAX_ICS_BYTES:
            raise RepriseError(
                f"{path} is {size} bytes, limit is {MAX_ICS_BYTES}",
                part="ics")
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise RepriseError(f"cannot read {path}: {exc.strerror}",
                           part="ics") from exc
    except UnicodeDecodeError as exc:
        raise RepriseError(f"{path} is not UTF-8 text", part="ics") from exc


def _warn_end(result, limit: int) -> None:
    """Say plainly on stderr why the list stopped, when it did."""
    if result.end_reason == "limit":
        print(f"... stopped at --limit {limit}, more occurrences "
              "exist", file=sys.stderr)
    elif result.end_reason == "no_occurrence":
        if result.occurrences:
            print("... no further occurrence can occur on the "
                  "INTERVAL grid, stopped scanning; the occurrences "
                  "above are complete", file=sys.stderr)
        else:
            print("... no occurrence found: the pattern cannot occur "
                  "on the INTERVAL grid, stopped scanning",
                  file=sys.stderr)
    elif result.end_reason == "window_end":
        print("... stopped at the edge of the supported window "
              "(year 9999) before the series ended, so more "
              "occurrences may exist beyond it", file=sys.stderr)


def _cmd_expand(args) -> int:
    if getattr(args, "ics", None):
        if args.dtstart or args.rrule or args.tz or args.exdate \
                or args.rdate:
            raise RepriseError(
                "--ics cannot be combined with --dtstart, --rrule, "
                "--tz, --exdate, or --rdate", part="arguments")
        text = _read_stdin() if args.ics == "-" else _read_file(args.ics)
        events = parse_ics_events(text)
        if len(events) > 1:
            return _cmd_expand_events(args, events)
    schedule = _schedule_from(args)
    result = expand(schedule, limit=args.limit,
                    trace_limit=args.trace_limit if args.explain else 0)
    if args.ics_out:
        _write_ics(args.ics_out, schedule, result)
    if args.ics_rule_out:
        _write_text(args.ics_rule_out, schedule_to_ics(schedule),
                    part="ics-rule-out")
    if args.json:
        payload = result.to_dict()
        payload["rule"] = schedule.rule.describe()
        payload["dtstart"] = schedule.dtstart.isoformat()
        payload["tzid"] = schedule.tzid
        print(json.dumps(payload, indent=2))
        return 0
    for occurrence in result.occurrences:
        notes = f"  ({'; '.join(occurrence.notes)})" if occurrence.notes else ""
        print(f"{occurrence.start.isoformat()}  {occurrence.source}{notes}")
    _warn_end(result, args.limit)
    if args.explain:
        print("\nTrace, why each candidate was accepted or rejected:")
        for entry in result.trace:
            mark = "keep" if entry.status == "accepted" else "drop"
            print(f"  {mark}  {entry.candidate}  [{entry.reason}] "
                  f"{entry.detail}")
        if result.trace_truncated:
            print("  ... trace truncated, raise it with --trace-limit",
                  file=sys.stderr)
    return 0


def _cmd_expand_events(args, events) -> int:
    if args.ics_rule_out:
        raise RepriseError(
            "--ics-rule-out writes one schedule; this file holds "
            f"{len(events)} events, split it or drop the flag",
            part="ics-rule-out")
    results = []
    for summary, schedule in events:
        result = expand(schedule, limit=args.limit,
                        trace_limit=args.trace_limit
                        if args.explain else 0)
        results.append((summary, schedule, result))
    if args.ics_out:
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
                 "PRODID:-//Reprise//Occurrences//EN"]
        for summary, schedule, result in results:
            for occurrence in result.occurrences:
                lines += _occurrence_lines(occurrence, summary, schedule)
        lines.append("END:VCALENDAR")
        _write_text(args.ics_out, "\r\n".join(lines) + "\r\n",
                    part="ics-out")
    if args.json:
        payload = {"events": []}
        for summary, schedule, result in results:
            entry = result.to_dict()
            entry["summary"] = summary
            entry["rule"] = schedule.rule.describe()
            entry["dtstart"] = schedule.dtstart.isoformat()
            entry["tzid"] = schedule.tzid
            payload["events"].append(entry)
        print(json.dumps(payload, indent=2))
        return 0
    for index, (summary, schedule, result) in enumerate(results, 1):
        if index > 1:
            print()
        print(f"Event {index} of {len(results)}: "
              f"{summary or '(no SUMMARY)'}")
        for occurrence in result.occurrences:
            notes = (f"  ({'; '.join(occurrence.notes)})"
                     if occurrence.notes else "")
            print(f"{occurrence.start.isoformat()}  "
                  f"{occurrence.source}{notes}")
        _warn_end(result, args.limit)
        if args.explain:
            print("\nTrace, why each candidate was accepted or "
                  "rejected:")
            for entry in result.trace:
                mark = "keep" if entry.status == "accepted" else "drop"
                print(f"  {mark}  {entry.candidate}  "
                      f"[{entry.reason}] {entry.detail}")
            if result.trace_truncated:
                print("  ... trace truncated, raise it with "
                      "--trace-limit", file=sys.stderr)
    return 0


def _cmd_why(args) -> int:
    schedule = _schedule_from(args)
    candidate = parse_datetime_value(args.date, part="date")
    if not hasattr(candidate, "hour"):
        from datetime import datetime

        candidate = datetime(candidate.year, candidate.month, candidate.day)
    answer = explain_candidate(schedule, candidate)
    if args.json:
        print(json.dumps(answer, indent=2))
    else:
        mark = "keep" if answer["status"] == "accepted" else "drop"
        print(f"{mark}  {answer['candidate']}  [{answer['reason']}] "
              f"{answer['detail']}")
        print(f"      {answer['explanation']}")
    return 0


_occurrence_counter = [0]


def _escape_text(text: str) -> str:
    """Escape an iCalendar TEXT value (RFC 5545 section 3.3.11)."""
    return (text.replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\r\n", "\\n")
            .replace("\n", "\\n")
            .replace("\r", "\\n"))


def _occurrence_lines(occurrence, summary=None, schedule=None) -> list:
    from datetime import timezone
    from zoneinfo import ZoneInfo

    _occurrence_counter[0] += 1
    number = _occurrence_counter[0]
    start = occurrence.start
    if schedule is not None and schedule.tzid:
        zone = ZoneInfo(schedule.tzid)
        if start.tzinfo is None:
            # Floating value read as wall time in the schedule zone.
            stamp = f"DTSTART;TZID={schedule.tzid}:" \
                + start.strftime("%Y%m%dT%H%M%S")
        else:
            wall = start.astimezone(zone).replace(tzinfo=None)
            if wall.replace(tzinfo=zone, fold=0).astimezone(
                    timezone.utc) == start.astimezone(timezone.utc):
                stamp = f"DTSTART;TZID={schedule.tzid}:" \
                    + wall.strftime("%Y%m%dT%H%M%S")
            else:
                # The second occurrence of a fall back overlap: no
                # wall spelling in this zone names that instant,
                # so write it in UTC instead of losing the fold.
                stamp = "DTSTART:" + start.astimezone(
                    timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    elif start.tzinfo is not None:
        stamp = "DTSTART:" + start.astimezone(
            timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    elif schedule is not None and schedule.is_date:
        stamp = "DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d")
    else:
        stamp = "DTSTART:" + start.strftime("%Y%m%dT%H%M%S")
    name = _escape_text(summary or "Reprise occurrence")
    return ["BEGIN:VEVENT", f"UID:reprise-{number}@reprise.local",
            stamp, f"SUMMARY:{name} ({occurrence.source})",
            "END:VEVENT"]


def _write_ics(path: str, schedule, result) -> None:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//Reprise//Occurrences//EN"]
    for occurrence in result.occurrences:
        lines += _occurrence_lines(occurrence, schedule=schedule)
    lines.append("END:VCALENDAR")
    _write_text(path, "\r\n".join(lines) + "\r\n", part="ics-out")


def _write_text(path: str, text: str, part: str) -> None:
    try:
        Path(path).write_text(text, encoding="utf-8")
    except OSError as exc:
        raise RepriseError(f"cannot write {path}: {exc.strerror}",
                           part=part) from exc


def _cmd_next(args) -> int:
    schedule = _schedule_from(args)
    after = parse_datetime_value(args.after, part="after")
    if not hasattr(after, "hour"):
        raise RepriseError("--after needs a date-time, not only a date",
                           part="after")
    found = next_after(schedule, after)
    if args.json:
        print(json.dumps(
            {"next": found.to_dict() if found else None}, indent=2))
    elif found:
        print(found.start.isoformat())
    else:
        print("no further occurrence, the series has ended")
    return 0


def _cmd_check(args) -> int:
    schedule = _schedule_from(args)
    result = expand(schedule, limit=5, trace_limit=0)
    print("valid schedule")
    print(f"  discipline subset: FREQ={schedule.rule.freq}")
    print(f"  dtstart: {schedule.dtstart.isoformat()}"
          f"{' ' + schedule.tzid if schedule.tzid else ''}")
    print(f"  rule: {schedule.rule.describe()}")
    print(f"  exdates: {len(schedule.exdates)}, "
          f"rdates: {len(schedule.rdates)}")
    print("  first occurrences:")
    for occurrence in result.occurrences:
        print(f"    {occurrence.start.isoformat()}")
    return 0


def _cmd_conflicts(args) -> int:
    if args.ics == "-" and args.ics2 == "-":
        raise RepriseError("only one of --ics and --ics2 can be stdin",
                           part="arguments")
    first = parse_ics(_read_stdin() if args.ics == "-"
                      else _read_file(args.ics))
    second = parse_ics(_read_stdin() if args.ics2 == "-"
                       else _read_file(args.ics2))
    found = conflicts(first, second, duration_minutes=args.duration,
                      limit=args.limit)
    for label, schedule in (("first", first), ("second", second)):
        probe = expand(schedule, limit=args.limit, trace_limit=0)
        if probe.end_reason == "limit":
            print(f"... warning: the {label} schedule was truncated "
                  f"at --limit {args.limit}, so conflicts beyond "
                  "that range are not shown", file=sys.stderr)
    if args.json:
        print(json.dumps({"conflicts": found}, indent=2))
    elif found:
        for item in found:
            print(f"conflict: {item['first']} overlaps {item['second']} "
                  f"({item['duration_minutes']} minutes each)")
    else:
        print("no conflicts in the expanded range")
    return 0


def _cmd_serve(args) -> int:
    if not 1 <= args.port <= 65535:
        raise RepriseError("port must be 1 to 65535", part="port")
    from .web import serve

    try:
        serve(args.host, args.port)
    except OSError as exc:
        raise RepriseError(
            f"cannot serve on {args.host}:{args.port}: {exc.strerror or exc}",
            part="serve") from exc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
