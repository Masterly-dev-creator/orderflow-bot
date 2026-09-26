"""TradingView webhook receiver -> AccountGuard -> broker.

  set TV_WEBHOOK_SECRET=<long random string>
  python run_webhook.py --execute dryrun --account-size 100000
  python run_webhook.py --execute ftmo --account-size 100000 --news 07:30:3
  python run_webhook.py --execute mt5 --account-size 100000 --mt5-symbols MNQ=NDX100
  python run_webhook.py --execute ibkr --account-size 25000 --ibkr-port 7497
  python run_webhook.py --execute dryrun --account-size 100000 --sessions ny_rth
  python run_webhook.py ... --sessions london,newyork      (his LuxAlgo windows)

Then expose the port publicly (TradingView only posts to ports 80/443), e.g.
  cloudflared tunnel --url http://localhost:8080
and use  https://<tunnel-host>/tv  as the alert's webhook URL. Alert message
format: see orderflow/webhook.py. Every alert is journaled to --journal.

dryrun sends nothing anywhere; ftmo / mt5 / ibkr place REAL orders (use a
free trial / paper account first). ftmo: credentials from env FTMO_LOGIN /
FTMO_PASSWORD / FTMO_SERVER, or the logged-in terminal if unset. mt5: any MT5
broker or prop firm (e.g. FundedNext) -- uses whatever account the running
MT5 terminal is logged into, no credentials here; set --mt5-symbols to the
firm's names (python mt5_check.py lists them).
"""
import argparse
import os
import secrets

from orderflow.config import INSTRUMENTS
from orderflow.execution import FTMO_SYMBOLS, DryRunExecutor, IBKRExecutor, MT5Executor
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.live_exec import ExecutionWorker
from orderflow.risk import DEFAULT_RISK_USD
from orderflow.webhook import Journal, SessionFilter, WebhookService, make_server, make_worker_submit


def parse_symbol_map(text: str) -> dict[str, str]:
    """'MNQ=NDX100,MES=SPX500' -> FTMO_SYMBOLS with those entries replaced."""
    out = dict(FTMO_SYMBOLS)
    for item in filter(None, (t.strip() for t in text.split(","))):
        key, sep, name = item.partition("=")
        key, name = key.strip().upper(), name.strip()
        if not sep or not name or key not in FTMO_SYMBOLS:
            raise ValueError(f"bad --mt5-symbols entry {item!r} (want e.g. MNQ=NDX100; "
                             f"keys: {', '.join(FTMO_SYMBOLS)})")
        out[key] = name
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", choices=("dryrun", "ftmo", "mt5", "ibkr"), default="dryrun")
    ap.add_argument("--account-size", type=float, required=True)
    ap.add_argument("--risk-usd", type=float, default=DEFAULT_RISK_USD)
    ap.add_argument("--default-target-r", type=float, default=2.0)
    ap.add_argument("--daily-loss-pct", type=float, default=5.0)
    ap.add_argument("--total-loss-pct", type=float, default=10.0)
    ap.add_argument("--news", action="append", default=[], help="blackout 'HH:MM[:min]' CT, repeatable")
    ap.add_argument("--no-weekend-flat", action="store_true")
    ap.add_argument("--mt5-path", default="",
                    help="terminal64.exe of the MT5 to use when several are installed (e.g. FTMO's)")
    ap.add_argument("--mt5-symbols", default="",
                    help="MT5 symbol names, e.g. 'MNQ=NDX100,MES=SPX500' (default: FTMO names)")
    ap.add_argument("--ibkr-port", type=int, default=7497)
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only if your tunnel needs it")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--path", default="/tv")
    ap.add_argument("--journal", default="calibration/webhook_journal.csv")
    ap.add_argument("--symbols", default="MNQ,MES,MGC,M6E", help="allowed internal symbols")
    ap.add_argument("--sessions", default="",
                    help="only accept buy/sell alerts in these sessions, comma-separated: asia, london, "
                         "newyork (his LuxAlgo UTC windows), ny_rth (08:30-15:00 CT), or "
                         "'HH:MM-HH:MM@Area/City'. Empty = no filter. Flat alerts always pass.")
    args = ap.parse_args()
    try:
        sessions = SessionFilter(args.sessions.split(",")) if args.sessions else None
        mt5_symbols = parse_symbol_map(args.mt5_symbols)
    except ValueError as e:
        ap.error(str(e))

    secret = os.environ.get("TV_WEBHOOK_SECRET", "")
    if len(secret) < 16:
        ap.error("set TV_WEBHOOK_SECRET (16+ chars), e.g. " + secrets.token_urlsafe(24))

    guard = AccountGuard(GuardConfig(args.account_size, args.daily_loss_pct, args.total_loss_pct,
                                     news_blackouts_ct=[(n[:5], int(n[6:] or 2)) for n in args.news],
                                     weekend_flat=not args.no_weekend_flat))
    if args.execute == "dryrun":
        def make():
            return DryRunExecutor(INSTRUMENTS, args.account_size)
    elif args.execute == "ftmo":
        def make():
            login = os.environ.get("FTMO_LOGIN")
            return MT5Executor(INSTRUMENTS, mt5_symbols, login=int(login) if login else None,
                               password=os.environ.get("FTMO_PASSWORD"), server=os.environ.get("FTMO_SERVER"),
                               path=args.mt5_path or None)
    elif args.execute == "mt5":
        def make():
            return MT5Executor(INSTRUMENTS, mt5_symbols, path=args.mt5_path or None)
    else:
        def make():
            return IBKRExecutor(INSTRUMENTS, port=args.ibkr_port)
    worker = ExecutionWorker(make, guard).start()

    service = WebhookService(secret, make_worker_submit(worker, args.risk_usd), Journal(args.journal),
                             allowed={s.strip().upper() for s in args.symbols.split(",")},
                             default_target_r=args.default_target_r, sessions=sessions)
    server = make_server(service, args.host, args.port, args.path)
    print(f"webhook: POST http://{args.host}:{args.port}{args.path}  ({args.execute}, "
          f"${args.risk_usd:.0f}/trade, limits {args.daily_loss_pct}%/{args.total_loss_pct}% of "
          f"{args.account_size:,.0f}, sessions: {sessions or 'all'})  journal -> {args.journal}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        worker.stop()


if __name__ == "__main__":
    main()
