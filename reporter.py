"""
reporter.py — Save reports and portfolio snapshots to disk.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from dataclasses import asdict

from portfolio import PortfolioSummary


def save_report(text: str, report_type: str, reports_dir: str = "./reports") -> str:
    """Save a text report to the reports folder. Returns the file path."""
    Path(reports_dir).mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename  = f"{report_type}_{timestamp}.txt"
    filepath  = os.path.join(reports_dir, filename)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(f"TradeStack Report: {report_type.replace('_', ' ').title()}\n")
        f.write(f"Generated: {datetime.now().strftime('%B %d, %Y at %I:%M %p')}\n")
        f.write("=" * 60 + "\n\n")
        f.write(text)

    return filepath


def save_json_snapshot(summary: PortfolioSummary, path) -> None:
    """
    Save a JSON snapshot of the portfolio for the web dashboard to consume.
    The Flask app can serve this as /api/snapshot instead of calling Robinhood live.
    """
    snapshot = {
        "generated_at": datetime.now().isoformat(),
        "summary": {
            "total_market_value":   round(summary.total_market_value, 2),
            "total_cost_basis":     round(summary.total_cost_basis, 2),
            "total_unrealized_pl":  round(summary.total_unrealized_pl, 2),
            "total_unrealized_pct": round(summary.total_unrealized_pct, 2),
            "total_realized_pl":    round(summary.total_realized_pl, 2),
            "dividends_total":      round(summary.dividends_total, 2),
            "win_rate":             round(summary.win_rate, 1),
            "win_count":            summary.win_count,
            "loss_count":           summary.loss_count,
            "position_count":       len(summary.positions),
        },
        "positions": [
            {
                "symbol":           p.display_name,
                "underlying":       p.underlying,
                "asset_type":       p.asset_type,
                "strategy":         p.strategy,
                "option_type":      p.option_type,
                "strike":           p.strike,
                "expiry":           p.expiry,
                "days_to_expiry":   p.days_to_expiry,
                "quantity":         round(p.quantity, 4),
                "avg_cost":         round(p.avg_cost, 4),
                "current_price":    round(p.current_price, 4) if p.current_price else None,
                "market_value":     round(p.market_value, 2),
                "cost_basis":       round(p.total_cost_basis, 2),
                "unrealized_pl":    round(p.unrealized_pl, 2),
                "unrealized_pl_pct": round(p.unrealized_pl_pct, 2),
                "sector":           p.sector,
            }
            for p in summary.positions
        ],
        "realized_trades": [
            {
                "symbol":     t.symbol,
                "strategy":   t.strategy,
                "asset_type": t.asset_type,
                "open_date":  t.open_date,
                "close_date": t.close_date,
                "quantity":   round(t.quantity, 4),
                "cost_basis": round(t.cost_basis, 2),
                "proceeds":   round(t.proceeds, 2),
                "pl":         round(t.pl, 2),
                "pl_pct":     round(t.pl_pct, 2),
            }
            for t in summary.realized_trades[:200]   # cap at 200 for size
        ],
        "strategy_breakdown": {
            k: {
                "market_value":  round(v["market_value"], 2),
                "cost_basis":    round(v["cost_basis"], 2),
                "unrealized_pl": round(v["unrealized_pl"], 2),
                "count":         v["count"],
            }
            for k, v in summary.strategy_breakdown.items()
        },
        "sector_breakdown": {
            k: round(v, 2) for k, v in summary.sector_breakdown.items()
        },
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2)
