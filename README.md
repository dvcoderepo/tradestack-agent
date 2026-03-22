# TradeStack Agent

A fully local AI agent that analyzes your Robinhood portfolio from official CSV exports.
No unofficial APIs. No ToS violations. Just you, your data, and Claude.

---

## How It Works

```
You export CSV from Robinhood (2 min, weekly)
       ↓
Drop file in ./csvs/ folder
       ↓
Agent auto-detects new file
       ↓
Parses transactions (stocks + options + crypto)
       ↓
Fetches live prices via Yahoo Finance (free)
       ↓
Claude reasons over your portfolio with tools
       ↓
Report → console / email / SMS / Discord
```

---

## Quick Start

### 1. Install dependencies

```bash
cd tradestack-agent
pip install -r requirements.txt
```

### 2. Set your API key

```bash
cp .env.example .env
# Edit .env and add your ANTHROPIC_API_KEY
export $(cat .env | xargs)
```

Get a key at https://console.anthropic.com

### 3. Test with demo data (no CSVs needed)

```bash
python main.py demo
```

This generates synthetic portfolio data, fetches live prices, and runs a full morning brief.

### 4. Use with real data

**Export from Robinhood:**
- App: Menu (☰) → Account → Reports & Statements → Generate Report
- Web: Account → Reports & Statements → Generate Report
- Select account type, date range (up to 1 year), click Generate
- Reports take 2–24 hours. Robinhood emails you when ready.
- Download the CSV and drop it in `./csvs/`

**Run once:**
```bash
python main.py run
```

**Start the watcher (auto-runs when you drop new CSVs):**
```bash
python main.py watch
```

---

## All Commands

| Command | What it does |
|---|---|
| `python main.py demo` | Run with synthetic data — no CSVs needed |
| `python main.py run` | Parse CSVs + full pipeline once |
| `python main.py watch` | File watcher + scheduler (runs forever) |
| `python main.py brief` | Morning brief only |
| `python main.py risk` | Risk report only |
| `python main.py leaps` | LEAP options monitor |
| `python main.py strategy` | P&L breakdown by strategy |
| `python main.py ask "..."` | Custom question to the agent |

### Example custom questions

```bash
python main.py ask "Which of my positions have the highest concentration risk?"
python main.py ask "How are my LEAP calls performing vs my day trades this year?"
python main.py ask "Which positions should I consider tax-loss harvesting before year end?"
python main.py ask "Am I overweight in tech? Show me my sector breakdown."
python main.py ask "Which options are most at risk of expiring worthless?"
```

---

## Scheduled Reports (when running `watch`)

| Schedule | Report |
|---|---|
| Mon–Fri 8:00 AM | Morning brief |
| Mon + Fri 4:30 PM | Risk check |
| Sunday 7:00 PM | LEAP monitor |
| Any time | Drop a CSV → instant analysis |

---

## Notifications

Configure in `.env`:

**Console** (default, no config needed) — prints report to terminal.

**Email via Gmail** — add `NOTIFY_EMAIL_*` vars. Use a Gmail App Password,
not your real password: https://myaccount.google.com/apppasswords

**SMS via Twilio** — add `TWILIO_*` vars. ~$0.0075/message.

**Discord** — add `DISCORD_WEBHOOK_URL`. Free. Create via:
Discord → Server Settings → Integrations → Webhooks → New Webhook.

---

## File Structure

```
tradestack-agent/
├── main.py          # CLI entry point
├── parser.py        # Robinhood CSV parser (stocks, options, crypto)
├── market.py        # Live prices via Yahoo Finance (free)
├── portfolio.py     # FIFO P&L engine, position builder
├── agent.py         # Claude AI agent + tool definitions
├── watcher.py       # File watcher + scheduler
├── notifier.py      # Email / SMS / Discord notifications
├── reporter.py      # Save reports and JSON snapshots
├── requirements.txt
├── .env.example
├── csvs/            # ← drop your Robinhood CSVs here
├── data/            # portfolio snapshot JSON (for dashboard)
├── reports/         # saved text reports
└── logs/            # tradestack.log
```

---

## CSV Format Reference

Robinhood exports use these columns (same structure for stocks, options, crypto):

| Column | Example |
|---|---|
| Activity Date | 01/15/2024 |
| Process Date | 01/16/2024 |
| Settle Date | 01/17/2024 |
| Instrument | AAPL or "AAPL 01/15/2026 Call $200.00" |
| Description | Apple Inc or option description |
| Trans Code | Buy, Sell, CDIV, OEXP, BTO, STC |
| Quantity | 10 |
| Price | 165.00 |
| Amount | -1650.00 (negative = debit) |

---

## Connecting to the Web Dashboard

The agent saves a JSON snapshot to `./data/latest_portfolio.json` after every run.
If you have the TradeStack web dashboard (the Flask app), point it at this file
instead of calling Robinhood live:

In `app.py`, add this route:
```python
@app.route("/api/snapshot")
def snapshot():
    import json
    with open("../tradestack-agent/data/latest_portfolio.json") as f:
        return jsonify(json.load(f))
```

---

## Privacy

- Your Robinhood credentials are never used or stored.
- CSV files stay on your machine.
- Live price data is fetched from Yahoo Finance (no account needed).
- The only external API call is to Anthropic for the AI reasoning.
  Your portfolio data is sent to Anthropic's API as part of the agent's tool results.
  See Anthropic's privacy policy: https://www.anthropic.com/privacy
