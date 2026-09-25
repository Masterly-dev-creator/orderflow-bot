"""python -m tests.test_adapters  (also pytest-compatible).
fetch_to_cache: atomic write (never leaves a trusted partial file), retries
server errors, raises client errors at once. Fake client, no network."""
import os
import tempfile
import time

from databento.common.error import BentoClientError, BentoServerError

from orderflow.adapters import fetch_to_cache

time.sleep = lambda s: None                       # no real backoff in tests


class FakeClient:
    def __init__(self, failures, error=BentoServerError):
        self.failures, self.error, self.calls = failures, error, 0
        self.timeseries = self

    def get_range(self, path, **req):
        self.calls += 1
        with open(path, "wb") as f:               # partial write before failing
            f.write(b"partial")
        if self.calls <= self.failures:
            raise self.error(http_status=504, message="The remote gateway timed out.")
        with open(path, "wb") as f:
            f.write(b"complete")


d = tempfile.mkdtemp()
p = os.path.join(d, "x.dbn")

c = FakeClient(failures=2)
fetch_to_cache(c, p, schema="mbo")
assert c.calls == 3 and open(p, "rb").read() == b"complete" and not os.path.exists(p + ".part")

p2 = os.path.join(d, "y.dbn")
c = FakeClient(failures=10)
try:
    fetch_to_cache(c, p2, retries=3, schema="mbo")
    raise AssertionError("should give up")
except BentoServerError:
    pass
assert c.calls == 3 and not os.path.exists(p2) and not os.path.exists(p2 + ".part")

p3 = os.path.join(d, "z.dbn")
c = FakeClient(failures=1, error=BentoClientError)
try:
    fetch_to_cache(c, p3, schema="mbo")
    raise AssertionError("client errors must raise")
except BentoClientError:
    pass
assert c.calls == 1 and not os.path.exists(p3)
print("ALL ADAPTER TESTS PASSED — atomic cache write, server-error retry, client-error no-retry")
