"""
parser.py — Robinhood CSV Parser
Handles all three Robinhood export formats:
  - Stocks:  Activity Date, Process Date, Settle Date, Instrument, Description, Trans Code, Quantity, Price, Amount
  - Options: Activity Date, Process Date, Settle Date, Instrument, Description, Trans Code, Quantity, Price, Amount
  - Crypto:  Activity Date, Process Date, Settle Date, Instrument, Description, Trans Code, Quantity, Price, Amount

Robinhood uses the same column structure for all three — the Instrument field
and Description field tell us what type it is.
"""

import csv
import re
import os
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional
import logging

log = logging.getLogger(__name__)


@dataclass
class Transaction:
    activity_date:  str
    process_date:   str
    settle_date:    str
    instrument:     str          # ticker or option symbol
    description:    str
    trans_code:     str          # Buy, Sell, CDIV, OEXP, etc.
    quantity:       float
    price:          float
    amount:         float        # negative = debit (buy), positive = credit (sell)

    # Derived / enriched
    asset_type:     str  = "stock"   # stock | option | crypto
    option_type:    Optional[str] = None   # call | put
    strike:         Optional[float] = None
    expiry:         Optional[str]   = None
    underlying:     Optional[str]   = None
    strategy:       str = "long_term"  # day_trade | leap | long_term
    side:           str = "buy"        # buy | sell | dividend | expiry | other

    def date_obj(self) -> Optional[datetime]:
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m-%d-%Y"):
            try:
                return datetime.strptime(self.activity_date, fmt)
            except ValueError:
                continue
        return None


# ── Option symbol patterns ──────────────────────────────────────────────────────
# Robinhood uses formats like:
#   "AAPL 01/20/2026 Call $150.00"
#   "TSLA 06/16/2023 Put $200"
#   "SPY01/19/24C450" (compact)
_OPTION_LONG_RE = re.compile(
    r"(?P<underlying>[A-Z]{1,5})\s+"
    r"(?P<expiry>\d{1,2}/\d{1,2}/\d{2,4})\s+"
    r"(?P<type>Call|Put)\s+\$?(?P<strike>[\d.]+)",
    re.IGNORECASE
)
_OPTION_SHORT_RE = re.compile(
    r"(?P<underlying>[A-Z]{1,5})"
    r"(?P<expiry>\d{6})"
    r"(?P<type>[CP])"
    r"(?P<strike>\d{8})"
)

# Crypto keywords
_CRYPTO_KEYWORDS = {
    "BTC","ETH","DOGE","SHIB","SOL","ADA","MATIC","LTC","BCH",
    "AVAX","XRP","DOT","LINK","UNI","AAVE","bitcoin","ethereum",
    "dogecoin","solana","crypto","coin"
}


def _detect_asset_type(instrument: str, description: str, trans_code: str = "") -> str:
    """Determine if a row is stock, option, or crypto."""
    instr_up = instrument.upper()
    desc_low  = description.lower()
    code      = trans_code.upper().strip()

    # Transfers, interest, and CUSIP rows are always skippable non-trades
    if code in ("ITRF", "INT"):
        return "skip"

    # CUSIP in description = stock transaction (Buy/Sell of shares)
    if "cusip" in desc_low:
        return "stock"

    # Option: description contains Call/Put + expiry date pattern
    if _OPTION_LONG_RE.search(description) or _OPTION_SHORT_RE.search(instrument):
        return "option"
    if any(k in desc_low for k in ("call", "put", "expir", "option")):
        return "option"

    # Crypto: well-known tickers or description keywords
    if instr_up in _CRYPTO_KEYWORDS or any(k in desc_low for k in _CRYPTO_KEYWORDS):
        return "crypto"

    return "stock"


def _parse_option_fields(instrument: str, description: str):
    """Extract underlying, expiry, type, strike from option description."""
    m = _OPTION_LONG_RE.search(description) or _OPTION_LONG_RE.search(instrument)
    if m:
        underlying = m.group("underlying").upper()
        expiry_raw = m.group("expiry")
        opt_type   = m.group("type").lower()
        strike     = float(m.group("strike"))

        # Normalize expiry to YYYY-MM-DD
        for fmt in ("%m/%d/%Y", "%m/%d/%y"):
            try:
                expiry = datetime.strptime(expiry_raw, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                expiry = expiry_raw

        return underlying, expiry, opt_type, strike

    # Compact OCC-style: AAPL231215C00150000
    m2 = _OPTION_SHORT_RE.search(instrument)
    if m2:
        underlying = m2.group("underlying").upper()
        exp_raw    = m2.group("expiry")  # YYMMDD
        opt_type   = "call" if m2.group("type") == "C" else "put"
        strike     = int(m2.group("strike")) / 1000.0
        try:
            expiry = datetime.strptime(exp_raw, "%y%m%d").strftime("%Y-%m-%d")
        except ValueError:
            expiry = exp_raw
        return underlying, expiry, opt_type, strike

    # Fallback — use instrument as underlying
    return instrument.strip().upper(), None, None, None


def _classify_strategy(trans: Transaction) -> str:
    """
    Classify into day_trade / leap / long_term.
    - Options > 365 days to expiry at time of trade → LEAP
    - Options ≤ 365 days → day_trade
    - Stocks → long_term (you can override per-symbol in config)
    """
    if trans.asset_type == "option" and trans.expiry:
        trade_date = trans.date_obj() or datetime.now()
        try:
            exp_date = datetime.strptime(trans.expiry, "%Y-%m-%d")
            days_to_exp = (exp_date - trade_date).days
            return "leap" if days_to_exp > 365 else "day_trade"
        except ValueError:
            pass
    return "long_term"


def _classify_side(trans_code: str, description: str) -> str:
    code = trans_code.upper().strip()
    desc = description.lower()

    # BTC = Buy to Close (options), not Bitcoin
    if code in ("BUY", "BTO", "BTC") or "buy" in desc:
        return "buy"
    if code in ("SELL", "STO", "STC") or "sell" in desc:
        return "sell"
    if code in ("CDIV", "DIV") or "dividend" in desc:
        return "dividend"
    if code in ("OEXP", "OEXC") or "expir" in desc:
        return "expiry"
    if code in ("GOLD", "ACATS", "JNL", "MISC", "ITRF", "INT"):
        return "other"
    return "other"


def _safe_float(val: str) -> float:
    """Parse numbers that may have $, commas, parentheses (negative)."""
    if not val or str(val).strip() in ("", "--", "N/A"):
        return 0.0
    s = str(val).strip().replace(",", "").replace("$", "").replace(" ", "")
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        result = float(s)
        return -result if negative else result
    except ValueError:
        return 0.0


def parse_robinhood_csv(filepath: str) -> list[Transaction]:
    """
    Parse a Robinhood CSV export file and return a list of Transaction objects.
    Handles stocks, options, and crypto in one pass.
    """
    transactions = []

    with open(filepath, newline="", encoding="utf-8-sig") as f:
        # Sniff the header — Robinhood sometimes has extra blank rows at top
        raw = f.read()

    lines = raw.splitlines()

    # Find the header row
    header_idx = None
    for i, line in enumerate(lines):
        if "Activity Date" in line or "activity date" in line.lower():
            header_idx = i
            break

    if header_idx is None:
        log.warning(f"No header row found in {filepath}. Trying first row.")
        header_idx = 0

    csv_lines = lines[header_idx:]
    reader = csv.DictReader(csv_lines)

    # Normalize header keys (strip whitespace, lowercase for lookup)
    for row in reader:
        # Flexible column name mapping
        def g(keys):
            for k in keys:
                for rk in row.keys():
                    if rk.strip().lower() == k.lower():
                        return row[rk].strip() if row[rk] else ""
            return ""

        activity_date = g(["Activity Date", "activity_date", "date"])
        process_date  = g(["Process Date", "process_date"])
        settle_date   = g(["Settle Date", "settle_date"])
        instrument    = g(["Instrument", "instrument", "symbol", "ticker"])
        description   = g(["Description", "description", "desc"])
        trans_code    = g(["Trans Code", "trans_code", "transaction", "type", "Trans. Code"])
        quantity      = _safe_float(g(["Quantity", "quantity", "qty", "units"]))
        price         = _safe_float(g(["Price", "price", "avg price"]))
        amount        = _safe_float(g(["Amount", "amount", "total"]))

        # Skip blank / summary rows
        if not activity_date and not instrument:
            continue
        if instrument.lower() in ("instrument", ""):
            continue

        asset_type = _detect_asset_type(instrument, description, trans_code)

        # Skip non-trade rows (transfers, interest payments)
        if asset_type == "skip":
            continue

        # Use Amount for cost basis — it's the real dollar value including fees.
        # Price alone is per-share/per-contract and doesn't account for multiplier.
        # Amount is negative for debits (buys) and positive for credits (sells).
        real_cost = abs(amount) if amount != 0 else abs(price * quantity)

        txn = Transaction(
            activity_date=activity_date,
            process_date=process_date,
            settle_date=settle_date,
            instrument=instrument,
            description=description,
            trans_code=trans_code,
            quantity=abs(quantity),
            price=abs(price),
            amount=amount,
            asset_type=asset_type,
        )

        # Store real cost on the transaction for portfolio engine to use
        txn._real_cost = real_cost

        # Enrich options
        if asset_type == "option":
            underlying, expiry, opt_type, strike = _parse_option_fields(instrument, description)
            txn.underlying = underlying
            txn.expiry     = expiry
            txn.option_type = opt_type
            txn.strike     = strike
        else:
            txn.underlying = instrument.upper()

        txn.side     = _classify_side(trans_code, description)
        txn.strategy = _classify_strategy(txn)

        transactions.append(txn)

    log.info(f"Parsed {len(transactions)} transactions from {os.path.basename(filepath)}")
    return transactions


def parse_directory(folder: str) -> list[Transaction]:
    """Parse all CSV files in a folder, deduplicate, sort by date."""
    all_txns = []
    seen = set()

    for fname in sorted(os.listdir(folder)):
        if not fname.lower().endswith(".csv"):
            continue
        fpath = os.path.join(folder, fname)
        try:
            txns = parse_robinhood_csv(fpath)
            for t in txns:
                key = (t.activity_date, t.instrument, t.trans_code, t.quantity, t.amount)
                if key not in seen:
                    seen.add(key)
                    all_txns.append(t)
        except Exception as e:
            log.error(f"Failed to parse {fname}: {e}")

    all_txns.sort(key=lambda t: t.activity_date or "", reverse=True)
    return all_txns