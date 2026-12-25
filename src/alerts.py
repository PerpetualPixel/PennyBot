"""Alert formatting for the console and an optional Discord-style webhook."""

from __future__ import annotations

import json
import os
import urllib.request

from .diff_engine import (
    PENNY_ESTIMATED,
    PENNY_LIKELY,
    PENNY_VERIFIED,
    STAGE_DROP,
    STAGE_LABELS,
    Alert,
    classify_stage,
)

_TAGS = {
    STAGE_DROP: "STAGE DROP",
    PENNY_LIKELY: "PENNY LIKELY",
    PENNY_ESTIMATED: "PENNY (ESTIMATED)",
    PENNY_VERIFIED: "PENNY (VERIFIED)",
}


def format_cents(price_cents: int) -> str:
    return f"${price_cents // 100}.{price_cents % 100:02d}"


def format_alert(alert: Alert) -> str:
    prev = format_cents(alert.prev_price_cents) if alert.prev_price_cents else "new"
    parts = [
        f"[{_TAGS[alert.alert_type]}]",
        f"SKU {alert.sku} {alert.item_name}".rstrip(),
        f"{prev} -> {format_cents(alert.price_cents)}",
    ]
    if alert.alert_type == STAGE_DROP:
        prev_stage = classify_stage(alert.prev_price_cents) if alert.prev_price_cents else 0
        parts.append(f"stage {STAGE_LABELS[prev_stage]} -> {STAGE_LABELS[alert.stage]}")
    elif alert.alert_type == PENNY_LIKELY:
        parts.append(f"stage {STAGE_LABELS[alert.stage]}")
    parts.append(f"{alert.weeks_on_clearance} wk on clearance")
    parts.append(f"penny likelihood {alert.penny_likelihood}%")
    parts.append(f"store {alert.store_id} ({alert.zip_code})")
    parts.append(alert.status)
    return " | ".join(parts)


def print_alerts(alerts: list[Alert]) -> None:
    for alert in alerts:
        print(format_alert(alert))


def send_webhook(alerts: list[Alert], url: str | None = None, timeout: float = 10) -> bool:
    """POST alerts to a user-configured webhook. No-op unless a URL is set."""
    url = url or os.environ.get("PENNYBOT_WEBHOOK_URL")
    if not url or not alerts:
        return False
    body = json.dumps({"content": "\n".join(format_alert(a) for a in alerts)[:1900]})
    request = urllib.request.Request(
        url, data=body.encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout):
        return True
