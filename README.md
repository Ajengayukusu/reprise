# Reprise

**Discipline: Precision, Code Olympics Winter Championship 2026.**

Reprise is a recurrence rule engine that explains itself. Give it an
iCalendar style `DTSTART` and `RRULE`, and it expands the occurrences
*and* shows a decision trace: every candidate date, kept or dropped, with
the exact rule part that decided it. When a calendar series lands on the
wrong day, Reprise tells you why, in rule terms, instead of leaving you to
guess.

Python standard library only. No install step, no accounts, no keys.

![The Reprise web timeline, expanding the last Friday rule](docs/timeline.png)

## Run it in one minute

Run the test suite, the Precision proof:

```bash
python3 -m unittest discover -s tests -v
```

Expand a rule from the command line:

```bash
python3 -m reprise expand --dtstart 2026-01-30T09:00 --tz Asia/Jakarta \
  --rrule 'FREQ=MONTHLY;BYDAY=-1FR;COUNT=6' --explain
```

Open the web timeline:

```bash
python3 -m reprise serve
# then visit http://127.0.0.1:8765/
```

More commands:

```bash
python3 -m reprise expand --ics examples/weekly-sync.ics --json
python3 -m reprise next --dtstart 20261219T090000 --tz Asia/Jakarta \
  --rrule 'FREQ=WEEKLY;COUNT=10' --after 2026-12-25T00:00:00+07:00
python3 -m reprise conflicts --ics examples/weekly-sync.ics \
  --ics2 examples/focus-block.ics --duration 60
python3 -m reprise check --dtstart 20261219T090000 --rrule 'FREQ=DAILY;COUNT=3'
```

Exit code 0 means success. Exit code 2 means the input was rejected, with
the offending part named on stderr, for example
`error: FREQ: FREQ=HOURLY is outside the declared subset, see README`.

## What it does

- Parses `RRULE` strictly: `FREQ=YEARLY|MONTHLY|WEEKLY|DAILY`, `INTERVAL`,
  `COUNT`, `UNTIL`, `BYMONTH`, `BYMONTHDAY` (including negative, so `-1`
  is the last day), `BYDAY` (including ordinals such as `2TU` and `-1FR`),
  `BYSETPOS`, `BYHOUR`, `BYMINUTE`, `BYSECOND`, and `WKST`.
- Expands with real time zones through `zoneinfo`, so a weekly 09:00 in
  `America/New_York` stays 09:00 on the wall clock across daylight saving
  changes while its UTC instant moves.
- Applies `EXDATE` (exclusions win, and a removed instance is not replaced
  to refill `COUNT`) and `RDATE` (additions merge in, duplicates kept once).
- Reads one `VEVENT` from an `.ics` file, including folded lines and
  `TZID` parameters.
- Explains itself: the trace names `BYDAY`, `BYMONTHDAY`, `BYSETPOS`,
  `COUNT`, `UNTIL`, `EXDATE`, `DST_GAP`, and every other deciding part.
- Finds the next occurrence after a moment, and overlaps between two
  schedules.
- Serves a small web timeline with example rules, occurrences, and a
  filterable decision trace.

## Decisions that matter

**Daylight saving.** A generated local time that does not exist, such as
02:30 in New York on the spring forward day, is ignored and does not count
toward `COUNT`, following RFC 5545 section 3.3.10. A local time that
happens twice resolves to its first occurrence. Both cases are named in
the trace and in occurrence notes. Try it:

```bash
python3 -m reprise expand --dtstart 2026-03-06T02:30 \
  --tz America/New_York --rrule 'FREQ=DAILY;COUNT=4' --explain
```

March 8 is dropped as `DST_GAP`, and the series still delivers four real
occurrences: March 6, 7, 9, and 10.

**DTSTART that does not match the rule.** RFC 5545 leaves this undefined,
and its worked examples start at the first matching date. Reprise does the
same and records `DTSTART_NOT_MATCHING` in the trace, rather than
inventing an instance the rule never described.

**Impossible dates are skipped, never moved.** A monthly series on the
31st skips February. A yearly February 29 series fires only in leap years.
Skipped dates do not count toward `COUNT`.

**UNTIL is inclusive**, and its type must match `DTSTART`: a date for a
date start, UTC date-time for a zoned start, floating for a floating
start. Mismatches are rejected by name.

**Hostile input is bounded.** Rule text, list lengths, `COUNT`,
`INTERVAL`, expansion limit, trace length, web request body, and scanning
are all capped. A pattern that cannot occur, such as February 30, stops
and reports `truncated` instead of scanning to year 9999. Ambiguous slash
dates are refused rather than guessed.

## Declared subset and unhandled cases

Reprise implements a declared subset and rejects everything else by name,
never silently:

- `FREQ=HOURLY`, `MINUTELY`, and `SECONDLY` are not supported.
- `BYWEEKNO`, `BYYEARDAY`, and `BYEASTER` are not supported.
- Ordinal `BYDAY` such as `2TU` requires `FREQ=MONTHLY` or `FREQ=YEARLY`.
- One `VEVENT` and one `RRULE` per expansion. Multiple events are refused
  by name. `VTIMEZONE` blocks are not read; zone names come from the IANA
  database through `zoneinfo`.
- Leap seconds are not supported; `BYSECOND=60` is rejected.
- Expansion stops after a century with no occurrence (four centuries for
  `FREQ=YEARLY`) and reports `truncated`, instead of scanning forever.

## Edge cases, named and tested

Every claim above has a test. The suite covers, by name:

- RFC 5545 worked examples, including daily until, every other week,
  weekly Tuesday and Thursday, and monthly first Friday.
- Daylight saving spring forward and fall back in `America/New_York` and
  `Europe/London`, gap instances not counted, ambiguous times first.
- Leap years, month end on the 31st, `BYMONTHDAY=-1`, Friday the 13th,
  `BYSETPOS` first and last weekday, ordinal `BYDAY` in month and year.
- `COUNT` against `UNTIL` inclusivity, `EXDATE` not refilling `COUNT`,
  `RDATE` deduplication, exclusions winning over additions.
- Empty, malformed, huge, and ambiguous input, unknown time zones,
  duplicate rule parts, out of range values, and type mismatched `UNTIL`.
- A parser fuzzer over random and mutated rules: clean named errors only,
  never a crash.
- Property tests against an independent day stepping oracle that shares no
  code with the engine.
- CLI exit codes and JSON shape, web payload type checks and limit
  clamping.

## Ready now / Proof

| Claim | Proof |
| --- | --- |
| Test suite runs with one command | `python3 -m unittest discover -s tests -v` |
| RFC 5545 examples match | `tests/test_rfc_examples.py` |
| DST gap ignored, not counted | `tests/test_dst.py`, and the March 2026 command above |
| Hostile input fails loudly | `tests/test_hostile.py`, exit code 2 from the CLI |
| Trace names the deciding part | `--explain` flag, web Decision trace section |
| No dependencies to install | Standard library imports only, `grep -R "^import" reprise` |
| Web timeline works locally | `python3 -m reprise serve`, then http://127.0.0.1:8765/ |

## How AI tools were used

AI tools were used to design, write, and test this project during the
72 hour window, under the entrant's direction. The concept, lane choice,
declared subset, and daylight saving policy were decided before coding.
Every behaviour claimed here is backed by a test in this repository that
anyone can rerun, and the code is structured so each module can be
explained on its own: `parser.py` rejects, `engine.py` expands and
explains, `cli.py` and `web.py` are thin shells over the same core.

## Layout

```text
reprise/
  parser.py    strict RRULE, date-time, and iCalendar parsing
  engine.py    expansion, decision trace, next, conflicts
  model.py     Rule, Schedule, Occurrence, TraceEntry
  errors.py    named input errors
  cli.py       expand, next, check, conflicts, serve
  web.py       standard library web timeline and JSON API
  static/      timeline page, no external assets
tests/         RFC examples, DST, hostile input, properties, CLI and web
examples/      sample .ics files for the commands above
```
