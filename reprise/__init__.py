"""Reprise, a recurrence rule engine that explains itself."""

from .engine import conflicts, expand, next_after
from .errors import LimitError, ParseError, RepriseError, UnsupportedError
from .ics import schedule_to_ics
from .model import Expansion, Occurrence, Rule, Schedule, TraceEntry
from .parser import build_schedule, parse_ics, parse_ics_events, parse_rrule

__version__ = "0.1.0"
__all__ = [
    "Expansion", "LimitError", "Occurrence", "ParseError", "RepriseError",
    "Rule", "Schedule", "TraceEntry", "UnsupportedError", "build_schedule",
    "conflicts", "expand", "next_after", "parse_ics", "parse_ics_events",
    "parse_rrule",
    "schedule_to_ics",
]
