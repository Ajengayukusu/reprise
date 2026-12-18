# Reprise

**Discipline: Precision, Code Olympics Winter Championship 2026.**

**Recurring schedules go wrong quietly.** Payday lands a week early, a
shift rotation skips a weekend, a 02:30 meeting vanishes on the day the
clocks jump. Every calendar tool will tell you the dates it picked.
Almost none will tell you why the date you expected is not there.

Reprise does. Give it an iCalendar style `DTSTART` and `RRULE`, and it
expands the occurrences *and* shows a decision trace: every candidate
date, kept or dropped, with the exact rule part that decided it. Or ask
about one date directly, and get one answer in rule terms:

```bash
python3 -m reprise why --dtstart 2026-01-30T09:00 --tz Asia/Jakarta \
  --rrule 'FREQ=MONTHLY;BYDAY=-1FR;COUNT=6' --date 2026-02-20T09:00
# drop  2026-02-20T09:00:00  [BYDAY] FR 2026-02-20 does not match BYDAY=-1FR
#       20 February 2026 is dropped because the rule asks for the last
#       Friday of the month, and 20 February 2026 is the third Friday
#       of February.
```

Python 3.9 or newer, standard library only. No install step, no
accounts, no keys. Time zones come from the system IANA database
through `zoneinfo`, so a machine with no tzdata needs the `tzdata`
package or a system zoneinfo database.

![The Reprise web timeline, expanding the last Friday rule](docs/timeline.png)

**Try it in your browser:** [live playground](https://ajengayukusu.github.io/reprise/),
no install and no server. It runs the engine in JavaScript (every
frequency YEARLY to SECONDLY, `BYWEEKNO`, `BYYEARDAY`, `BYEASTER`,
`EXDATE`, `RDATE`, one-VEVENT `.ics` input, and a two-rule compare
view), proven against the Python engine by a 186 case differential
battery in `tests/test_playground.py` that requires identical
occurrences, verdicts, and human explanations. The playground covers
years 1900 to 2200; outside that it rejects by name and the CLI here
covers the full range.

**Watch it run:** [59 second demo video](docs/demo.mp4), real CLI output
and the real web timeline, nothing mocked.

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
python3 -m reprise expand --ics examples/weekly-sync.ics --ics-out occurrences.ics
```

Exit code 0 means success. Exit code 2 means the input was rejected, with
the offending part named on stderr, for example
`error: BYWEEKNO: BYWEEKNO must not be used with FREQ=MONTHLY, only YEARLY (RFC 5545 section 3.3.10)`.

## What it does

- Parses `RRULE` strictly: `FREQ=YEARLY|MONTHLY|WEEKLY|DAILY|HOURLY|`
  `MINUTELY|SECONDLY`, `INTERVAL`, `COUNT`, `UNTIL`, `BYMONTH`,
  `BYWEEKNO` (ISO week numbers, negative counts from the last week),
  `BYYEARDAY` (including negative, so `-1` is December 31),
  `BYEASTER` (offset from Easter Sunday, a declared extension, see
  below), `BYMONTHDAY`
  (including negative, so `-1` is the last day), `BYDAY` (including
  ordinals such as `2TU` and `-1FR`), `BYSETPOS`, `BYHOUR`, `BYMINUTE`,
  `BYSECOND`, and `WKST`. A `BY` part at or above the frequency limits
  the series, a finer part expands it, following the RFC 5545 table.
- Expands with real time zones through `zoneinfo`, so a weekly 09:00 in
  `America/New_York` stays 09:00 on the wall clock across daylight saving
  changes while its UTC instant moves.
- Applies `EXDATE` (exclusions win, and a removed instance is not replaced
  to refill `COUNT`) and `RDATE` (additions merge in, duplicates kept once).
- Reads one `VEVENT` from an `.ics` file, including folded lines and
  `TZID` parameters.
- Explains itself: the trace names `BYDAY`, `BYMONTHDAY`, `BYSETPOS`
  with the candidate position, `INTERVAL` for whole skipped periods,
  `COUNT`, `UNTIL`, `EXDATE`, `DST_GAP`, and every other deciding part.
- Answers one date directly (`why` command, and "Why is this date in,
  or out?" in the web timeline and playground), including dates
  inside periods the rule skips and dates after `COUNT` ran out,
  which a period trace alone cannot show. Every verdict also carries
  a plain human sentence: "20 February 2026 is dropped because the
  rule asks for the last Friday of the month, and 20 February 2026
  is the third Friday of February."
- Compares two rules side by side in the playground, marking the
  dates only one rule produces, for example payday moving from the
  25th to the last Friday.
- Exports occurrences to a plain `.ics` file (`--ics-out`) or JSON.
- Finds the next occurrence after a moment, and overlaps between two
  schedules.
- Serves a small web timeline with real cases (payday, shift rotation,
  rent on the 31st, daylight saving), occurrences, a filterable
  decision trace, and the one-date question.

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
occurrences: March 6, 7, 9, and 10. An hourly series across the same
transition skips the missing 02:00 hour without counting it, and across
fall back the repeated 01:00 hour is generated once, at its first
occurrence.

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

- `BYWEEKNO` is supported with `FREQ=YEARLY` only, as RFC 5545
  requires, with week 1 holding at least four days of the year and
  starting on `WKST`. Ordinal `BYDAY` with `BYWEEKNO` is rejected,
  as the RFC requires. Week-year days spill into the neighbouring
  calendar years and are generated exactly once.
- `BYEASTER` is not part of RFC 5545. It is the widely implemented
  extension (python-dateutil) naming a day by offset from Western
  Easter Sunday, so `BYEASTER=-2,0,1` is Good Friday, Easter Sunday,
  and Easter Monday. Reprise supports it with `FREQ=YEARLY` only,
  offsets -366 to 366, and declares it here rather than pretending
  the RFC defines it.
- `BYYEARDAY` is supported with `FREQ=YEARLY` (expand) and with
  `HOURLY`, `MINUTELY`, and `SECONDLY` (limit). With `DAILY`, `WEEKLY`,
  or `MONTHLY` it is rejected, as RFC 5545 section 3.3.10 requires.
- Ordinal `BYDAY` such as `2TU` requires `FREQ=MONTHLY` or `FREQ=YEARLY`.
- `FREQ=HOURLY`, `MINUTELY`, and `SECONDLY` require a `DATE-TIME`
  `DTSTART`; a `DATE` start with a sub-daily frequency is rejected.
- One `VEVENT` and one `RRULE` per expansion. Multiple events are refused
  by name. `VTIMEZONE` blocks are not read; zone names come from the IANA
  database through `zoneinfo`.
- Leap seconds are not supported; `BYSECOND=60` is rejected.
- A `DTSTART` inside a daylight saving gap is treated as a generated
  instance and ignored, like any other generated gap time. An explicit
  `RDATE` in a gap is read with the offset from before the gap.
- Expansion stops after a century with no occurrence (four centuries for
  `FREQ=YEARLY`), or sooner when the limit parts provably cannot meet on
  the `INTERVAL` grid, and reports `truncated`, instead of scanning
  forever. Sub-daily periods a limit part rejects wholesale are jumped
  over arithmetically, so a `SECONDLY` rule limited to one second a
  year does not step through 31 million periods per occurrence.

## Edge cases, named and tested

The suite is 197 tests. It covers, by name:

- RFC 5545 worked examples, including daily until, every other week,
  weekly Tuesday and Thursday, and monthly first Friday.
- `HOURLY`, `MINUTELY`, and `SECONDLY` expansion and limiting,
  `BYSETPOS` inside an hour and a minute, sub-daily `COUNT` against
  `UNTIL`, and an independent second stepping oracle.
- `BYYEARDAY` first and last day, day 60 moving between February 29 and
  March 1, day 366 only in leap years, and named rejection where the
  RFC forbids it.
- `BYWEEKNO` against known ISO calendars: the RFC week 20 example,
  week 1 spilling into December, 52 and 53 week years, negative week
  numbers, Sunday week start, and named rejection outside `YEARLY`.
- `BYEASTER` against published Easter Sundays (2000, 2024 to 2028,
  2038), Good Friday, Ash Wednesday, Pentecost, and named rejection
  outside `YEARLY`.
- The playground port against this engine on 186 differential cases:
  expansions including `EXDATE`, `RDATE`, and `.ics` input, why
  verdicts with identical human explanations, named rejections, and
  two-rule comparisons.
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
- CLI exit codes and JSON shape, web payload type checks, HTTP surface
  (query strings, wrong methods, wrong content type, giant integers),
  and the `why` verdicts for kept, skipped-period, count-exhausted,
  gap, excluded, and wrong-hour dates.
- Offset `DTSTART` normalised to UTC, `EXDATE` and `RDATE` carrying
  their own `TZID`, Pacific/Apia skipped day, Lord Howe half-hour gap,
  Kathmandu quarter-hour offset, conflicts, `WKST` grids, and a rule
  naming every second of a year answered by streaming, not by building
  31 million candidates.

## Ready now / Proof

| Claim | Proof |
| --- | --- |
| Test suite runs with one command | `python3 -m unittest discover -s tests -v` |
| RFC 5545 examples match | `tests/test_rfc_examples.py` |
| Sub-daily frequencies and `BYYEARDAY` | `tests/test_frequencies.py` |
| `BYWEEKNO`, `BYEASTER`, human explanations | `tests/test_weekno_easter.py` |
| Playground port matches this engine | `tests/test_playground.py`, 186 cases |
| Two-rule compare | playground section 6, `tests/test_playground.py` |
| DST gap ignored, not counted | `tests/test_dst.py`, and the March 2026 command above |
| Hostile input fails loudly | `tests/test_hostile.py`, exit code 2 from the CLI |
| Trace names the deciding part | `--explain` flag, web Decision trace section |
| No dependencies to install | Standard library only, `grep -RhoE '^(import|from) [a-z_]+' reprise` |
| Web timeline works locally | `python3 -m reprise serve`, then http://127.0.0.1:8765/ |
| One date explained | `python3 -m reprise why ... --date 2026-02-20T09:00`, `tests/test_upgrade.py` WhyMode |

## How AI tools were used

AI tools were used to design, write, and test this project during the
72 hour window, under the entrant's direction. The concept, lane choice,
declared subset, and daylight saving policy were decided before coding.
The behaviours claimed above are covered by tests in this repository
that anyone can rerun, and the code is structured so each module can be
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
tests/         RFC examples, DST, hostile input, properties, CLI, web,
               week numbers, Easter, playground differential battery
examples/      sample .ics files for the commands above
```
