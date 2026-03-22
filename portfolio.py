"""
portfolio.py — Portfolio computation engine.

Takes parsed transactions, computes:
- Open positions with cost basis (FIFO)
- Realized P&L per trade
- Unrealized P&L (requires live prices)
- Strategy breakdown (day_trade / leap / long_term)
- Win/loss ratio
- Sector allocation
"""

from dataclasses import dataclass, field
from typing import Optional
from collections import defaultdict
from datetime import datetime
import logging

from parser import Transaction
from market import get_bulk_prices, get_ticker_info, get_option_price

log = logging.getLogger(__name__)


# ── Data Classes ────────────────────────────────────────────────────────────────

@dataclass
class Position:
    symbol:       str
    underlying:   str
    asset_type:   str          # stock | option | crypto
    strategy:     str          # day_trade | leap | long_term
    option_type:  Optional[str] = None
    strike:       Optional[float] = None
    expiry:       Optional[str]   = None

    quantity:         float = 0.0
    avg_cost:         float = 0.0
    total_cost_basis: float = 0.0

    current_price:    Optional[float] = None
    market_value:     float = 0.0
    unrealized_pl:    float = 0.0
    unrealized_pl_pct: float = 0.0

    days_to_expiry:   Optional[int] = None
    sector:           str = "Unknown"

    @property
    def is_option(self): return self.asset_type == "option"

    @property
    def display_name(self):
        if self.is_option and self.expiry and self.strike and self.option_type:
            return f"{self.underlying} {self.strike}{self.option_type[0].upper()} {self.expiry}"
        return self.symbol


@dataclass
class RealizedTrade:
    symbol:      str
    strategy:    str
    asset_type:  str
    open_date:   str
    close_date:  str
    quantity:    float
    cost_basis:  float
    proceeds:    float
    pl:          float
    pl_pct:      float

    @property
    def is_winner(self): return self.pl > 0


@dataclass
class PortfolioSummary:
    positions:          list[Position]
    realized_trades:    list[RealizedTrade]

    total_market_value: float = 0.0
    total_cost_basis:   float = 0.0
    total_unrealized_pl: float = 0.0
    total_unrealized_pct: float = 0.0

    total_realized_pl:  float = 0.0
    win_count:          int   = 0
    loss_count:         int   = 0
    win_rate:           float = 0.0

    strategy_breakdown: dict = field(default_factory=dict)
    sector_breakdown:   dict = field(default_factory=dict)
    dividends_total:    float = 0.0


# ── FIFO Lot Tracker ────────────────────────────────────────────────────────────

class FIFOLot:
    """
    Tracks open lots using FIFO matching.
    Separates per-share display price from actual dollars paid (real_cost).
    """

    def __init__(self):
        self.lots: list[dict] = []

    def buy(self, qty: float, price: float, date: str, strategy: str,
            real_cost: float = None):
        # price     = per-share/per-contract price (e.g. $17.70) — display value
        # real_cost = actual dollars paid incl. fees (e.g. $1,770.04) — cost basis
        actual_cost = real_cost if real_cost is not None else (qty * price)
        self.lots.append({
            "qty":       qty,
            "price":     price,
            "real_cost": actual_cost,
            "date":      date,
            "strategy":  strategy,
        })

    def sell(self, qty: float, price: float, date: str,
             real_proceeds: float = None) -> list[dict]:
        """FIFO match sell against open lots. Returns realized trade dicts."""
        realized = []
        remaining_sell  = qty
        total_proceeds  = real_proceeds if real_proceeds is not None else (qty * price)

        while remaining_sell > 0 and self.lots:
            lot       = self.lots[0]
            matched   = min(remaining_sell, lot["qty"])
            lot_ratio  = matched / lot["qty"]
            sell_ratio = matched / qty if qty else 1.0

            cost     = lot["real_cost"] * lot_ratio
            proceeds = total_proceeds * sell_ratio
            pl       = proceeds - cost
            pl_pct   = (pl / cost * 100) if cost else 0.0

            realized.append({
                "open_date":  lot["date"],
                "close_date": date,
                "qty":        matched,
                "cost":       cost,
                "proceeds":   proceeds,
                "pl":         pl,
                "pl_pct":     pl_pct,
                "strategy":   lot["strategy"],
            })

            lot["qty"]       -= matched
            lot["real_cost"] -= cost
            remaining_sell   -= matched
            if lot["qty"] <= 1e-8:
                self.lots.pop(0)

        return realized

    @property
    def open_qty(self) -> float:
        return sum(l["qty"] for l in self.lots)

    @property
    def avg_cost(self) -> float:
        """Per-share price — matches what Robinhood shows as avg cost."""
        total_qty = sum(l["qty"] for l in self.lots)
        total     = sum(l["qty"] * l["price"] for l in self.lots)
        return (total / total_qty) if total_qty > 1e-8 else 0.0

    @property
    def total_real_cost(self) -> float:
        """Actual dollars invested including all fees."""
        return sum(l["real_cost"] for l in self.lots)


# ── Main Engine ─────────────────────────────────────────────────────────────────

def build_portfolio(transactions: list[Transaction]) -> PortfolioSummary:
    """
    Process all transactions chronologically, build open positions
    and realized P&L using FIFO lot matching.
    """
    # Sort oldest-first for correct FIFO
    txns_sorted = sorted(
        transactions,
        key=lambda t: t.activity_date or ""
    )

    lots:       dict[str, FIFOLot] = defaultdict(FIFOLot)
    meta:       dict[str, dict]    = {}   # symbol → {asset_type, strategy, option fields...}
    realized:   list[RealizedTrade]= []
    dividends   = 0.0

    for t in txns_sorted:
        sym = t.instrument.strip()
        if not sym:
            continue

        # Store metadata for later enrichment
        if sym not in meta:
            meta[sym] = {
                "asset_type":  t.asset_type,
                "strategy":    t.strategy,
                "underlying":  t.underlying or sym,
                "option_type": t.option_type,
                "strike":      t.strike,
                "expiry":      t.expiry,
            }

        if t.side == "buy":
            # avg_cost stored as per-share price (what you see on Robinhood)
            # real_cost stored separately for accurate cost basis in dollars
            lots[sym].buy(t.quantity, t.price, t.activity_date, t.strategy,
                          real_cost=getattr(t, '_real_cost', None))

        elif t.side == "sell":
            real_proceeds = getattr(t, '_real_cost', None)
            trades = lots[sym].sell(t.quantity, t.price, t.activity_date,
                                    real_proceeds=real_proceeds)
            for tr in trades:
                realized.append(RealizedTrade(
                    symbol     = sym,
                    strategy   = tr["strategy"],
                    asset_type = meta[sym]["asset_type"],
                    open_date  = tr["open_date"],
                    close_date = tr["close_date"],
                    quantity   = tr["qty"],
                    cost_basis = tr["cost"],
                    proceeds   = tr["proceeds"],
                    pl         = tr["pl"],
                    pl_pct     = tr["pl_pct"],
                ))

        elif t.side == "dividend":
            dividends += abs(t.amount)

        elif t.side == "expiry":
            # Options that expired worthless — close all lots at $0
            trades = lots[sym].sell(lots[sym].open_qty, 0.0, t.activity_date)
            for tr in trades:
                realized.append(RealizedTrade(
                    symbol     = sym,
                    strategy   = tr["strategy"],
                    asset_type = meta[sym]["asset_type"],
                    open_date  = tr["open_date"],
                    close_date = tr["close_date"],
                    quantity   = tr["qty"],
                    cost_basis = tr["cost"],
                    proceeds   = 0.0,
                    pl         = -tr["cost"],
                    pl_pct     = -100.0,
                ))

    # ── Build open positions ────────────────────────────────────────────────────
    open_positions: list[Position] = []
    tickers_to_fetch = []

    for sym, lot in lots.items():
        if lot.open_qty < 1e-8:
            continue
        m   = meta.get(sym, {})
        und = m.get("underlying", sym)
        tickers_to_fetch.append(und)

        pos = Position(
            symbol       = sym,
            underlying   = und,
            asset_type   = m.get("asset_type", "stock"),
            strategy     = m.get("strategy", "long_term"),
            option_type  = m.get("option_type"),
            strike       = m.get("strike"),
            expiry       = m.get("expiry"),
            quantity     = lot.open_qty,
            avg_cost     = lot.avg_cost,
            total_cost_basis = lot.total_real_cost,
        )

        # Days to expiry for options
        if pos.expiry:
            try:
                exp_dt = datetime.strptime(pos.expiry, "%Y-%m-%d")
                pos.days_to_expiry = (exp_dt - datetime.now()).days
            except ValueError:
                pass

        open_positions.append(pos)

    # ── Fetch live prices ───────────────────────────────────────────────────────
    stock_positions  = [p for p in open_positions if not p.is_option]
    option_positions = [p for p in open_positions if p.is_option]

    # Stocks: bulk fetch underlying price
    stock_tickers = list({p.underlying for p in stock_positions})
    log.info(f"Fetching prices for {len(stock_tickers)} stock tickers…")
    stock_prices = get_bulk_prices(stock_tickers) if stock_tickers else {}

    for pos in stock_positions:
        price = stock_prices.get(pos.underlying)
        if price is None:
            continue
        pos.current_price    = price
        pos.market_value     = pos.quantity * price
        pos.unrealized_pl    = pos.market_value - pos.total_cost_basis
        pos.unrealized_pl_pct = (
            (pos.unrealized_pl / pos.total_cost_basis * 100)
            if pos.total_cost_basis else 0.0
        )

    # Options: fetch the actual option contract price from the options chain
    log.info(f"Fetching live option prices for {len(option_positions)} contracts…")
    for pos in option_positions:
        if not pos.expiry or not pos.strike or not pos.option_type:
            continue

        # Skip expired contracts — can't get live price
        if pos.days_to_expiry is not None and pos.days_to_expiry < 0:
            log.warning(f"Skipping expired option: {pos.display_name}")
            continue

        option_price = get_option_price(
            pos.underlying, pos.expiry, pos.strike, pos.option_type
        )

        if option_price is None:
            log.warning(f"Could not fetch option price for {pos.display_name}")
            continue

        # option_price is per-share premium; each contract = 100 shares
        pos.current_price    = option_price
        pos.market_value     = pos.quantity * option_price * 100
        pos.unrealized_pl    = pos.market_value - pos.total_cost_basis
        pos.unrealized_pl_pct = (
            (pos.unrealized_pl / pos.total_cost_basis * 100)
            if pos.total_cost_basis else 0.0
        )

    # ── Fetch sector info ───────────────────────────────────────────────────────
    for ticker in list({p.underlying for p in stock_positions})[:20]:
        info = get_ticker_info(ticker)
        for pos in stock_positions:
            if pos.underlying == ticker:
                pos.sector = info.get("sector", "Unknown")

    # ── Aggregate stats ─────────────────────────────────────────────────────────
    total_market  = sum(p.market_value for p in open_positions)
    total_cost    = sum(p.total_cost_basis for p in open_positions)
    total_unreal  = sum(p.unrealized_pl for p in open_positions)
    total_real    = sum(r.pl for r in realized)
    winners       = [r for r in realized if r.pl > 0]
    losers        = [r for r in realized if r.pl <= 0]
    win_rate      = (len(winners) / len(realized) * 100) if realized else 0.0

    # Strategy breakdown
    strategy_data: dict[str, dict] = defaultdict(lambda: {
        "market_value": 0, "cost_basis": 0, "unrealized_pl": 0, "count": 0
    })
    for p in open_positions:
        d = strategy_data[p.strategy]
        d["market_value"]  += p.market_value
        d["cost_basis"]    += p.total_cost_basis
        d["unrealized_pl"] += p.unrealized_pl
        d["count"]         += 1

    # Sector breakdown
    sector_data: dict[str, float] = defaultdict(float)
    for p in open_positions:
        if p.asset_type == "stock":
            sector_data[p.sector] += p.market_value

    summary = PortfolioSummary(
        positions            = sorted(open_positions, key=lambda p: p.market_value, reverse=True),
        realized_trades      = sorted(realized, key=lambda r: r.close_date or "", reverse=True),
        total_market_value   = total_market,
        total_cost_basis     = total_cost,
        total_unrealized_pl  = total_unreal,
        total_unrealized_pct = (total_unreal / total_cost * 100) if total_cost else 0.0,
        total_realized_pl    = total_real,
        win_count            = len(winners),
        loss_count           = len(losers),
        win_rate             = win_rate,
        strategy_breakdown   = dict(strategy_data),
        sector_breakdown     = dict(sector_data),
        dividends_total      = dividends,
    )

    return summary