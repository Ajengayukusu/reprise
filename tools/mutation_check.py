#!/usr/bin/env python3
"""Mutation check: would the test suite notice a wrong engine?

Each mutation below is one small semantic change to the Python
engine or parser, the kind of mistake a tired edit could make:
COUNT off by one, UNTIL exclusive instead of inclusive, EXDATE
ignored, BYSETPOS negative positions shifted, the week 1 four day
rule relaxed, Easter computed a day off, a daylight saving gap
counted, and so on. The script copies the repository to a temporary
directory, applies one mutation at a time, and runs the Python test
modules against the mutated copy. A mutation is killed when the
suite fails, and survives when the suite still passes, which means
no test pins that behaviour down.

Scope, stated plainly: the mutation set is defined and finite, 30
hand picked semantic changes, not an exhaustive mutation of every
operator in the code. The playground differential battery
(tests/test_playground.py) and the share link checks
(tests/test_share_link.py) are not run per mutation, because they
test the JavaScript port, which these Python mutations do not
touch. The seeded fuzz battery (tests/test_fuzz_invariants.py) is
not run per mutation either: its 500 random schedules prove
invariants, and running them 31 times would multiply the runtime
without pinning a behaviour the deterministic modules do not
already pin. Every other test module runs in full per mutation.

Usage:
    python3 tools/mutation_check.py            # all mutations
    python3 tools/mutation_check.py --list     # names only
    python3 tools/mutation_check.py --only count-plus-one

Exit code 0 means every mutation was killed. Exit code 1 means at
least one survived, and the survivors are named. Standard library
only, like the engine.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_SECONDS = 90
EXCLUDED_MODULES = {"test_playground", "test_share_link",
                    "test_fuzz_invariants"}

# name, file, exact original text, mutated text, what breaks
MUTATIONS = [
    ("count-plus-one", "reprise/engine.py",
     "    count_target = rule.count\n",
     "    count_target = rule.count + 1 "
     "if rule.count is not None else None\n",
     "COUNT delivers one occurrence too many"),
    ("until-exclusive", "reprise/engine.py",
     "        if until_moment is not None and comparable > until_moment:\n",
     "        if until_moment is not None and comparable >= until_moment:\n",
     "an occurrence exactly at UNTIL is dropped"),
    ("exdate-ignored", "reprise/engine.py",
     "    if excluded:\n        kept = []\n",
     "    if False and excluded:\n        kept = []\n",
     "EXDATE no longer removes generated occurrences"),
    ("rdate-ignored", "reprise/engine.py",
     "    existing = {_key(item.start) for item in generated}\n"
     "    for value in schedule.rdates:\n",
     "    existing = {_key(item.start) for item in generated}\n"
     "    for value in ():\n",
     "RDATE additions are never merged in"),
    ("bysetpos-negative-off-by-one", "reprise/engine.py",
     "        index = position - 1 if position > 0 else total + position\n",
     "        index = position - 1 if position > 0 "
     "else total + position - 1\n",
     "BYSETPOS=-1 picks the second last candidate"),
    ("bysetpos-positive-off-by-one", "reprise/engine.py",
     "        index = position - 1 if position > 0 else total + position\n",
     "        index = position if position > 0 else total + position\n",
     "BYSETPOS=1 picks the second candidate"),
    ("bymonthday-negative-off-by-one", "reprise/engine.py",
     "        resolved = value if value > 0 "
     "else days_in_month + value + 1\n",
     "        resolved = value if value > 0 "
     "else days_in_month + value\n",
     "BYMONTHDAY=-1 is the second last day of the month"),
    ("byyearday-negative-off-by-one", "reprise/engine.py",
     "        resolved = value if value > 0 "
     "else days_in_year + value + 1\n",
     "        resolved = value if value > 0 "
     "else days_in_year + value\n",
     "BYYEARDAY=-1 is December 30, not December 31"),
    ("byday-ordinal-from-end-off-by-one", "reprise/engine.py",
     "            from_end = -((days_in_month - day.day) // 7 + 1)\n",
     "            from_end = -((days_in_month - day.day) // 7)\n",
     "BYDAY=-1FR matches the wrong Friday"),
    ("byweekno-negative-off-by-one", "reprise/engine.py",
     "        wanted = {value if value > 0 else weeks + value + 1\n",
     "        wanted = {value if value > 0 else weeks + value\n",
     "BYWEEKNO=-1 is the second last week of the year"),
    ("week1-four-day-rule", "reprise/engine.py",
     "    if (jan1 - start).days > 3:\n",
     "    if (jan1 - start).days > 4:\n",
     "week 1 may hold only three days of the new year"),
    ("easter-computus-shift", "reprise/engine.py",
     "    h = (19 * a + b - d - g + 15) % 30\n",
     "    h = (19 * a + b - d - g + 16) % 30\n",
     "Easter Sunday is computed on the wrong day"),
    ("byeaster-sign-flip", "reprise/engine.py",
     "        offset = (day - easter).days\n"
     "        if offset not in rule.byeaster:\n",
     "        offset = (easter - day).days\n"
     "        if offset not in rule.byeaster:\n",
     "BYEASTER=-2 lands after Easter instead of Good Friday"),
    ("dst-gap-counted", "reprise/engine.py",
     "        if gap:\n",
     "        if False and gap:\n",
     "a nonexistent local time is kept and counts toward COUNT"),
    ("dst-ambiguous-second-occurrence", "reprise/engine.py",
     "        return first, (\"ambiguous local time, "
     "first occurrence used\",), \\\n",
     "        return second, (\"ambiguous local time, "
     "first occurrence used\",), \\\n",
     "a repeated local time resolves to its second occurrence"),
    ("daily-interval-plus-one", "reprise/engine.py",
     "            day += timedelta(days=rule.interval)\n",
     "            day += timedelta(days=rule.interval + 1)\n",
     "FREQ=DAILY steps two days at a time"),
    ("weekly-wkst-shift", "reprise/engine.py",
     "        offset = (start.weekday() - rule.wkst) % 7\n",
     "        offset = (start.weekday() - rule.wkst + 1) % 7\n",
     "the week starts a day after WKST"),
    ("bymonth-ignored", "reprise/engine.py",
     "    if rule.bymonth and day.month not in rule.bymonth:\n",
     "    if False and rule.bymonth and day.month not in rule.bymonth:\n",
     "BYMONTH no longer limits the months"),
    ("byhour-default-midnight", "reprise/engine.py",
     "    hours = rule.byhour or (schedule.dtstart.hour,)\n",
     "    hours = rule.byhour or (0,)\n",
     "occurrences move to midnight without BYHOUR"),
    ("before-dtstart-accepted", "reprise/engine.py",
     "        if candidate < start_wall:\n"
     "            trace(candidate, \"rejected\", \"BEFORE_DTSTART\",\n",
     "        if False and candidate < start_wall:\n"
     "            trace(candidate, \"rejected\", \"BEFORE_DTSTART\",\n",
     "candidates before DTSTART join the series"),
    ("duplicate-kept", "reprise/engine.py",
     "            if comparable in generated_keys:\n",
     "            if False and comparable in generated_keys:\n",
     "the same instant is generated twice"),
    ("next-after-inclusive", "reprise/engine.py",
     "        append = after is None or comparable > after_moment\n",
     "        append = after is None or comparable >= after_moment\n",
     "next_after returns the moment itself, not the next one"),
    ("conflicts-touching-overlap", "reprise/engine.py",
     "            if _comparable(a.start) < _comparable(b.start) + span and \\\n"
     "                    _comparable(b.start) < _comparable(a.start) + span:\n",
     "            if _comparable(a.start) <= _comparable(b.start) + span and \\\n"
     "                    _comparable(b.start) <= _comparable(a.start) + span:\n",
     "back to back schedules count as overlapping"),
    ("monthly-default-day-first", "reprise/engine.py",
     "    if rule.freq == \"MONTHLY\" and not rule.byday "
     "and not rule.bymonthday:\n"
     "        if day.day != start.day:\n",
     "    if rule.freq == \"MONTHLY\" and not rule.byday "
     "and not rule.bymonthday:\n"
     "        if day.day != 1:\n",
     "a monthly series without a day selector fires on the 1st"),
    ("count-and-until-allowed", "reprise/parser.py",
     "    if \"COUNT\" in raw and \"UNTIL\" in raw:\n",
     "    if False and \"COUNT\" in raw and \"UNTIL\" in raw:\n",
     "COUNT and UNTIL together are accepted"),
    ("bysecond-60-allowed", "reprise/parser.py",
     "        bysecond=_int_list(raw.get(\"BYSECOND\"), "
     "\"BYSECOND\", 0, 59),\n",
     "        bysecond=_int_list(raw.get(\"BYSECOND\"), "
     "\"BYSECOND\", 0, 60),\n",
     "leap second BYSECOND=60 is accepted"),
    ("interval-zero-allowed", "reprise/parser.py",
     "    if number < 1:\n"
     "        raise ParseError(f\"{part} must be at least 1\", part=part)\n",
     "    if number < 0:\n"
     "        raise ParseError(f\"{part} must be at least 1\", part=part)\n",
     "INTERVAL=0 is accepted"),
    ("byweekno-monthly-allowed", "reprise/parser.py",
     "    if \"BYWEEKNO\" in raw and freq != \"YEARLY\":\n",
     "    if False and \"BYWEEKNO\" in raw and freq != \"YEARLY\":\n",
     "BYWEEKNO with FREQ=MONTHLY is accepted"),
    ("ordinal-byday-daily-allowed", "reprise/parser.py",
     "    if freq not in (\"MONTHLY\", \"YEARLY\") \\\n"
     "            and any(item.ordinal for item in byday):\n",
     "    if False and freq not in (\"MONTHLY\", \"YEARLY\") \\\n"
     "            and any(item.ordinal for item in byday):\n",
     "ordinal BYDAY such as 2TU is accepted with FREQ=DAILY"),
    ("duplicate-part-allowed", "reprise/parser.py",
     "        if name in raw:\n",
     "        if False and name in raw:\n",
     "a repeated rule part silently overwrites the first"),
]


def test_modules(root: Path) -> list[str]:
    modules = []
    for path in sorted((root / "tests").glob("test_*.py")):
        if path.stem not in EXCLUDED_MODULES:
            modules.append(f"tests.{path.stem}")
    return modules


def run_suite(workdir: Path, modules: list[str]):
    """Returns (passed, tests_ran, failures, timed_out, seconds)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(workdir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", *modules],
            cwd=workdir, env=env, capture_output=True, text=True,
            timeout=TIMEOUT_SECONDS)
        output = proc.stdout + proc.stderr
        timed_out = False
        passed = proc.returncode == 0
    except subprocess.TimeoutExpired as err:
        output = ((err.stdout or b"").decode("utf-8", "replace")
                  if isinstance(err.stdout, bytes)
                  else (err.stdout or ""))
        timed_out = True
        passed = False
    seconds = time.perf_counter() - started
    ran = re.search(r"Ran (\d+) tests", output)
    failed = re.search(r"FAILED \(failures=(\d+)", output)
    errors = re.search(r"errors=(\d+)", output)
    failures = (int(failed.group(1)) if failed else 0) + \
        (int(errors.group(1)) if errors else 0)
    return (passed, int(ran.group(1)) if ran else 0, failures,
            timed_out, seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true",
                        help="list mutation names and exit")
    parser.add_argument("--only", action="append", default=[],
                        help="run only this mutation (repeatable)")
    args = parser.parse_args()

    if args.list:
        for name, _, _, _, breaks in MUTATIONS:
            print(f"{name}: {breaks}")
        return 0

    selected = [item for item in MUTATIONS
                if not args.only or item[0] in args.only]
    unknown = set(args.only) - {item[0] for item in MUTATIONS}
    if unknown:
        print(f"unknown mutation: {', '.join(sorted(unknown))}",
              file=sys.stderr)
        return 2

    # Every anchor must match the current source exactly once, so a
    # stale mutation fails loudly here instead of silently testing
    # unmutated code and reporting a survivor that is really drift.
    originals = {}
    for name, relative, old, new, _ in selected:
        if relative not in originals:
            originals[relative] = (ROOT / relative).read_text(
                encoding="utf-8")
        count = originals[relative].count(old)
        if count != 1:
            print(f"mutation {name}: anchor found {count} times in "
                  f"{relative}, expected exactly 1. The source has "
                  f"drifted; update the mutation.",
                  file=sys.stderr)
            return 2
        if old == new:
            print(f"mutation {name}: mutated text equals original",
                  file=sys.stderr)
            return 2

    modules = test_modules(ROOT)
    print(f"Mutation check: {len(selected)} mutations, "
          f"{len(modules)} Python test modules per mutation "
          f"({', '.join(modules)}).")
    print("Excluded per mutation: tests.test_playground and "
          "tests.test_share_link, which test the JavaScript port "
          "these Python mutations do not touch, and "
          "tests.test_fuzz_invariants, whose 500 seeded schedules "
          "would multiply the runtime.")

    with tempfile.TemporaryDirectory(prefix="reprise-mutation-") as tmp:
        workdir = Path(tmp) / "repo"
        shutil.copytree(
            ROOT, workdir,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "*.pyc", "demo.mp4",
                "timeline.png"))

        passed, ran, _, timed_out, seconds = run_suite(workdir, modules)
        print(f"Baseline, unmutated: {ran} tests, "
              f"{'passed' if passed else 'FAILED'}, "
              f"{seconds:.1f}s.")
        if not passed or timed_out:
            print("Baseline does not pass; mutation results would "
                  "mean nothing. Fix the suite first.",
                  file=sys.stderr)
            return 2

        killed = []
        survived = []
        for name, relative, old, new, breaks in selected:
            target = workdir / relative
            target.write_text(
                originals[relative].replace(old, new, 1),
                encoding="utf-8")
            try:
                passed, ran, failures, timed_out, seconds = \
                    run_suite(workdir, modules)
            finally:
                target.write_text(originals[relative],
                                  encoding="utf-8")
            if passed:
                survived.append(name)
                print(f"SURVIVED  {name}: {breaks}. "
                      f"Suite still passed ({ran} tests, "
                      f"{seconds:.1f}s).")
            else:
                killed.append(name)
                how = "timed out" if timed_out else \
                    f"{failures} failing test(s)"
                print(f"killed    {name}: {breaks}. "
                      f"Suite {how} ({seconds:.1f}s).")

    print(f"Result: {len(killed)} of {len(selected)} mutations "
          f"killed, {len(survived)} survived.")
    if survived:
        print("Survivors, named honestly: " + ", ".join(survived))
        print("Each survivor is behaviour no test pins down. Add a "
              "test that kills it, or say so where the number is "
              "quoted.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
