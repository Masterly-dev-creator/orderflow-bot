"""TradingView alert webhooks -> guarded bracket orders.

TradingView alerts POST their message body to a URL. Put JSON in the alert
message, e.g. (TradingView fills the {{...}} placeholders):

  {"secret": "<your secret>", "symbol": "MNQ", "action": "buy",
   "price": {{close}}, "stop": 24950.25, "target_r": 2,
   "id": "{{timenow}}", "strategy": "band_reversal"}

Fields
  secret    required; must equal the server's secret (TradingView cannot send
            custom headers, so authentication lives in the body)
  symbol    required; internal key ("MNQ", "MES", "MGC", "M6E") or a
            TradingView ticker that starts with one of them ("MNQ1!", "MNQZ2026")
  action    required; "buy" | "sell" | "flat" (flat = close the position)
  price     required for buy/sell; the signal price (e.g. {{close}})
  stop      stop PRICE, or stop_points = distance in points (one is required)
  target    target PRICE, or target_points, or target_r = multiple of the
            stop distance (default: the server's default_target_r)
  id        optional; duplicate ids are ignored (TradingView can re-send)
  strategy  optional free text, kept in the journal

Every alert -- accepted or rejected, with the reason -- is appended to the
journal CSV. Accepted signals go to an ExecutionWorker, so AccountGuard
limits (daily / total loss, streaks, news, weekend) apply to every alert.

TradingView only delivers webhooks to public URLs on ports 80/443: run this
locally behind a tunnel (e.g. cloudflared or ngrok) and paste the tunnel's
https URL into the alert.
"""
from __future__ import annotations

import csv
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from datetime import time as dtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from zoneinfo import ZoneInfo

from orderflow.config import INSTRUMENTS
from orderflow.execution import BracketRequest

MAX_BODY = 16 * 1024


class WebhookError(ValueError):
    """Bad alert payload; the message is journaled and returned to the sender."""


# Named trading sessions. asia / london / newyork are his LuxAlgo "Sessions"
# settings as seen on his chart (fixed UTC times: Tokyo 00-09, London 07-16,
# New York 13-22). ny_rth is the window L2 was tested on (Chicago time, so it
# follows daylight saving).
SESSIONS = {
    "asia": "00:00-09:00@UTC",
    "london": "07:00-16:00@UTC",
    "newyork": "13:00-22:00@UTC",
    "ny_rth": "08:30-15:00@America/Chicago",
}


class SessionFilter:
    """Accepts a moment if it falls in ANY of the given sessions. Each item
    is a name from SESSIONS or 'HH:MM-HH:MM@Area/City' (end exclusive;
    windows may cross midnight, e.g. '22:00-02:00@UTC')."""

    def __init__(self, items: list[str]) -> None:
        self.names = [s.strip() for s in items if s.strip()]
        self.windows = []
        for s in self.names:
            spec = SESSIONS.get(s.lower(), s)
            try:
                span, tz = spec.split("@")
                a, b = span.split("-")
                self.windows.append((dtime.fromisoformat(a), dtime.fromisoformat(b), ZoneInfo(tz)))
            except Exception:
                raise ValueError(f"bad session {s!r}: use one of {sorted(SESSIONS)} or 'HH:MM-HH:MM@Area/City'")

    def allows(self, when: datetime) -> bool:
        for a, b, tz in self.windows:
            t = when.astimezone(tz).time()
            if (a <= t < b) if a < b else (t >= a or t < b):
                return True
        return False

    def __str__(self) -> str:
        return ",".join(self.names)


@dataclass(slots=True)
class Signal:
    symbol: str
    action: str                  # "buy" | "sell" | "flat"
    price: float | None
    stop_points: float | None
    target_points: float | None
    alert_id: str
    strategy: str

    @property
    def direction(self) -> int:
        return {"buy": 1, "sell": -1}.get(self.action, 0)


def _num(d: dict, key: str) -> float | None:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise WebhookError(f"{key} is not a number: {v!r}")


def resolve_symbol(raw: str, allowed: set[str]) -> str:
    s = str(raw).upper().split(":")[-1]              # "CME_MINI:MNQ1!" -> "MNQ1!"
    for key in sorted(allowed, key=len, reverse=True):
        if s.startswith(key):
            return key
    raise WebhookError(f"unknown symbol {raw!r}")


def parse_alert(body: bytes, secret: str, allowed: set[str], default_target_r: float) -> Signal:
    """Validate one alert body. Raises WebhookError with a clear reason."""
    try:
        d = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise WebhookError("body is not valid JSON")
    if not isinstance(d, dict):
        raise WebhookError("body must be a JSON object")
    if not secret or not hmac.compare_digest(str(d.get("secret", "")), secret):
        raise WebhookError("bad secret")
    action = str(d.get("action", "")).lower()
    if action not in ("buy", "sell", "flat"):
        raise WebhookError(f"action must be buy, sell or flat, got {d.get('action')!r}")
    sym = resolve_symbol(d.get("symbol", ""), allowed)
    alert_id = str(d.get("id") or f"{sym}-{action}-{time.time_ns()}")
    strategy = str(d.get("strategy", ""))[:40]
    if action == "flat":
        return Signal(sym, action, None, None, None, alert_id, strategy)
    price = _num(d, "price")
    if price is None or price <= 0:
        raise WebhookError("price is required for buy/sell")
    dirn = 1 if action == "buy" else -1
    stop, stop_pts = _num(d, "stop"), _num(d, "stop_points")
    if stop is not None:
        if (price - stop) * dirn <= 0:
            raise WebhookError(f"stop {stop} is on the wrong side of price {price} for {action}")
        stop_pts = abs(price - stop)
    if stop_pts is None or stop_pts <= 0:
        raise WebhookError("stop (price) or stop_points is required")
    target, tgt_pts, tgt_r = _num(d, "target"), _num(d, "target_points"), _num(d, "target_r")
    if target is not None:
        if (target - price) * dirn <= 0:
            raise WebhookError(f"target {target} is on the wrong side of price {price} for {action}")
        tgt_pts = abs(target - price)
    elif tgt_pts is None:
        tgt_pts = (tgt_r if tgt_r is not None else default_target_r) * stop_pts
    if tgt_pts <= 0:
        raise WebhookError("target must be positive")
    return Signal(sym, action, price, stop_pts, tgt_pts, alert_id, strategy)


class Journal:
    FIELDS = ["received_utc", "alert_id", "symbol", "action", "price", "stop_points",
              "target_points", "strategy", "status", "detail"]

    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", newline="") as f:
                csv.writer(f).writerow(self.FIELDS)

    def write(self, sig: Signal | None, status: str, detail: str = "") -> None:
        fields = ([sig.alert_id, sig.symbol, sig.action, sig.price, sig.stop_points,
                   sig.target_points, sig.strategy] if sig else [""] * 7)
        row = [datetime.now(timezone.utc).isoformat(timespec="seconds"), *fields, status, detail]
        with self.lock, open(self.path, "a", newline="") as f:
            csv.writer(f).writerow(row)


class WebhookService:
    """Transport-independent core: parse -> dedupe -> hand to `submit`.
    `submit(signal)` receives only valid, new signals (e.g. the
    ExecutionWorker bridge built by make_worker_submit)."""

    def __init__(self, secret: str, submit: Callable[[Signal], None], journal: Journal,
                 allowed: set[str] | None = None, default_target_r: float = 2.0,
                 dedupe_seconds: float = 3600, sessions: SessionFilter | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        """sessions: only accept buy/sell alerts inside these sessions (flat
        alerts are always accepted so a position can be closed any time)."""
        self.secret, self.submit, self.journal = secret, submit, journal
        self.allowed = allowed or set(INSTRUMENTS)
        self.default_target_r = default_target_r
        self.dedupe_s = dedupe_seconds
        self.sessions, self.clock = sessions, clock
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def handle(self, body: bytes) -> tuple[int, str]:
        try:
            sig = parse_alert(body, self.secret, self.allowed, self.default_target_r)
        except WebhookError as e:
            self.journal.write(None, "rejected", str(e))
            return (401 if str(e) == "bad secret" else 400), str(e)
        if self.sessions and sig.action != "flat" and not self.sessions.allows(self.clock()):
            why = f"outside session (allowed: {self.sessions})"
            self.journal.write(sig, "rejected", why)
            return 200, why                              # 200: a valid alert, deliberately ignored
        now = time.monotonic()
        with self._lock:
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.dedupe_s}
            if sig.alert_id in self._seen:
                self.journal.write(sig, "duplicate", "ignored")
                return 200, "duplicate ignored"
            self._seen[sig.alert_id] = now
        self.submit(sig)
        self.journal.write(sig, "accepted", "sent to execution")
        return 200, "accepted"


def make_worker_submit(worker, risk_usd: float) -> Callable[[Signal], None]:
    """Bridge: webhook Signal -> ExecutionWorker (guard + broker thread)."""
    def submit(sig: Signal) -> None:
        ts = time.time_ns()
        if sig.action == "flat":
            worker.flatten(sig.symbol, ts)
            return
        worker.tick(ts)                                  # book broker-side closes first
        worker.signal(BracketRequest(sig.symbol, sig.direction, risk_usd, sig.stop_points,
                                     sig.target_points, sig.price,
                                     f"tv:{sig.strategy}"[:31]), ts)
    return submit


def make_server(service: WebhookService, host: str = "127.0.0.1", port: int = 8080,
                path: str = "/tv") -> ThreadingHTTPServer:
    """HTTP front end. Only POST `path` is served; GET /health for monitoring."""
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, code: int, text: str) -> None:
            data = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):                                # noqa: N802
            self._reply(200, "ok") if self.path == "/health" else self._reply(404, "not found")

        def do_POST(self):                               # noqa: N802
            if self.path != path:
                return self._reply(404, "not found")
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                return self._reply(413 if n > MAX_BODY else 400, "bad length")
            self._reply(*service.handle(self.rfile.read(n)))

        def log_message(self, fmt, *args):               # keep the console readable
            pass

    return ThreadingHTTPServer((host, port), Handler)
