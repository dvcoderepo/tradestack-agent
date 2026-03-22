#!/usr/bin/env python3
"""
main.py — TradeStack Agent CLI

Usage:
  python main.py run          # Parse CSVs, run full pipeline once
  python main.py watch        # Start file watcher + scheduler (runs forever)
  python main.py brief        # Morning brief only
  python main.py risk         # Risk report only
  python main.py leaps        # LEAP monitor only
  python main.py strategy     # Strategy P&L breakdown
  python main.py ask "..."    # Ask the agent a custom question
  python main.py demo         # Run with sample data (no real CSVs needed)
"""

import sys
import os
import logging
import json
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()

# ── Logging ──────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/tradestack.log", mode="a"),
    ]
)
log = logging.getLogger(__name__)

# Suppress noisy third-party loggers
logging.getLogger("yfinance").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("peewee").setLevel(logging.WARNING)


def check_env():
    """Warn about missing environment variables."""
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        print("\n⚠  ANTHROPIC_API_KEY not set.")
        print("   export ANTHROPIC_API_KEY=your_key_here\n")
        sys.exit(1)


def ensure_dirs():
    for d in ["csvs", "data", "reports", "logs"]:
        Path(d).mkdir(exist_ok=True)


def load_portfolio():
    from parser import parse_directory
    from portfolio import build_portfolio

    csv_count = len(list(Path("./csvs").glob("*.csv")))
    if csv_count == 0:
        print("\n⚠  No CSV files found in ./csvs/")
        print("   Export from Robinhood: Account → Reports & Statements → Generate Report")
        print("   Then drop the downloaded CSV into the ./csvs/ folder.\n")
        sys.exit(1)

    print(f"Parsing {csv_count} CSV file(s)…")
    transactions = parse_directory("./csvs")
    print(f"  {len(transactions)} transactions found.")

    print("Building portfolio (fetching live prices)…")
    summary = build_portfolio(transactions)
    print(f"  {len(summary.positions)} open positions | ${summary.total_market_value:,.2f} market value\n")

    return summary


def cmd_run():
    from watcher import run_full_pipeline
    run_full_pipeline(trigger="manual")


def cmd_watch():
    from watcher import start_all
    start_all()


def cmd_brief():
    from agent import morning_brief
    summary = load_portfolio()
    print("\n" + "="*60)
    print(morning_brief(summary))
    print("="*60)


def cmd_risk():
    from agent import risk_report
    summary = load_portfolio()
    print("\n" + "="*60)
    print(risk_report(summary))
    print("="*60)


def cmd_leaps():
    from agent import leap_monitor
    summary = load_portfolio()
    print("\n" + "="*60)
    print(leap_monitor(summary))
    print("="*60)


def cmd_strategy():
    from agent import strategy_breakdown_report
    summary = load_portfolio()
    print("\n" + "="*60)
    print(strategy_breakdown_report(summary))
    print("="*60)


def cmd_ask(question: str):
    from agent import custom_query
    summary = load_portfolio()
    print("\n" + "="*60)
    print(custom_query(summary, question))
    print("="*60)


def cmd_demo():
    """
    Generate synthetic demo transactions and run the full agent pipeline.
    No real CSVs needed — useful for testing setup.
    """
    from parser import Transaction
    from portfolio import build_portfolio
    from agent import morning_brief

    print("Running in DEMO MODE with synthetic data…\n")

    demo_transactions = [
        # Long-term stocks
        Transaction("01/15/2024","01/16/2024","01/17/2024","AAPL","Apple Inc","Buy",10,165.0,-1650.0),
        Transaction("03/01/2024","03/02/2024","03/04/2024","MSFT","Microsoft Corp","Buy",5,380.0,-1900.0),
        Transaction("06/10/2024","06/11/2024","06/12/2024","NVDA","NVIDIA Corp","Buy",3,800.0,-2400.0),
        Transaction("08/20/2024","08/21/2024","08/22/2024","SPY","SPDR S&P 500 ETF","Buy",8,540.0,-4320.0),

        # Realized trades
        Transaction("02/01/2024","02/02/2024","02/03/2024","TSLA","Tesla Inc","Buy",5,200.0,-1000.0),
        Transaction("04/15/2024","04/16/2024","04/17/2024","TSLA","Tesla Inc","Sell",5,240.0,1200.0),

        # LEAP options (description triggers option detection + >365 day expiry)
        Transaction("09/05/2024","09/06/2024","09/08/2024",
                    "AAPL 01/15/2026 Call $200.00",
                    "AAPL 01/15/2026 Call $200.00","Buy",2,8.50,-1700.0),
        Transaction("10/01/2024","10/02/2024","10/03/2024",
                    "SPY 12/19/2025 Call $580.00",
                    "SPY 12/19/2025 Call $580.00","Buy",3,12.0,-3600.0),

        # Short-term option (day_trade category)
        Transaction("11/01/2024","11/02/2024","11/04/2024",
                    "NVDA 03/21/2025 Call $150.00",
                    "NVDA 03/21/2025 Call $150.00","Buy",1,5.0,-500.0),

        # Dividend
        Transaction("12/15/2024","12/16/2024","12/17/2024","MSFT","Microsoft Dividend","CDIV",0,0,45.0),
    ]

    # Set asset types and sides (normally parser does this)
    for t in demo_transactions:
        from parser import _detect_asset_type, _classify_side, _parse_option_fields, _classify_strategy
        t.asset_type = _detect_asset_type(t.instrument, t.description)
        t.side = _classify_side(t.trans_code, t.description)
        if t.asset_type == "option":
            und, exp, otype, strike = _parse_option_fields(t.instrument, t.description)
            t.underlying, t.expiry, t.option_type, t.strike = und, exp, otype, strike
        else:
            t.underlying = t.instrument.upper()
        t.strategy = _classify_strategy(t)

    print(f"Generated {len(demo_transactions)} demo transactions.\n")
    print("Building portfolio (fetching live prices from Yahoo Finance)…")

    summary = build_portfolio(demo_transactions)
    print(f"  {len(summary.positions)} open positions | ${summary.total_market_value:,.2f} market value\n")

    print("Running AI morning brief…\n" + "="*60)
    result = morning_brief(summary)
    print(result)
    print("="*60)


# ── Entry point ──────────────────────────────────────────────────────────────────

def main():
    ensure_dirs()

    args = sys.argv[1:]
    cmd  = args[0].lower() if args else "help"

    if cmd == "demo":
        check_env()
        cmd_demo()
    elif cmd == "run":
        check_env()
        cmd_run()
    elif cmd == "watch":
        check_env()
        cmd_watch()
    elif cmd == "brief":
        check_env()
        cmd_brief()
    elif cmd == "risk":
        check_env()
        cmd_risk()
    elif cmd in ("leap", "leaps"):
        check_env()
        cmd_leaps()
    elif cmd == "strategy":
        check_env()
        cmd_strategy()
    elif cmd == "ask":
        check_env()
        if len(args) < 2:
            print('Usage: python main.py ask "your question here"')
            sys.exit(1)
        cmd_ask(" ".join(args[1:]))
    elif cmd == "noai":
        from parser import parse_directory
        from portfolio import build_portfolio
        from reporter import save_json_snapshot
        from pathlib import Path

        summary = load_portfolio()
        save_json_snapshot(summary, Path("data/latest_portfolio.json"))

        print(f"\nPortfolio Value:   ${summary.total_market_value:,.2f}")
        print(f"Cost Basis:        ${summary.total_cost_basis:,.2f}")
        print(f"Unrealized P&L:    ${summary.total_unrealized_pl:+,.2f} ({summary.total_unrealized_pct:+.1f}%)")
        print(f"Realized P&L:      ${summary.total_realized_pl:+,.2f}")
        print(f"Win Rate:          {summary.win_rate:.1f}%")
        print(f"Open Positions:    {len(summary.positions)}")
        print(f"\nSnapshot saved to data/latest_portfolio.json")

    else:
        print(__doc__)

if __name__ == "__main__":
    main()
