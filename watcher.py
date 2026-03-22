"""
watcher.py — File Watcher + Scheduler

Watches the ./csvs/ folder for new Robinhood CSV exports.
When a new file appears, it automatically:
  1. Parses the CSV
  2. Rebuilds the portfolio
  3. Runs the AI agent
  4. Sends notifications
  5. Saves the report

Also runs scheduled jobs (morning brief at 8am, risk check at market open/close).
"""

import os
import time
import hashlib
import logging
import schedule
import threading
from datetime import datetime
from pathlib import Path

from parser import parse_directory
from portfolio import build_portfolio
from agent import morning_brief, risk_report, strategy_breakdown_report, leap_monitor, custom_query
from notifier import send_notification
from reporter import save_report, save_json_snapshot

log = logging.getLogger(__name__)

# ── Config ───────────────────────────────────────────────────────────────────────

CSV_DIR     = Path("./csvs")
REPORTS_DIR = Path("./reports")
DATA_DIR    = Path("./data")

# How often to poll the CSV folder (seconds)
POLL_INTERVAL = 30

# ── State ────────────────────────────────────────────────────────────────────────

_known_hashes: set[str] = set()
_last_summary = None


def _file_hash(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def _load_known_hashes():
    """Load previously seen file hashes so we don't reprocess on restart."""
    hash_file = DATA_DIR / "seen_hashes.txt"
    if hash_file.exists():
        with open(hash_file) as f:
            return set(line.strip() for line in f if line.strip())
    return set()


def _save_known_hashes():
    DATA_DIR.mkdir(exist_ok=True)
    with open(DATA_DIR / "seen_hashes.txt", "w") as f:
        for h in _known_hashes:
            f.write(h + "\n")


# ── Pipeline ─────────────────────────────────────────────────────────────────────

def run_full_pipeline(trigger: str = "manual"):
    """Parse all CSVs, rebuild portfolio, run AI analysis, send report."""
    global _last_summary

    log.info(f"Running pipeline (trigger={trigger})…")

    # 1. Parse
    transactions = parse_directory(str(CSV_DIR))
    if not transactions:
        log.warning("No transactions found in CSV folder.")
        return

    log.info(f"Parsed {len(transactions)} transactions.")

    # 2. Build portfolio
    summary = build_portfolio(transactions)
    _last_summary = summary

    log.info(
        f"Portfolio: ${summary.total_market_value:,.2f} market value, "
        f"{len(summary.positions)} open positions, "
        f"${summary.total_unrealized_pl:+,.2f} unrealized P&L"
    )

    # 3. Save JSON snapshot for the dashboard
    REPORTS_DIR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)
    save_json_snapshot(summary, DATA_DIR / "latest_portfolio.json")

    # 4. Run the agent
    log.info("Running AI agent analysis…")

    if trigger in ("new_csv", "manual", "scheduled_morning"):
        report_text = morning_brief(summary)
        report_type = "morning_brief"
    elif trigger == "scheduled_risk":
        report_text = risk_report(summary)
        report_type = "risk_report"
    elif trigger == "scheduled_leap":
        report_text = leap_monitor(summary)
        report_type = "leap_monitor"
    else:
        report_text = morning_brief(summary)
        report_type = "brief"

    log.info("Agent response:\n" + report_text)

    # 5. Save report to file
    report_path = save_report(report_text, report_type)
    log.info(f"Report saved: {report_path}")

    # 6. Send notification
    send_notification(
        subject=f"TradeStack {report_type.replace('_', ' ').title()} — {datetime.now().strftime('%b %d')}",
        body=report_text
    )

    return summary, report_text


def run_custom_query(question: str):
    """Run a one-off custom question against the latest portfolio."""
    global _last_summary

    if _last_summary is None:
        log.info("No cached summary — running pipeline first…")
        result = run_full_pipeline(trigger="manual")
        if not result:
            return "No portfolio data available."
        _last_summary = result[0]

    return custom_query(_last_summary, question)


# ── File Watcher ──────────────────────────────────────────────────────────────────

def check_for_new_csvs():
    """Poll the CSV folder for new or changed files."""
    global _known_hashes

    CSV_DIR.mkdir(exist_ok=True)
    new_files = []

    for f in CSV_DIR.glob("*.csv"):
        h = _file_hash(f)
        if h not in _known_hashes:
            _known_hashes.add(h)
            new_files.append(f.name)

    if new_files:
        log.info(f"New CSV file(s) detected: {new_files}")
        _save_known_hashes()
        run_full_pipeline(trigger="new_csv")


def start_watcher():
    """Start the background file-watching loop."""
    _known_hashes.update(_load_known_hashes())
    log.info(f"Watching {CSV_DIR.resolve()} for new Robinhood CSV exports…")

    while True:
        try:
            check_for_new_csvs()
        except Exception as e:
            log.error(f"Watcher error: {e}")
        time.sleep(POLL_INTERVAL)


# ── Scheduler ─────────────────────────────────────────────────────────────────────

def setup_schedule():
    """Set up recurring scheduled jobs."""

    # Morning brief at 8:00 AM daily
    schedule.every().monday.at("08:00").do(run_full_pipeline, trigger="scheduled_morning")
    schedule.every().tuesday.at("08:00").do(run_full_pipeline, trigger="scheduled_morning")
    schedule.every().wednesday.at("08:00").do(run_full_pipeline, trigger="scheduled_morning")
    schedule.every().thursday.at("08:00").do(run_full_pipeline, trigger="scheduled_morning")
    schedule.every().friday.at("08:00").do(run_full_pipeline, trigger="scheduled_morning")

    # Risk check at market close (4:30 PM ET, adjust for your timezone)
    schedule.every().monday.at("16:30").do(run_full_pipeline, trigger="scheduled_risk")
    schedule.every().friday.at("16:30").do(run_full_pipeline, trigger="scheduled_risk")

    # LEAP monitor every Sunday evening
    schedule.every().sunday.at("19:00").do(run_full_pipeline, trigger="scheduled_leap")

    log.info("Scheduled jobs configured:")
    log.info("  - Morning brief: Mon–Fri 8:00 AM")
    log.info("  - Risk check:    Mon + Fri 4:30 PM")
    log.info("  - LEAP monitor:  Sunday 7:00 PM")


def run_scheduler():
    while True:
        schedule.run_pending()
        time.sleep(60)


# ── Entry Points ──────────────────────────────────────────────────────────────────

def start_all():
    """Start file watcher and scheduler in background threads."""
    setup_schedule()

    watcher_thread   = threading.Thread(target=start_watcher,   daemon=True)
    scheduler_thread = threading.Thread(target=run_scheduler,   daemon=True)

    watcher_thread.start()
    scheduler_thread.start()

    log.info("TradeStack agent running. Press Ctrl+C to stop.")
    log.info(f"Drop Robinhood CSV exports into: {CSV_DIR.resolve()}")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Shutting down TradeStack agent.")
