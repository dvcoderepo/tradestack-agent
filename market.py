"""
market.py — Live market data via yfinance (Yahoo Finance).
Free, no API key, fully ToS-compliant.
"""

import yfinance as yf
import logging
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Optional

log = logging.getLogger(__name__)


@lru_cache(maxsize=512)
def get_current_price(ticker: str) -> Optional[float]:
    """Fetch latest price for a stock/ETF/crypto ticker."""
    try:
        t = yf.Ticker(ticker)
        info = t.fast_info
        price = getattr(info, "last_price", None) or getattr(info, "regular_market_price", None)
        if price:
            return float(price)
        # Fallback: last close from history
        hist = t.history(period="2d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except Exception as e:
        log.warning(f"Could not fetch price for {ticker}: {e}")
    return None


@lru_cache(maxsize=256)
def get_ticker_info(ticker: str) -> dict:
    """Return sector, industry, company name for a ticker."""
    try:
        t = yf.Ticker(ticker)
        info = t.info
        return {
            "name":     info.get("longName") or info.get("shortName") or ticker,
            "sector":   info.get("sector", "Unknown"),
            "industry": info.get("industry", "Unknown"),
            "market_cap": info.get("marketCap"),
        }
    except Exception:
        return {"name": ticker, "sector": "Unknown", "industry": "Unknown", "market_cap": None}


def get_bulk_prices(tickers: list[str]) -> dict[str, Optional[float]]:
    """
    Fetch prices for multiple tickers in one batch call.
    Much faster than calling get_current_price() in a loop.
    """
    if not tickers:
        return {}

    unique = list(set(tickers))
    prices = {}

    try:
        data = yf.download(
            unique,
            period="2d",
            interval="1d",
            progress=False,
            auto_adjust=True,
            threads=True,
        )
        close = data.get("Close", data) if isinstance(data.columns, object) else data

        if hasattr(close, "columns"):
            for ticker in unique:
                try:
                    col = ticker if ticker in close.columns else None
                    if col and not close[col].dropna().empty:
                        prices[ticker] = float(close[col].dropna().iloc[-1])
                    else:
                        prices[ticker] = None
                except Exception:
                    prices[ticker] = None
        else:
            # Single ticker returns a Series
            val = close.dropna()
            prices[unique[0]] = float(val.iloc[-1]) if not val.empty else None

    except Exception as e:
        log.warning(f"Bulk price fetch failed, falling back to individual: {e}")
        for ticker in unique:
            prices[ticker] = get_current_price(ticker)

    # Fill any missing with individual fetch
    for ticker in unique:
        if prices.get(ticker) is None:
            prices[ticker] = get_current_price(ticker)

    return prices


def get_price_history(ticker: str, period: str = "1y") -> list[dict]:
    """Return daily OHLCV history for charting."""
    try:
        hist = yf.Ticker(ticker).history(period=period)
        return [
            {
                "date":   str(idx.date()),
                "open":   round(float(row["Open"]), 4),
                "high":   round(float(row["High"]), 4),
                "low":    round(float(row["Low"]), 4),
                "close":  round(float(row["Close"]), 4),
                "volume": int(row["Volume"]),
            }
            for idx, row in hist.iterrows()
        ]
    except Exception as e:
        log.warning(f"Could not fetch history for {ticker}: {e}")
        return []


def get_option_price(ticker: str, expiry: str, strike: float,
                     option_type: str) -> Optional[float]:
    """
    Fetch the live last price for a specific option contract from Yahoo Finance.
    Returns the per-share premium (e.g. $17.70), NOT multiplied by 100.
    Returns None if the contract cannot be found or has expired.
    """
    try:
        from datetime import datetime
        # Skip expired options
        exp_dt = datetime.strptime(expiry, "%Y-%m-%d")
        if (exp_dt - datetime.now()).days < 0:
            return None

        t = yf.Ticker(ticker)

        # Find the closest available expiry date
        available = t.options
        if not available:
            return None

        # Match to the nearest expiry string yfinance knows about
        target = None
        for av in available:
            try:
                av_dt = datetime.strptime(av, "%Y-%m-%d")
                if abs((av_dt - exp_dt).days) <= 7:
                    target = av
                    break
            except ValueError:
                continue

        if not target:
            # Try exact match as fallback
            target = expiry if expiry in available else available[0]

        chain = t.option_chain(target)
        df = chain.calls if option_type == "call" else chain.puts

        if df is None or df.empty:
            return None

        # Find the row with the closest strike
        df = df.copy()
        df["strike_diff"] = abs(df["strike"] - strike)
        row = df.sort_values("strike_diff").iloc[0]

        # Use lastPrice, fall back to mid of bid/ask
        last = float(row.get("lastPrice", 0))
        bid  = float(row.get("bid", 0))
        ask  = float(row.get("ask", 0))

        if last > 0:
            return last
        if bid > 0 and ask > 0:
            return (bid + ask) / 2
        return None

    except Exception as e:
        log.warning(f"Could not fetch option price {ticker} {expiry} {strike} {option_type}: {e}")
        return None


def get_option_iv(ticker: str, expiry: Optional[str] = None) -> Optional[float]:
    """
    Attempt to get implied volatility for an underlying.
    Returns a rough IV estimate from the options chain.
    """
    try:
        t = yf.Ticker(ticker)
        expirations = t.options
        if not expirations:
            return None

        target = expiry or expirations[0]
        chain  = t.option_chain(target)

        # Use ATM call IV as proxy
        spot = get_current_price(ticker)
        if spot and not chain.calls.empty:
            calls = chain.calls
            atm   = calls.iloc[(calls["strike"] - spot).abs().argsort()[:1]]
            iv    = atm["impliedVolatility"].values[0]
            return round(float(iv), 4)
    except Exception:
        pass
    return None