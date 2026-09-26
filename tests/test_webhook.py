"""python -m tests.test_webhook  (also pytest-compatible).
TradingView webhook: payload validation, symbol mapping, secret, dedupe,
journal, and an end-to-end HTTP round trip on localhost through the
ExecutionWorker + AccountGuard to the dry-run executor. No network."""
import csv
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request

from orderflow.config import INSTRUMENTS
from orderflow.execution import DryRunExecutor
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.live_exec import ExecutionWorker
from orderflow.webhook import (Journal, WebhookError, WebhookService, make_server,
                               make_worker_submit, parse_alert, resolve_symbol)

SECRET = "s3cret-s3cret-s3cret"
ALLOWED = set(INSTRUMENTS)


def body(**kw):
    return json.dumps({"secret": SECRET, **kw}).encode()


def rejects(b, why):
    try:
        parse_alert(b, SECRET, ALLOWED, 2.0)
    except WebhookError as e:
        assert why in str(e), (why, str(e))
        return
    raise AssertionError(f"expected rejection: {why}")


# ---------------------------------------------------------------- parsing
assert resolve_symbol("MNQ1!", ALLOWED) == "MNQ"
assert resolve_symbol("CME_MINI:MNQZ2026", ALLOWED) == "MNQ"
assert resolve_symbol("mes1!", ALLOWED) == "MES" and resolve_symbol("M6EZ6", ALLOWED) == "M6E"
s = parse_alert(body(symbol="MNQ1!", action="buy", price=25000, stop=24960, target_r=2.5, id="a1"),
                SECRET, ALLOWED, 2.0)
assert (s.symbol, s.direction, s.stop_points, s.target_points, s.alert_id) == ("MNQ", 1, 40, 100, "a1")
s = parse_alert(body(symbol="MNQ", action="sell", price=25000, stop_points=30, target=24910),
                SECRET, ALLOWED, 2.0)
assert (s.direction, s.stop_points, s.target_points) == (-1, 30, 90)
s = parse_alert(body(symbol="MNQ", action="sell", price="25000", stop_points="20"), SECRET, ALLOWED, 3.0)
assert s.target_points == 60                          # default R, numbers as strings OK
assert parse_alert(body(symbol="MES", action="FLAT"), SECRET, ALLOWED, 2.0).action == "flat"
rejects(json.dumps({"secret": "nope", "symbol": "MNQ", "action": "buy"}).encode(), "bad secret")
rejects(b"not json", "not valid JSON")
rejects(b"[1,2]", "JSON object")
rejects(body(symbol="ES1!", action="buy", price=1, stop_points=1), "unknown symbol")
rejects(body(symbol="MNQ", action="hold"), "action must be")
rejects(body(symbol="MNQ", action="buy", stop_points=10), "price is required")
rejects(body(symbol="MNQ", action="buy", price=100), "stop (price) or stop_points is required")
rejects(body(symbol="MNQ", action="buy", price=100, stop=101), "wrong side")
rejects(body(symbol="MNQ", action="sell", price=100, stop=110, target=105), "wrong side")
rejects(body(symbol="MNQ", action="buy", price="abc", stop_points=5), "not a number")
print("parsing passed")

# ---------------------------------------------------------------- service: dedupe + journal
d = tempfile.mkdtemp()
jpath = os.path.join(d, "j.csv")
got = []
svc = WebhookService(SECRET, got.append, Journal(jpath), ALLOWED, 2.0)
b = body(symbol="MNQ", action="buy", price=25000, stop_points=40, id="dup1")
assert svc.handle(b) == (200, "accepted")
assert svc.handle(b) == (200, "duplicate ignored")
assert svc.handle(b"garbage")[0] == 400
assert svc.handle(json.dumps({"secret": "x"}).encode())[0] == 401
assert len(got) == 1
rows = list(csv.DictReader(open(jpath)))
assert [r["status"] for r in rows] == ["accepted", "duplicate", "rejected", "rejected"]
assert rows[2]["detail"] == "body is not valid JSON" and rows[3]["detail"] == "bad secret"
print("service passed")

# ---------------------------------------------------------------- session filter
from datetime import datetime, timezone  # noqa: E402

from orderflow.webhook import SessionFilter  # noqa: E402


def utc(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


ny = SessionFilter(["newyork"])                       # his LuxAlgo 13:00-22:00 UTC
assert ny.allows(utc(2026, 1, 5, 13, 0)) and ny.allows(utc(2026, 1, 5, 21, 59))
assert not ny.allows(utc(2026, 1, 5, 12, 59)) and not ny.allows(utc(2026, 1, 5, 22, 0))
ld = SessionFilter(["london"])
assert ld.allows(utc(2026, 1, 5, 7, 0)) and not ld.allows(utc(2026, 1, 5, 16, 0))
rth = SessionFilter(["ny_rth"])                       # 08:30-15:00 Chicago, DST-aware
assert rth.allows(utc(2026, 1, 5, 14, 30)) and not rth.allows(utc(2026, 1, 5, 14, 29))   # CST: 08:30 = 14:30 UTC
assert rth.allows(utc(2026, 7, 6, 13, 30)) and not rth.allows(utc(2026, 7, 6, 13, 29))   # CDT: 08:30 = 13:30 UTC
over = SessionFilter(["22:00-02:00@UTC"])             # crosses midnight
assert over.allows(utc(2026, 1, 5, 23, 0)) and over.allows(utc(2026, 1, 6, 1, 59))
assert not over.allows(utc(2026, 1, 6, 2, 0))
both = SessionFilter(["asia", "newyork"])
assert both.allows(utc(2026, 1, 5, 3, 0)) and both.allows(utc(2026, 1, 5, 15, 0))
assert not both.allows(utc(2026, 1, 5, 10, 0))
for bad in ("mars", "25:00-26:00@UTC", "09:00-10:00@Not/AZone"):
    try:
        SessionFilter([bad])
        raise AssertionError(f"should reject {bad}")
    except ValueError:
        pass

clock = {"now": utc(2026, 1, 5, 10, 0)}               # 04:00 CT: outside ny_rth
got2 = []
svc2 = WebhookService(SECRET, got2.append, Journal(os.path.join(d, "sess.csv")), ALLOWED, 2.0,
                      sessions=rth, clock=lambda: clock["now"])
code, text = svc2.handle(body(symbol="MNQ", action="buy", price=25000, stop_points=40, id="s1"))
assert code == 200 and text.startswith("outside session") and not got2
assert svc2.handle(body(symbol="MNQ", action="flat", id="s2"))[1] == "accepted"   # flat always passes
clock["now"] = utc(2026, 1, 5, 15, 0)                 # 09:00 CT: inside
assert svc2.handle(body(symbol="MNQ", action="buy", price=25000, stop_points=40, id="s3"))[1] == "accepted"
assert [g.alert_id for g in got2] == ["s2", "s3"]
srows = list(csv.DictReader(open(os.path.join(d, "sess.csv"))))
assert srows[0]["status"] == "rejected" and "outside session (allowed: ny_rth)" in srows[0]["detail"]
print("session filter passed")

# ---------------------------------------------------------------- end to end over HTTP
logs = []
dry = DryRunExecutor(INSTRUMENTS, 100_000, log=logs.append)
worker = ExecutionWorker(lambda: dry, AccountGuard(GuardConfig(100_000, weekend_flat=False)),
                         log=logs.append).start()
svc = WebhookService(SECRET, make_worker_submit(worker, 300.0), Journal(os.path.join(d, "e2e.csv")),
                     ALLOWED, 2.0)
srv = make_server(svc, "127.0.0.1", 0)                # port 0 = any free port
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def post(data, path="/tv"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
    assert r.read() == b"ok"
assert post(body(symbol="MNQ1!", action="buy", price=25000, stop=24960, id="e1")) == (200, "accepted")
assert post(body(symbol="MNQ1!", action="buy", price=25000, stop=24960, id="e1")) == (200, "duplicate ignored")
assert post(json.dumps({"secret": "wrong"}).encode())[0] == 401
assert post(body(symbol="MNQ", action="buy"), path="/other")[0] == 404
for _ in range(100):                                  # let the execution thread work
    if dry.orders:
        break
    time.sleep(0.05)
time.sleep(0.2)
assert len(dry.orders) == 1
req, res = dry.orders[0]
# $300 risk / (40 pt x $2) = 3 contracts; SL 24960, TP 2R = 25080
assert (req.symbol, req.direction, res.quantity, res.stop, res.target) == ("MNQ", 1, 3, 24960.0, 25080.0)
assert any("BUY 3" in m for m in logs), logs
srv.shutdown()
worker.stop()
print("ALL WEBHOOK TESTS PASSED — parsing, secret, dedupe, journal, HTTP -> guard -> dry-run execution")
