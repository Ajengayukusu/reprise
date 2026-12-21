# Reprise

**Discipline: Precision, Code Olympics Winter Championship 2026.**

**Recurring schedules go wrong quietly.** Payday lands a week early, a
shift rotation skips a weekend, a 02:30 meeting vanishes on the day the
clocks jump. Every calendar tool will tell you the dates it picked.
Almost none will tell you why the date you expected is not there.

Reprise does. Give it an iCalendar style `DTSTART` and `RRULE`, and it
expands the occurrences *and* shows a decision trace: every candidate
date, kept or dropped, with the exact rule part that decided it,
bounded by the stated trace cap (500 entries by default in the CLI
and the playground, with truncation stated when the cap fills). Or ask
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
`EXDATE`, `RDATE`, multi-VEVENT `.ics` input with each event
expanded under its own SUMMARY name, and a two-rule compare
view), proven against the Python engine by a 191 case differential
battery in `tests/test_playground.py` that requires identical
occurrences, verdicts, and human explanations. Floating, DATE,
and UTC years run 1 to 9999 in the playground, the full range,
and no occurrence is emitted past 9999. Named-zone years run
1900 to 2200 there, rejected by name outside that, and no
occurrence is emitted past 2200. Even inside 1900 to 2200,
historical named-zone offsets in the playground come from the
browser Intl data and can differ from the IANA database by
seconds (Europe/Amsterdam in 1920 is +01:19:32 in the IANA
database, while some Intl data reports +01:00; Africa/Monrovia
in 1970 is -00:44:30). For historical dates, mostly before
1972, a playground named-zone answer can therefore differ from
the CLI by seconds. The CLI here is exact and covers zoned
years in full through the system IANA database.

Every playground case is a shareable link. The address bar updates
as you type, and the Copy shareable link button copies a URL whose
fragment, the part after the #, carries rule A, the why candidate,
and compare rule B, so the link opens the exact case with nothing
sent to a server. For example, this link opens the New York spring
forward case with 02:30 on March 8 already asked about:
[the DST gap case](https://ajengayukusu.github.io/reprise/#dtstart=2026-03-06T02%3A30&tz=America%2FNew_York&rrule=FREQ%3DDAILY%3BCOUNT%3D4&candidate=2026-03-08T02%3A30).
A hand edited or hostile fragment cannot crash the page: unknown
parameters are ignored and named, overlong values fall back to the
page defaults, and a value that is simply not a valid rule is
restored as typed and rejected by name, exactly as if typed.

**Attack it yourself:** section 7 of the
[live playground](https://ajengayukusu.github.io/reprise/) runs the
Precision judging classes against the engine in your browser, one
click, no typing: empty, malformed, huge, and ambiguous input, the
spring forward gap, the fall back overlap, a pattern that cannot
occur, and an ICS round trip that must come back byte for byte.
Each of the 39 attacks states its expectation before it runs, so a
wrong answer would show as a failure on the page. The same battery
runs in the test suite (`tests/test_attack.py`), which also holds
the Python engine to the same named rejections.

**Watch it run:** [76 second demo video](docs/demo.mp4), real CLI output
and the real web timeline, nothing mocked.

## Run it in one minute

Run the test suite, the Precision proof:

```bash
python3 -m unittest discover -s tests -v
```

The engine and CLI need only Python 3.9 or newer, standard
library only. The full suite proof also needs Node, for the
playground differential, attack battery, share link, and
multi-event JavaScript modules (`tests/test_playground.py`,
`tests/test_attack.py`, `tests/test_share_link.py`, and
`tests/test_multi_event_years.py`). Without Node those 14 tests
skip, 212 of the 226 tests run, and the playground claims are
unproven on that run.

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
python3 -m reprise expand --ics examples/weekly-sync.ics --ics-rule-out rule.ics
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
- Reads every `VEVENT` from an `.ics` file, including folded lines
  and `TZID` parameters, expanding each event under its own
  `SUMMARY` name (`parse_ics_events`, and the `expand` command
  prints each event named; `parse_ics` remains the exactly-one
  entry point and refuses multi-event files by name). One bad
  event rejects the file with its event number named. A
  `VTIMEZONE` block, as Google and Outlook files carry, with
  nested `STANDARD` and `DAYLIGHT` sub-components, is skipped
  whole; zone names come from the IANA database, not the block.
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
  25th to the last Friday. The comparison covers the first 60
  occurrences of each rule, stated on the page.
- Invites attack: the playground hostile battery (section 7) runs
  39 empty, malformed, huge, ambiguous, daylight saving, and
  impossible-pattern attacks live in the browser, each with its
  expectation stated first, plus the ICS round trip byte identity
  proof. A failure would be visible on the page, not hidden.
- Shares a playground case as a link: rule, why candidate, and
  compare rule B ride in the URL fragment, restored on open, with
  hostile fragments ignored by name or rejected by name, never a
  crash and never a silent swap to a different case.
- Exports occurrences to a plain `.ics` file (`--ics-out`) or JSON, and
  exports the schedule itself (`--ics-rule-out`) as canonical
  iCalendar text: one `VEVENT` with `DTSTART`, `RRULE`, `EXDATE`,
  and `RDATE`. Reading that file back and exporting again yields
  byte for byte the same text, and the occurrences are preserved
  exactly, proven across every frequency, the `BY` parts, time
  zones, and daylight saving edges in `tests/test_roundtrip.py`.
  An `EXDATE` or `RDATE` is spelled in the schedule zone when that
  wall time names the exact instant, and in UTC when it cannot,
  the second occurrence of a fall back overlap. An explicit time
  inside a spring forward gap canonicalises to the real local time
  of the instant it was read as; the instant never moves.
- Finds the next occurrence after a moment, and overlaps between two
  schedules with a sliding window over the sorted occurrences.
  More than 100,000 overlapping pairs is rejected by name rather
  than built as an unbounded list, and the `conflicts` command
  warns on stderr when either schedule was truncated by
  `--limit`.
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
never silently. Two leniencies are declared rather than hidden:
rule part names, `FREQ`, and weekday values are case-insensitive,
and spaces around rule parts, equals signs, and list values are
tolerated, matching how iCalendar names are case-insensitive.

- `BYWEEKNO` is supported with `FREQ=YEARLY` only, as RFC 5545
  requires, with week 1 holding at least four days of the year and
  starting on `WKST`. Ordinal `BYDAY` with `BYWEEKNO` is rejected,
  as the RFC requires. Week-year days spill into the neighbouring
  calendar years and are generated exactly once.
- `BYEASTER` is not part of RFC 5545. It is a declared extension
  beyond RFC 5545, the widely implemented python-dateutil
  extension naming a day by offset from Western Easter Sunday, so
  `BYEASTER=-2,0,1` is Good Friday, Easter Sunday, and Easter
  Monday. Reprise supports it with `FREQ=YEARLY` only, offsets
  -366 to 366, and declares it here rather than pretending the
  RFC defines it. Everything else in the rule surface above is
  RFC 5545; `BYEASTER` is the single declared extension.
- `BYYEARDAY` is supported with `FREQ=YEARLY` (expand) and with
  `HOURLY`, `MINUTELY`, and `SECONDLY` (limit). With `DAILY`, `WEEKLY`,
  or `MONTHLY` it is rejected, as RFC 5545 section 3.3.10 requires.
- Ordinal `BYDAY` such as `2TU` requires `FREQ=MONTHLY` or `FREQ=YEARLY`.
  With `FREQ=YEARLY` and no `BYMONTH` the ordinal counts within
  the year, so `-1FR` is the last Friday of the year; with
  `BYMONTH`, or with `FREQ=MONTHLY`, it counts within the month.
- `BYMONTHDAY` with `FREQ=WEEKLY` is rejected by name: the
  RFC 5545 section 3.3.10 table marks it not applicable there.
- `COUNT` must be at least 1, as RFC 5545 requires; `COUNT=0`
  is rejected by name in the engine and the playground.
- `FREQ=HOURLY`, `MINUTELY`, and `SECONDLY` require a `DATE-TIME`
  `DTSTART`; a `DATE` start with a sub-daily frequency is rejected.
- One `RRULE` per event, up to 50 events per `.ics` file, each
  expanded separately under its `SUMMARY` name. `VTIMEZONE`
  blocks are not read and are skipped whole, nested `STANDARD`
  and `DAYLIGHT` sub-components included, so a real Google or
  Outlook file expands; zone names come from the IANA database
  through `zoneinfo`.
- Leap seconds are not supported; `BYSECOND=60` is rejected.
- A `DTSTART` inside a daylight saving gap is treated as a generated
  instance and ignored, like any other generated gap time. An explicit
  `RDATE` in a gap is read with the offset from before the gap.
- Expansion stops after more than 402 consecutive `YEARLY`
  periods, 1,200 `MONTHLY` periods, 5,200 `WEEKLY` periods, or
  36,525 `DAILY` periods with no occurrence (a 100 year horizon
  for the sub-daily frequencies), or sooner when the limit parts
  provably cannot meet on the `INTERVAL` grid, and reports
  `truncated` with end reason `no_occurrence`, instead of
  scanning forever. Those are period counts, so a large
  `INTERVAL` stretches the calendar span they cover. Sub-daily
  periods a limit part rejects wholesale are jumped
  over arithmetically, so a `SECONDLY` rule limited to one second a
  year does not step through 31 million periods per occurrence.

## Edge cases, named and tested

The suite is 226 tests. It covers, by name:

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
- The playground port against this engine on 191 differential cases:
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
- ICS round trips: export the schedule, read it back, export again,
  byte for byte identical, occurrences identical, across every
  frequency, every `BY` part, `EXDATE` and `RDATE`, floating, UTC,
  `DATE`, and zoned starts, spring forward gaps, fall back overlaps
  including the second occurrence, half hour and skipped day zones,
  and a pattern that cannot occur (`tests/test_roundtrip.py`).
- A seeded fuzz battery: 500 random valid rules across every
  frequency and seven zone choices, checking occurrences sorted
  and unique, `COUNT` and `UNTIL` honoured, the why verdict
  agreeing with expansion membership, and the ICS round trip
  preserving bytes and occurrences, plus 700 mutated and garbage
  inputs that must fail with a named error or not at all, never a
  crash (`tests/test_fuzz_invariants.py`). The seed is fixed, so a
  failure reproduces exactly.
- Property tests against an independent day stepping oracle that shares no
  code with the engine.
- CLI exit codes and JSON shape, web payload type checks, HTTP surface
  (query strings, wrong methods, wrong content type, giant integers),
  and the `why` verdicts for kept, skipped-period, count-exhausted,
  gap, excluded, and wrong-hour dates.
- Multi-event `.ics` files expanding each event under its
  `SUMMARY` name in the engine, the CLI, and the playground,
  one bad event rejecting the file by event number, the stated
  50 event cap, floating years 1 and 9999 in the playground
  with no occurrence emitted past 9999 or past 2200 in a named
  zone, named-zone years outside 1900 to 2200 refused by name,
  and historical offset seconds spelled where Intl reports them
  (`tests/test_multi_event_years.py`).
- Shareable link round trips and hostile fragments: unknown,
  repeated, malformed, and overlong parameters, control characters,
  markup as inert text, floating zone carried explicitly, and the
  restored case expanding and comparing identically to the typed
  case (`tests/test_share_link.py`, 50 checks under Node).
- Offset `DTSTART` normalised to UTC, `EXDATE` and `RDATE` carrying
  their own `TZID`, Pacific/Apia skipped day, Lord Howe half-hour gap,
  Kathmandu quarter-hour offset, conflicts, `WKST` grids, and a rule
  naming every second of a year answered by streaming, not by building
  31 million candidates.

## Proof, measured

Two checks beyond the test suite, both reproducible from this
repository with the standard library only. The numbers below are
measured, not estimated, and each script fails loudly if the code
drifts from what it claims to measure.

**Mutation check.** `tools/mutation_check.py` applies 30 hand
picked semantic mutations to a temporary copy of the engine and
parser, one at a time, and runs the Python test modules against
each mutated copy: COUNT off by one, UNTIL made exclusive, EXDATE
or RDATE ignored, BYSETPOS, BYMONTHDAY, BYYEARDAY, BYWEEKNO, and
ordinal BYDAY negative positions shifted, the week 1 four day rule
relaxed, Easter computed wrong, BYEASTER sign flipped, a daylight
saving gap counted, a repeated local time resolved to its second
occurrence, INTERVAL and WKST shifted, BYMONTH ignored, duplicates
kept, and parser guards removed (COUNT with UNTIL, BYSECOND=60,
INTERVAL=0, BYWEEKNO outside YEARLY, ordinal BYDAY with DAILY,
duplicate rule parts). A mutation is killed when the suite fails.

Measured 20 December 2026 on this machine: **30 of 30 mutations
killed, 0 survived**, against a baseline of 216 Python tests per
mutation. Four test modules exercise the JavaScript port
(`test_playground`, `test_share_link`, `test_attack`, and
`test_multi_event_years`); only the first two are excluded per
mutation, because they test the playground port alone, which
these Python mutations do not touch, while `test_attack` and
`test_multi_event_years` run per mutation. The seeded fuzz
battery is excluded because running its 500 random schedules
31 times would multiply the runtime without pinning a behaviour the deterministic modules
do not already pin. The first run killed 29 of 30: removing
the duplicate guard survived, because no test generated the same
instant twice. That hole is now pinned by
`test_same_instant_from_two_easter_years_kept_once`, where
BYEASTER offsets from two Easter years name the same day, and the
rerun kills all 30. Honest limit: the set is defined and finite,
30 semantic changes chosen by hand, not an exhaustive mutation of
every operator in the code. Reproduce with
`python3 tools/mutation_check.py`, about two minutes here, exit
code 1 and named survivors if any mutation ever survives again.

**Performance.** `tools/benchmark.py` times the heaviest patterns
the engine claims to handle, and verifies the occurrence count and
end reason on every timed run, so a fast wrong answer fails
instead of looking good. Expansion only, schedule parsed once
outside the timing, median of the repeats shown, Python 3.12.3 on
Linux x86_64, measured on 18 December 2026 UTC, after the
18:00 UTC kickoff that evening (19 December in WIB), on this
machine. Other machines will differ; rerun `python3 tools/benchmark.py
--markdown` for local numbers.

| Pattern | Occurrences | End | Median | Fastest | Repeats |
| --- | ---: | --- | ---: | ---: | ---: |
| Every second of a year, BYSETPOS=-1, COUNT=5 (31,536,000 candidates a year, trace on) | 5 | count | 18.9 ms | 18.3 ms | 26 |
| One second a year, SECONDLY limited to Jan 1 00:00:00, COUNT=2 | 2 | count | 2.6 ms | 2.5 ms | 50 |
| SECONDLY COUNT=1000000 at the maximum limit, floating | 10000 | limit | 30.0 ms | 29.1 ms | 17 |
| SECONDLY COUNT=1000000 at the maximum limit, America/New_York | 10000 | limit | 92.3 ms | 91.0 ms | 6 |
| DAILY COUNT=1000000 at the maximum limit | 10000 | limit | 45.2 ms | 44.4 ms | 11 |
| BYWEEKNO weeks 1, 20, 52, and last, every weekday, COUNT=200 | 200 | count | 22.9 ms | 22.5 ms | 22 |
| BYEASTER Good Friday, Easter, Easter Monday, COUNT=300 (100 Easters) | 300 | count | 2.2 ms | 2.1 ms | 50 |
| Impossible SECONDLY pattern, February 30, stops and reports no_occurrence | 0 | no_occurrence | 118.6 ms | 118.2 ms | 5 |
| Impossible MONTHLY pattern, February 30, stops and reports no_occurrence | 0 | no_occurrence | 24.6 ms | 24.4 ms | 19 |

The slowest case is the impossible SECONDLY pattern, which scans
its bounded horizon before reporting `no_occurrence` instead of
stepping second by second forever. The every second of a year
case is answered by streaming and arithmetic BYSETPOS selection,
never by building 31 million candidates.

## Ready now / Proof

| Claim | Proof |
| --- | --- |
| Test suite runs with one command | `python3 -m unittest discover -s tests -v` |
| RFC 5545 examples match | `tests/test_rfc_examples.py` |
| Sub-daily frequencies and `BYYEARDAY` | `tests/test_frequencies.py` |
| `BYWEEKNO`, `BYEASTER`, human explanations | `tests/test_weekno_easter.py` |
| Playground port matches this engine | `tests/test_playground.py`, 191 cases |
| Two-rule compare | playground section 6, `tests/test_playground.py` |
| Hostile input held, live | playground section 7, 39 attacks, `tests/test_attack.py` |
| Several events, each named | `parse_ics_events`, playground .ics box, `tests/test_multi_event_years.py` |
| Floating years 1 to 9999 in the playground | section 7 year attacks, `tests/test_multi_event_years.py` |
| Shareable link opens the exact case | Copy shareable link button, `tests/test_share_link.py` |
| ICS export reads back byte for byte | `--ics-rule-out`, `tests/test_roundtrip.py` |
| Random rules hold every invariant | `tests/test_fuzz_invariants.py`, seeded, 500 schedules |
| Suite notices a wrong engine | `python3 tools/mutation_check.py`, 30 of 30 killed |
| Heaviest patterns stay fast | `python3 tools/benchmark.py --markdown`, table above |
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
  ics.py       canonical iCalendar export of one schedule
  engine.py    expansion, decision trace, next, conflicts
  model.py     Rule, Schedule, Occurrence, TraceEntry
  errors.py    named input errors
  cli.py       expand, why, next, check, conflicts, serve
  web.py       standard library web timeline and JSON API
  static/      timeline page, no external assets
tests/         RFC examples, DST, hostile input, properties, CLI, web,
               week numbers, Easter, playground differential battery,
               shareable link round trips and hostile fragments,
               ICS export round trips, seeded fuzz invariants,
               the playground hostile battery held to proof
tools/         mutation_check.py, benchmark.py (see Proof, measured)
examples/      sample .ics files for the commands above
```
