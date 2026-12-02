"""Operator alerts: Telegram and/or a generic webhook (Slack/Discord/etc.).

Configure with environment variables:
  TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID   message a Telegram chat
  ALERT_WEBHOOK_URL                       POST {"text": ...} as JSON
Alerts are always logged. The same alert key is sent at most once per cooldown.
"""
from __future__ import annotations

import os

import requests

from stockai import logs, store

log = logs.get(__name__)


def send(key: str, message: str, level: str = "warning", cooldown: float = 3600) -> bool:
    """Send an alert unless the same `key` was sent within `cooldown` seconds."""
    getattr(log, "error" if level == "error" else "warning")("ALERT %s: %s", key, message)
    if not store.alert_due(key, cooldown):
        return False
    text = f"[StockSense {level.upper()}] {message}"
    sent = False
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text}, timeout=10).raise_for_status()
            sent = True
        except Exception as exc:
            log.warning("Telegram alert failed: %s", exc)
    hook = os.getenv("ALERT_WEBHOOK_URL")
    if hook:
        try:
            requests.post(hook, json={"text": text, "content": text}, timeout=10).raise_for_status()
            sent = True
        except Exception as exc:
            log.warning("Webhook alert failed: %s", exc)
    return sent
