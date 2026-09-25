"""Databento adapters — same hub for historical and live, so backtest and
live run identical code. Live API evolves: verify call signatures against
current databento-python docs before first run."""
from __future__ import annotations

from orderflow.config import InstrumentConfig
from orderflow.hub import MarketDataHub

DATASET = "GLBX.MDP3"     # one dataset covers MNQ, MES, MGC, M6E, full CME


def fetch_to_cache(client, path: str, retries: int = 4, **req) -> None:
    """get_range(**req) into `path`, safely: downloads to `path.part` and
    renames only on success (a failed request can never leave a file the
    cache would trust), retrying server-side errors (5xx / gateway
    timeouts, seen on real 2025 pulls) with backoff. Client errors (4xx:
    bad symbol, no entitlement) are raised at once -- retrying cannot fix them."""
    import os
    import time

    from databento.common.error import BentoClientError
    tmp = path + ".part"
    for attempt in range(1, retries + 1):
        try:
            client.timeseries.get_range(**req, path=tmp)
            os.replace(tmp, path)
            return
        except BentoClientError:
            raise
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            if attempt == retries:
                raise
            time.sleep(10 * 2 ** (attempt - 1))          # 10s, 20s, 40s


def backfill(hub: MarketDataHub, cfg: InstrumentConfig, start: str, end: str,
             api_key: str | None = None, cache_dir: str | None = ".") -> int:
    """Replay historical MBO. MBO is on the order of GBs/day per instrument —
    keep Phase 1 windows short (hours). BILLED (e.g. MNQ 2h ~$1.58), so with
    `cache_dir` the raw DBN is kept as mbo_{symbol}_{start}_{end}.dbn and the
    same window is never billed twice."""
    import os

    import databento as db
    req = dict(dataset=DATASET, schema="mbo", symbols=[cfg.dbn_symbol],
               start=start, end=end)
    if cache_dir is None:
        client = db.Historical(key=api_key) if api_key else db.Historical()
        data = client.timeseries.get_range(**req)
    else:
        tag = f"{start}_{end}".replace(":", "")
        path = os.path.join(cache_dir, f"mbo_{cfg.dbn_symbol}_{tag}.dbn")
        if not os.path.exists(path):
            client = db.Historical(key=api_key) if api_key else db.Historical()
            fetch_to_cache(client, path, **req)
        data = db.DBNStore.from_file(path)
    n = 0
    for rec in data:
        hub.process_record(cfg.symbol, rec)
        n += 1
    return n


def stream_live(hub: MarketDataHub, cfg: InstrumentConfig,
                api_key: str | None = None, start: str | None = None) -> None:
    """Blocks forever. One connection per instrument — routing is the stream
    binding itself (no instrument_id mapping). `start` replays history into
    the stream first: use it to warm up the order book before going live."""
    import databento as db
    live = db.Live(key=api_key) if api_key else db.Live()
    live.subscribe(dataset=DATASET, schema="mbo", symbols=[cfg.dbn_symbol],
                   start=start)
    live.add_callback(lambda rec: hub.process_record(cfg.symbol, rec))
    live.run()


def recent_ranges(cfg: InstrumentConfig, end: str, n: int = 14, api_key: str | None = None,
                  cache_dir: str | None = ".") -> list[tuple[int, float]]:
    """(bar start ns, high-low range) of the last `n` one-minute bars before
    `end` (UTC ISO), oldest first, from ohlcv-1m -- to seed RiskModel's ATR with the overnight
    bars a replay or a live start does not have. ~$0.0002/hour of bars.
    Looks back 3 h, then 4 days (Sunday open / halt / holiday gaps)."""
    import os
    from datetime import datetime, timedelta

    import databento as db
    client = db.Historical(key=api_key) if api_key else db.Historical()
    t_end = datetime.fromisoformat(end)
    for back in (timedelta(hours=3), timedelta(days=4)):
        start = (t_end - back).isoformat()
        req = dict(dataset=DATASET, schema="ohlcv-1m", symbols=[cfg.dbn_symbol],
                   start=start, end=end)
        if cache_dir is None:
            data = client.timeseries.get_range(**req)
        else:
            tag = f"{start}_{end}".replace(":", "")
            path = os.path.join(cache_dir, f"ohlcv1m_{cfg.dbn_symbol}_{tag}.dbn")
            if not os.path.exists(path):
                fetch_to_cache(client, path, **req)
            data = db.DBNStore.from_file(path)
        ranges = [(r.ts_event, (r.high - r.low) / 1_000_000_000) for r in data]
        if len(ranges) >= n:
            return ranges[-n:]
    return ranges


OPTION_SCHEMAS = ("definition", "statistics", "tbbo")


def _option_store(client, label: str, symbols: list[str], schema: str, day: str,
                  cache_dir: str | None):
    """One day of one option parent group. With `cache_dir`, the raw DBN is
    kept as {schema}_{label}_{day}.dbn (same names as diag_nq_*.py) and a
    cached file is never billed again."""
    import os
    from datetime import date, timedelta

    import databento as db
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    req = dict(dataset=DATASET, schema=schema, stype_in="parent",
               symbols=symbols, start=day, end=end)
    if cache_dir is None:
        return client.timeseries.get_range(**req)
    path = os.path.join(cache_dir, f"{schema}_{label.replace('.', '_')}_{day}.dbn")
    if not os.path.exists(path):
        fetch_to_cache(client, path, **req)
    return db.DBNStore.from_file(path)


def options_backfill(engine, day: str, groups: dict[str, list[str]] | None = None,
                     cache_dir: str | None = ".", api_key: str | None = None,
                     schemas: tuple[str, ...] = OPTION_SCHEMAS) -> int:
    """Replay one UTC day of NQ/MNQ option definitions + statistics + tbbo
    into an OptionsEngine, all streams merged by ts_recv so every definition
    lands before the trades that use it. BILLED unless cached, per day for
    all four groups (2025-11 metadata.get_cost): definition ~$0.057,
    statistics ~$0.22, tbbo ~$0.08. GEX only needs definition + statistics."""
    import heapq

    import databento as db
    from orderflow.options import OPTION_PARENT_GROUPS
    client = db.Historical(key=api_key) if api_key else db.Historical()
    streams = [iter(_option_store(client, label, syms, schema, day, cache_dir))
               for label, syms in (groups or OPTION_PARENT_GROUPS).items()
               for schema in schemas]
    n = 0
    for rec in heapq.merge(*streams, key=lambda r: r.ts_recv):
        engine.process_record(rec)
        n += 1
    return n


def options_stream_live(engine, parents: list[str] | None = None,
                        api_key: str | None = None, start: str | None = None) -> None:
    """Blocks forever. Subscribes definition + statistics + tbbo for the
    option parents on one connection. Pass `start` (e.g. today's 17:00 CT
    session open, or yesterday's for OI) so the intraday replay delivers the
    definitions and OI before live trades -- trades on unknown instruments
    are only counted in engine.flow.unknown_volume. NOT yet run against the
    live gateway: verify against current databento-python docs first."""
    import databento as db
    from orderflow.options import ALL_OPTION_PARENTS
    live = db.Live(key=api_key) if api_key else db.Live()
    for schema in OPTION_SCHEMAS:
        live.subscribe(dataset=DATASET, schema=schema, stype_in="parent",
                       symbols=parents or ALL_OPTION_PARENTS, start=start)
    live.add_callback(engine.process_record)   # thread-safe: takes engine.lock
    live.run()