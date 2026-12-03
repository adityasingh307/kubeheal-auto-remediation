import logging
import os

import requests

logger = logging.getLogger("kubeheal.notifier")


def send_notification(title: str, details: str, logs: str = "") -> None:
    """Log the incident summary and optionally post it to Discord/Slack."""
    message = f"**{title}**\n{details}"
    if logs:
        # Keep snippet compact for webhook limits
        trimmed = logs[-1200:]
        message += f"\n```\n{trimmed}\n```"

    logger.info(f"\n{'='*60}\n{message}\n{'='*60}")

    webhook_url = os.getenv("NOTIFICATION_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return

    try:
        # Discord expects {"content": ...}; Slack expects {"text": ...}
        payload = (
            {"content": message}
            if "discord" in webhook_url.lower()
            else {"text": message}
        )
        resp = requests.post(webhook_url, json=payload, timeout=5)
        resp.raise_for_status()
        logger.info("Notification posted to external webhook")
    except requests.RequestException as exc:
        logger.error(f"Failed to send external notification: {exc}")
