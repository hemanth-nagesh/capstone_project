"""Pure policy-window and eligibility logic.

All return / warranty windows are evaluated relative to the ticket's
``created_at`` reference date. This module intentionally never reads the wall
clock (no ``datetime.now`` / ``utcnow``): the seed data is static and must stay
valid regardless of when the demo or eval suite runs.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Any, Optional


PHYSICAL_RETURN_DAYS = 7
STALE_SHIPPING_BUSINESS_DAYS = 5
WARRANTY_MONTHS_STANDARD = 12
WARRANTY_MONTHS_GOLD_EXTENSION = 6


def parse_dt(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        try:
            return datetime.fromisoformat(text[:10])
        except ValueError:
            return None


def as_date(value: Any) -> Optional[date]:
    dt = parse_dt(value)
    return dt.date() if dt is not None else None


def add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def ticket_reference_date(ticket: dict) -> Optional[date]:
    return as_date(ticket.get("created_at"))


def _order_items(order: Optional[dict]) -> list[dict]:
    if not order:
        return []
    items = order.get("items") or []
    return items if isinstance(items, list) else []


def is_final_sale(order: Optional[dict]) -> bool:
    for item in _order_items(order):
        if item.get("final_sale") is True:
            return True
        if str(item.get("category", "")).lower() == "software":
            return True
    return False


def item_categories(order: Optional[dict]) -> list[str]:
    return [str(it.get("category", "")).lower() for it in _order_items(order)]


def primary_sku(order: Optional[dict]) -> Optional[str]:
    items = _order_items(order)
    if items and isinstance(items[0], dict):
        return items[0].get("sku")
    return None


def evaluate_windows(
    ticket: dict,
    order: Optional[dict],
    customer: Optional[dict] = None,
) -> dict:
    """Compute date-based eligibility facts from ticket + order dates only."""
    ref = ticket_reference_date(ticket)
    delivered = as_date((order or {}).get("delivered_at"))
    eligible_until = as_date((order or {}).get("eligible_return_until"))

    days_since_delivery: Optional[int] = None
    if ref is not None and delivered is not None:
        days_since_delivery = (ref - delivered).days

    within_return: Optional[bool] = None
    if ref is not None:
        if eligible_until is not None:
            within_return = ref <= eligible_until
        elif delivered is not None:
            within_return = days_since_delivery is not None and days_since_delivery <= PHYSICAL_RETURN_DAYS

    warranty_months = WARRANTY_MONTHS_STANDARD
    tier = str((customer or {}).get("tier", "")).lower()
    if tier == "gold":
        warranty_months += WARRANTY_MONTHS_GOLD_EXTENSION

    warranty_end = add_months(delivered, warranty_months) if delivered else None
    within_warranty: Optional[bool] = None
    if ref is not None and warranty_end is not None:
        within_warranty = ref <= warranty_end

    return {
        "reference_date": ref.isoformat() if ref else None,
        "reference_source": "ticket.created_at",
        "delivered_at": delivered.isoformat() if delivered else None,
        "eligible_return_until": eligible_until.isoformat() if eligible_until else None,
        "days_since_delivery": days_since_delivery,
        "physical_return_days": PHYSICAL_RETURN_DAYS,
        "within_return_window": within_return,
        "warranty_months": warranty_months,
        "warranty_end": warranty_end.isoformat() if warranty_end else None,
        "within_warranty": within_warranty,
        "is_final_sale": is_final_sale(order),
        "item_categories": item_categories(order),
        "sku": primary_sku(order),
        "currency": (order or {}).get("currency", "INR"),
        "order_total": (order or {}).get("total"),
    }
