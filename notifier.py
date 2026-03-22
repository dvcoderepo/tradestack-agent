"""
notifier.py — Notification system.

Supports:
  - Email via Gmail SMTP (free — just needs an App Password)
  - SMS via Twilio (paid, ~$0.0075/message) 
  - Discord webhook (free)
  - Console-only (default — no config needed)

Configure via environment variables (see .env.example).
"""

import os
import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional

log = logging.getLogger(__name__)

# ── Config from environment ─────────────────────────────────────────────────────

EMAIL_FROM     = os.getenv("NOTIFY_EMAIL_FROM", "")
EMAIL_TO       = os.getenv("NOTIFY_EMAIL_TO", "")
EMAIL_PASSWORD = os.getenv("NOTIFY_EMAIL_PASSWORD", "")   # Gmail App Password

TWILIO_SID     = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_TOKEN   = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM    = os.getenv("TWILIO_FROM_NUMBER", "")
TWILIO_TO      = os.getenv("NOTIFY_PHONE_NUMBER", "")

DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL", "")


# ── Email ────────────────────────────────────────────────────────────────────────

def send_email(subject: str, body: str) -> bool:
    """
    Send email via Gmail SMTP.
    Requires a Gmail App Password (not your regular password).
    Enable at: https://myaccount.google.com/apppasswords
    """
    if not all([EMAIL_FROM, EMAIL_TO, EMAIL_PASSWORD]):
        return False

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = EMAIL_FROM
        msg["To"]      = EMAIL_TO

        # Plain text version
        msg.attach(MIMEText(body, "plain"))

        # Simple HTML version
        html_body = "<br>".join(
            f"<b>{line}</b>" if line.startswith("##") else
            f"<h3>{line[2:].strip()}</h3>" if line.startswith("# ") else
            line
            for line in body.split("\n")
        )
        msg.attach(MIMEText(f"<html><body style='font-family:monospace;'>{html_body}</body></html>", "html"))

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(EMAIL_FROM, EMAIL_PASSWORD)
            server.sendmail(EMAIL_FROM, EMAIL_TO, msg.as_string())

        log.info(f"Email sent to {EMAIL_TO}")
        return True

    except Exception as e:
        log.error(f"Email failed: {e}")
        return False


# ── SMS ──────────────────────────────────────────────────────────────────────────

def send_sms(body: str) -> bool:
    """Send SMS via Twilio. Truncates to 1600 chars for long reports."""
    if not all([TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM, TWILIO_TO]):
        return False

    try:
        from twilio.rest import Client
        client = Client(TWILIO_SID, TWILIO_TOKEN)

        # Truncate if needed — SMS limit
        msg_body = body[:1597] + "…" if len(body) > 1600 else body

        message = client.messages.create(
            body=msg_body,
            from_=TWILIO_FROM,
            to=TWILIO_TO
        )
        log.info(f"SMS sent: {message.sid}")
        return True

    except ImportError:
        log.warning("Twilio not installed. Run: pip install twilio")
        return False
    except Exception as e:
        log.error(f"SMS failed: {e}")
        return False


# ── Discord ──────────────────────────────────────────────────────────────────────

def send_discord(subject: str, body: str) -> bool:
    """Send to a Discord channel via webhook (free)."""
    if not DISCORD_WEBHOOK:
        return False

    try:
        import urllib.request
        import json

        # Discord has a 2000 char limit per message
        content = f"**{subject}**\n```\n{body[:1800]}\n```"
        payload = json.dumps({"content": content}).encode("utf-8")

        req = urllib.request.Request(
            DISCORD_WEBHOOK,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        urllib.request.urlopen(req)
        log.info("Discord notification sent.")
        return True

    except Exception as e:
        log.error(f"Discord notification failed: {e}")
        return False


# ── Main dispatcher ───────────────────────────────────────────────────────────────

def send_notification(subject: str, body: str):
    """
    Try all configured notification channels.
    Falls back to console if none are configured.
    """
    sent = False

    if EMAIL_FROM and EMAIL_TO:
        sent = send_email(subject, body) or sent

    if TWILIO_SID and TWILIO_TO:
        sent = send_sms(body) or sent

    if DISCORD_WEBHOOK:
        sent = send_discord(subject, body) or sent

    if not sent:
        # Always print to console as fallback
        print("\n" + "="*60)
        print(f"  {subject}")
        print("="*60)
        print(body)
        print("="*60 + "\n")
