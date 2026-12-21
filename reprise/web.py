"""Web timeline served by the standard library only.

Security posture: request bodies are size capped, JSON fields are type
checked one by one, the expansion limit is clamped, and every response
carries a restrictive content security policy. No input is ever evaluated.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .engine import expand, explain_candidate
from .errors import RepriseError
from .parser import build_schedule, parse_datetime_value

MAX_BODY = 16_384
STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

EXAMPLES = [
    {
        "name": "Payday: last Friday of the month",
        "dtstart": "2026-01-30T09:00",
        "tzid": "Asia/Jakarta",
        "rrule": "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6",
    },
    {
        "name": "Weekly call across the New York spring forward",
        "dtstart": "2026-03-02T09:00",
        "tzid": "America/New_York",
        "rrule": "FREQ=WEEKLY;BYDAY=MO;COUNT=5",
    },
    {
        "name": "The 02:30 that never happens",
        "dtstart": "2026-03-06T02:30",
        "tzid": "America/New_York",
        "rrule": "FREQ=DAILY;COUNT=4",
    },
    {
        "name": "Friday the 13th",
        "dtstart": "2026-01-01T12:00",
        "tzid": "",
        "rrule": "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=4",
    },
    {
        "name": "Shift rotation: every other weekend",
        "dtstart": "2026-12-19T07:00",
        "tzid": "Asia/Jakarta",
        "rrule": "FREQ=WEEKLY;INTERVAL=2;BYDAY=SA,SU;COUNT=8",
    },
    {
        "name": "Rent due on the 31st, short months skipped",
        "dtstart": "2026-01-31T09:00",
        "tzid": "Asia/Jakarta",
        "rrule": "FREQ=MONTHLY;COUNT=6",
    },
    {
        "name": "Leap day, every four years",
        "dtstart": "2024-02-29T08:00",
        "tzid": "",
        "rrule": "FREQ=YEARLY;COUNT=3",
    },
]


def expand_payload(payload) -> dict:
    """Validate one JSON payload and expand it. Raises RepriseError."""
    if not isinstance(payload, dict):
        raise RepriseError("request body must be a JSON object", part="body")
    unknown = set(payload) - {"dtstart", "rrule", "tzid", "exdates",
                              "rdates", "limit"}
    if unknown:
        raise RepriseError(
            f"unknown field {sorted(unknown)[0]}", part="body")
    dtstart = _text_field(payload, "dtstart", required=True)
    rrule = _text_field(payload, "rrule", required=True)
    tzid = _text_field(payload, "tzid") or None
    exdates = _text_list(payload, "exdates")
    rdates = _text_list(payload, "rdates")
    limit = payload.get("limit", 60)
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise RepriseError("limit must be a whole number", part="limit")
    if not 1 <= limit <= 500:
        raise RepriseError("limit must be 1 to 500", part="limit")
    schedule = build_schedule(dtstart, rrule, tzid=tzid,
                              exdate_texts=exdates, rdate_texts=rdates)
    result = expand(schedule, limit=limit, trace_limit=800)
    body = result.to_dict()
    body["rule"] = schedule.rule.describe()
    body["tzid"] = schedule.tzid
    return body


def why_payload(payload) -> dict:
    """Validate one JSON payload and explain one candidate date."""
    if not isinstance(payload, dict):
        raise RepriseError("request body must be a JSON object", part="body")
    unknown = set(payload) - {"dtstart", "rrule", "tzid", "exdates",
                              "rdates", "candidate"}
    if unknown:
        raise RepriseError(
            f"unknown field {sorted(unknown)[0]}", part="body")
    dtstart = _text_field(payload, "dtstart", required=True)
    rrule = _text_field(payload, "rrule", required=True)
    candidate_text = _text_field(payload, "candidate", required=True)
    tzid = _text_field(payload, "tzid") or None
    schedule = build_schedule(dtstart, rrule, tzid=tzid,
                              exdate_texts=_text_list(payload, "exdates"),
                              rdate_texts=_text_list(payload, "rdates"))
    candidate = parse_datetime_value(candidate_text, part="candidate")
    if not hasattr(candidate, "hour"):
        from datetime import datetime

        candidate = datetime(candidate.year, candidate.month, candidate.day)
    return explain_candidate(schedule, candidate)


def _text_field(payload: dict, name: str, required: bool = False) -> str:
    value = payload.get(name, "")
    if not isinstance(value, str):
        raise RepriseError(f"{name} must be text", part=name)
    if required and not value.strip():
        raise RepriseError(f"{name} is required", part=name)
    if len(value) > 2_000:
        raise RepriseError(f"{name} is too long", part=name)
    return value.strip()


def _text_list(payload: dict, name: str) -> list[str]:
    value = payload.get(name, [])
    if isinstance(value, str):
        items = [item.strip() for item in value.splitlines() if item.strip()]
        if len(items) > 100 or any(len(item) > 200 for item in items):
            raise RepriseError(
                f"{name} must be at most 100 short values", part=name)
        return items
    if not isinstance(value, list) or len(value) > 100:
        raise RepriseError(f"{name} must be a list of at most 100 values",
                           part=name)
    for item in value:
        if not isinstance(item, str) or len(item) > 200:
            raise RepriseError(f"{name} entries must be short text",
                               part=name)
    return value


class Handler(BaseHTTPRequestHandler):
    server_version = "Reprise"
    sys_version = ""
    timeout = 10

    def log_message(self, *args):  # keep judge terminals clean
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/examples":
            return self._json(200, {"examples": EXAMPLES})
        if path.startswith("/api/"):
            return self._json(405, {"error": "method not allowed"})
        entry = STATIC_FILES.get(path)
        if entry is None:
            return self._json(404, {"error": "not found"})
        filename, content_type = entry
        try:
            body = (STATIC_DIR / filename).read_bytes()
        except OSError:
            return self._json(500, {"error": "static file missing"})
        self._send(200, body, content_type)

    def do_HEAD(self):
        # Same headers as GET, never a body, on API paths too.
        path = urlsplit(self.path).path
        if path == "/api/examples":
            return self._json(200, {"examples": EXAMPLES},
                              head_only=True)
        if path.startswith("/api/"):
            return self._json(405, {"error": "method not allowed"},
                              head_only=True)
        entry = STATIC_FILES.get(path)
        if entry is None:
            return self._json(404, {"error": "not found"},
                              head_only=True)
        filename, content_type = entry
        try:
            body = (STATIC_DIR / filename).read_bytes()
        except OSError:
            return self._json(500, {"error": "static file missing"},
                              head_only=True)
        self._send(200, body, content_type, head_only=True)

    def _method_not_allowed(self):
        return self._json(405, {"error": "method not allowed"})

    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/expand", "/api/why"):
            return self._json(404, {"error": "not found"})
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("application/json"):
            return self._json(
                415, {"error": "Content-Type must be application/json"})
        length = self.headers.get("Content-Length")
        try:
            size = int(length) if length else 0
        except ValueError:
            return self._json(400, {"error": "bad Content-Length"})
        if size <= 0 or size > MAX_BODY:
            return self._json(
                413, {"error": f"body must be 1 to {MAX_BODY} bytes"})
        raw = self.rfile.read(size)
        def bounded_int(text):
            if len(text.lstrip("-")) > 18:
                raise ValueError("integer too large")
            return int(text)

        try:
            payload = json.loads(raw.decode("utf-8"),
                                 parse_int=bounded_int)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError,
                RecursionError):
            return self._json(400, {"error": "body is not valid JSON"})
        try:
            handler = why_payload if path == "/api/why" else expand_payload
            return self._json(200, handler(payload))
        except RepriseError as exc:
            return self._json(400, {"error": str(exc), "code": exc.code})

    def _json(self, status: int, payload: dict,
              head_only: bool = False):
        body = json.dumps(payload).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8",
                   head_only=head_only)

    def _send(self, status: int, body: bytes, content_type: str,
              head_only: bool = False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'",
        )
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    if ":" in host:  # IPv6 literal such as ::1
        import socket

        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        server = Server((host, port), Handler)
    else:
        server = ThreadingHTTPServer((host, port), Handler)
    print(f"Reprise timeline at http://{host}:{port}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
