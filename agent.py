"""
agent.py — TradeStack AI Agent

An Anthropic-powered agent that reasons over your portfolio data.
It has access to tools that call back into the portfolio engine and market data,
then produces structured reports, risk alerts, and insights.
"""

import anthropic
import json
import os
import logging
from datetime import datetime
from typing import Optional

from portfolio import PortfolioSummary, Position, RealizedTrade
from market import get_current_price, get_price_history, get_ticker_info, get_option_iv

log = logging.getLogger(__name__)

client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))


# ── Tool Definitions ────────────────────────────────────────────────────────────

TOOLS = [
    {
        "name": "get_portfolio_summary",
        "description": (
            "Returns the full portfolio summary: open positions, total market value, "
            "cost basis, unrealized P&L, and strategy breakdown (day_trade / leap / long_term)."
        ),
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "get_positions_by_strategy",
        "description": "Returns positions filtered by strategy. strategy must be one of: day_trade, leap, long_term, all.",
        "input_schema": {
            "type": "object",
            "properties": {
                "strategy": {
                    "type": "string",
                    "enum": ["day_trade", "leap", "long_term", "all"]
                }
            },
            "required": ["strategy"]
        }
    },
    {
        "name": "get_expiring_options",
        "description": "Returns all open option positions expiring within the given number of days.",
        "input_schema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Options expiring within this many days."}
            },
            "required": ["days"]
        }
    },
    {
        "name": "get_realized_pl_summary",
        "description": "Returns realized P&L summary: total gains/losses, win rate, best and worst trades.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "get_risk_flags",
        "description": (
            "Scans all positions for risk flags: large drawdowns, options near expiry, "
            "over-concentrated positions, and positions down more than a threshold."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "drawdown_threshold_pct": {
                    "type": "number",
                    "description": "Flag positions down more than this % (e.g. 20 = 20%). Default 20."
                }
            }
        }
    },
    {
        "name": "get_sector_allocation",
        "description": "Returns allocation breakdown by market sector for stock positions.",
        "input_schema": {"type": "object", "properties": {}}
    },
    {
        "name": "get_ticker_news_summary",
        "description": "Returns ticker company info and recent context for a given symbol.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker symbol, e.g. AAPL"}
            },
            "required": ["ticker"]
        }
    },
    {
        "name": "get_strategy_pl_breakdown",
        "description": "Returns P&L broken down by strategy: day_trade vs leap vs long_term.",
        "input_schema": {"type": "object", "properties": {}}
    },
]


# ── Tool Execution ──────────────────────────────────────────────────────────────

def execute_tool(name: str, inputs: dict, summary: PortfolioSummary) -> dict:
    """Route tool calls to the appropriate function."""

    if name == "get_portfolio_summary":
        return {
            "total_market_value":    round(summary.total_market_value, 2),
            "total_cost_basis":      round(summary.total_cost_basis, 2),
            "total_unrealized_pl":   round(summary.total_unrealized_pl, 2),
            "total_unrealized_pct":  round(summary.total_unrealized_pct, 2),
            "total_realized_pl":     round(summary.total_realized_pl, 2),
            "dividends_received":    round(summary.dividends_total, 2),
            "position_count":        len(summary.positions),
            "strategy_breakdown":    {
                k: {
                    "market_value":   round(v["market_value"], 2),
                    "cost_basis":     round(v["cost_basis"], 2),
                    "unrealized_pl":  round(v["unrealized_pl"], 2),
                    "position_count": v["count"],
                }
                for k, v in summary.strategy_breakdown.items()
            },
        }

    if name == "get_positions_by_strategy":
        strategy = inputs.get("strategy", "all")
        positions = (
            summary.positions if strategy == "all"
            else [p for p in summary.positions if p.strategy == strategy]
        )
        return {
            "positions": [
                {
                    "symbol":          p.display_name,
                    "underlying":      p.underlying,
                    "asset_type":      p.asset_type,
                    "strategy":        p.strategy,
                    "quantity":        round(p.quantity, 4),
                    "avg_cost":        round(p.avg_cost, 4),
                    "current_price":   round(p.current_price, 4) if p.current_price else None,
                    "market_value":    round(p.market_value, 2),
                    "cost_basis":      round(p.total_cost_basis, 2),
                    "unrealized_pl":   round(p.unrealized_pl, 2),
                    "unrealized_pct":  round(p.unrealized_pl_pct, 2),
                    "days_to_expiry":  p.days_to_expiry,
                    "sector":          p.sector,
                }
                for p in positions
            ]
        }

    if name == "get_expiring_options":
        days = inputs.get("days", 90)
        expiring = [
            p for p in summary.positions
            if p.is_option and p.days_to_expiry is not None and p.days_to_expiry <= days
        ]
        expiring.sort(key=lambda p: p.days_to_expiry or 9999)
        return {
            "expiring_options": [
                {
                    "symbol":         p.display_name,
                    "underlying":     p.underlying,
                    "option_type":    p.option_type,
                    "strike":         p.strike,
                    "expiry":         p.expiry,
                    "days_to_expiry": p.days_to_expiry,
                    "quantity":       round(p.quantity, 0),
                    "cost_basis":     round(p.total_cost_basis, 2),
                    "market_value":   round(p.market_value, 2),
                    "unrealized_pl":  round(p.unrealized_pl, 2),
                    "unrealized_pct": round(p.unrealized_pl_pct, 2),
                    "strategy":       p.strategy,
                }
                for p in expiring
            ]
        }

    if name == "get_realized_pl_summary":
        trades = summary.realized_trades
        if not trades:
            return {"message": "No realized trades found."}

        winners = [t for t in trades if t.pl > 0]
        losers  = [t for t in trades if t.pl <= 0]
        best    = max(trades, key=lambda t: t.pl)
        worst   = min(trades, key=lambda t: t.pl)

        return {
            "total_realized_pl": round(summary.total_realized_pl, 2),
            "total_trades":      len(trades),
            "winners":           len(winners),
            "losers":            len(losers),
            "win_rate_pct":      round(summary.win_rate, 1),
            "avg_win":           round(sum(t.pl for t in winners) / len(winners), 2) if winners else 0,
            "avg_loss":          round(sum(t.pl for t in losers)  / len(losers),  2) if losers  else 0,
            "best_trade": {
                "symbol":    best.symbol,
                "pl":        round(best.pl, 2),
                "pl_pct":    round(best.pl_pct, 1),
                "strategy":  best.strategy,
                "close_date": best.close_date,
            },
            "worst_trade": {
                "symbol":    worst.symbol,
                "pl":        round(worst.pl, 2),
                "pl_pct":    round(worst.pl_pct, 1),
                "strategy":  worst.strategy,
                "close_date": worst.close_date,
            },
        }

    if name == "get_risk_flags":
        threshold = inputs.get("drawdown_threshold_pct", 20)
        flags = []

        for p in summary.positions:
            # Large drawdown
            if p.unrealized_pl_pct <= -threshold:
                flags.append({
                    "type":    "large_drawdown",
                    "symbol":  p.display_name,
                    "detail":  f"Down {abs(p.unrealized_pl_pct):.1f}% (${p.unrealized_pl:,.2f})",
                    "strategy": p.strategy,
                })

            # Option expiring soon and underwater
            if p.is_option and p.days_to_expiry is not None:
                if p.days_to_expiry <= 30 and p.unrealized_pl < 0:
                    flags.append({
                        "type":    "expiring_underwater",
                        "symbol":  p.display_name,
                        "detail":  f"Expires in {p.days_to_expiry}d, down ${p.unrealized_pl:,.2f}",
                        "strategy": p.strategy,
                    })
                elif p.days_to_expiry <= 60:
                    flags.append({
                        "type":    "expiry_approaching",
                        "symbol":  p.display_name,
                        "detail":  f"Expires in {p.days_to_expiry}d. Consider rolling or closing.",
                        "strategy": p.strategy,
                    })

        # Concentration: single position > 25% of portfolio
        total = summary.total_market_value or 1
        for p in summary.positions:
            pct = p.market_value / total * 100
            if pct > 25:
                flags.append({
                    "type":    "concentration_risk",
                    "symbol":  p.display_name,
                    "detail":  f"{pct:.1f}% of portfolio — consider trimming",
                    "strategy": p.strategy,
                })

        return {"risk_flags": flags, "flag_count": len(flags)}

    if name == "get_sector_allocation":
        total = sum(summary.sector_breakdown.values()) or 1
        sectors = [
            {
                "sector": sector,
                "value":  round(val, 2),
                "pct":    round(val / total * 100, 1),
            }
            for sector, val in sorted(
                summary.sector_breakdown.items(), key=lambda x: x[1], reverse=True
            )
        ]
        return {"sector_allocation": sectors}

    if name == "get_ticker_news_summary":
        ticker = inputs.get("ticker", "").upper()
        info   = get_ticker_info(ticker)
        price  = get_current_price(ticker)
        return {
            "ticker":     ticker,
            "name":       info.get("name"),
            "sector":     info.get("sector"),
            "industry":   info.get("industry"),
            "market_cap": info.get("market_cap"),
            "current_price": price,
        }

    if name == "get_strategy_pl_breakdown":
        breakdown = {}
        for strategy in ["day_trade", "leap", "long_term"]:
            trades = [t for t in summary.realized_trades if t.strategy == strategy]
            pl     = sum(t.pl for t in trades)
            wins   = [t for t in trades if t.pl > 0]
            breakdown[strategy] = {
                "realized_pl":   round(pl, 2),
                "trade_count":   len(trades),
                "win_rate_pct":  round(len(wins) / len(trades) * 100, 1) if trades else 0,
            }
            # Add unrealized from open positions
            if strategy in summary.strategy_breakdown:
                sb = summary.strategy_breakdown[strategy]
                breakdown[strategy]["unrealized_pl"] = round(sb["unrealized_pl"], 2)
                breakdown[strategy]["market_value"]  = round(sb["market_value"], 2)

        return {"strategy_pl_breakdown": breakdown}

    return {"error": f"Unknown tool: {name}"}


# ── Agent Loop ──────────────────────────────────────────────────────────────────

def run_agent(task: str, summary: PortfolioSummary, verbose: bool = False) -> str:
    """
    Run the AI agent with a given task and portfolio context.
    The agent loops until it has a complete answer (uses tools as needed).
    """
    today = datetime.now().strftime("%B %d, %Y")

    system = f"""You are TradeStack, an expert trading analysis agent. 
Today is {today}.

You have access to tools that query the user's Robinhood portfolio (parsed from their official CSV export).
The portfolio has three strategy buckets:
- day_trade: short-term options (< 1 year to expiry at time of purchase)  
- leap: long-dated options (> 1 year to expiry at time of purchase)
- long_term: stock/ETF positions

Use your tools to gather the data you need, then provide a clear, specific, actionable response.
Always include actual numbers from the data. Be direct and concise — this is for an active trader.
Format monetary values with $ and two decimal places. Format percentages with one decimal place and a % sign.
When flagging risks, be specific about the symbol, the issue, and a suggested action."""

    messages = [{"role": "user", "content": task}]

    max_iterations = 10
    iteration = 0

    while iteration < max_iterations:
        iteration += 1

        response = client.messages.create(
            model      = "claude-sonnet-4-20250514",
            max_tokens = 2048,
            system     = system,
            tools      = TOOLS,
            messages   = messages,
        )

        if verbose:
            log.info(f"Agent iteration {iteration}: stop_reason={response.stop_reason}")

        # Collect tool calls from this response
        tool_calls = [b for b in response.content if b.type == "tool_use"]

        if response.stop_reason == "end_turn" or not tool_calls:
            # Extract final text response
            text_blocks = [b.text for b in response.content if b.type == "text"]
            return "\n".join(text_blocks).strip()

        # Execute all tool calls
        messages.append({"role": "assistant", "content": response.content})

        tool_results = []
        for block in tool_calls:
            if verbose:
                log.info(f"  Tool call: {block.name}({block.input})")

            result = execute_tool(block.name, block.input, summary)

            if verbose:
                log.info(f"  Result: {json.dumps(result)[:200]}…")

            tool_results.append({
                "type":        "tool_result",
                "tool_use_id": block.id,
                "content":     json.dumps(result),
            })

        messages.append({"role": "user", "content": tool_results})

    return "Agent reached max iterations without completing. Try a more specific task."


# ── Pre-built Task Templates ────────────────────────────────────────────────────

def morning_brief(summary: PortfolioSummary) -> str:
    return run_agent(
        "Give me my morning trading brief. Include: "
        "(1) portfolio value and overnight unrealized P&L change, "
        "(2) any risk flags I should know about before market open, "
        "(3) LEAP positions expiring within 90 days and whether I should roll or close them, "
        "(4) my top 3 winners and top 3 losers. "
        "Keep it tight — I want to read this in 60 seconds.",
        summary
    )


def risk_report(summary: PortfolioSummary) -> str:
    return run_agent(
        "Run a full risk analysis on my portfolio. Check for: "
        "large drawdowns (> 15%), options expiring within 60 days, "
        "concentration risk (any position > 20% of portfolio), "
        "and strategy imbalance. For each issue found, give me a specific action to take.",
        summary
    )


def strategy_breakdown_report(summary: PortfolioSummary) -> str:
    return run_agent(
        "Give me a detailed P&L breakdown by strategy (day trading, LEAPs, long-term). "
        "For each strategy: realized P&L, unrealized P&L, win rate, and your assessment "
        "of whether the strategy is working. Also show sector allocation for my stock positions.",
        summary
    )


def leap_monitor(summary: PortfolioSummary) -> str:
    return run_agent(
        "Analyze all my LEAP option positions. For each one tell me: "
        "days to expiry, current P&L, whether it's ITM/OTM based on current underlying price, "
        "and a recommendation to hold, roll, or close. "
        "Flag any LEAPs that are in serious danger of expiring worthless.",
        summary
    )


def custom_query(summary: PortfolioSummary, question: str) -> str:
    return run_agent(question, summary)
