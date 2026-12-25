"""Order lifecycle.

Status is a pure function of time since placement, so it needs no background worker and survives
restarts. Elapsed minutes are multiplied by the order's sim_speed (1 = real time).

  PLACED            at 0
  ACCEPTED          at +1 min
  PREPARING         at +2 min
  OUT_FOR_DELIVERY  at +2 min + slowest item's prep time
  DELIVERED         at the ETA (and at least 1 minute after pickup)

Cancelling is allowed while the order is PLACED or ACCEPTED.
"""

import math
import secrets
import string
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import as_utc, utcnow
from app.domain.errors import DomainError, NotFound
from app.domain.views import restaurant_brief
from app.live import notify
from app.models import Order, User

STATUSES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = ("PLACED", "ACCEPTED")


def topic(order_id: str) -> str:
    return f"order:{order_id}"


def new_order_id() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "ORD-" + "".join(secrets.choice(alphabet) for _ in range(8))


def stage_offsets(order: Order) -> list[tuple[str, float]]:
    """Minutes (simulated) after placement at which each status starts."""
    out_for_delivery = 2 + order.max_prep_minutes
    delivered = max(float(order.eta_minutes), out_for_delivery + 1)
    return [
        ("PLACED", 0),
        ("ACCEPTED", 1),
        ("PREPARING", 2),
        ("OUT_FOR_DELIVERY", out_for_delivery),
        ("DELIVERED", delivered),
    ]


def compute_status(order: Order, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    placed = as_utc(order.placed_at)
    speed = order.sim_speed or 1.0
    elapsed = max(0.0, (now - placed).total_seconds() / 60 * speed)
    stages = stage_offsets(order)

    def real_time(offset: float) -> datetime:
        return placed + timedelta(minutes=offset / speed)

    if order.cancelled_at is not None:
        cancelled = as_utc(order.cancelled_at)
        timeline = [
            {"status": s, "at": real_time(o).isoformat(), "reached": True}
            for s, o in stages
            if real_time(o) <= cancelled
        ]
        timeline.append({"status": "CANCELLED", "at": cancelled.isoformat(), "reached": True})
        return {"status": "CANCELLED", "timeline": timeline, "eta_remaining_minutes": 0}

    status = "PLACED"
    for s, o in stages:
        if elapsed >= o:
            status = s
    delivered_at = stages[-1][1]
    remaining = max(0, math.ceil((delivered_at - elapsed) / speed))
    timeline = [{"status": s, "at": real_time(o).isoformat(), "reached": elapsed >= o} for s, o in stages]
    return {"status": status, "timeline": timeline, "eta_remaining_minutes": remaining}


def order_view(order: Order, now: datetime | None = None) -> dict[str, Any]:
    st = compute_status(order, now)
    return {
        "order_id": order.id,
        "status": st["status"],
        "restaurant": restaurant_brief(order.restaurant) if order.restaurant else {"id": order.restaurant_id},
        "items": order.items,
        "subtotal": order.subtotal,
        "delivery_fee": order.delivery_fee,
        "total": order.total,
        "delivery_address": order.address,
        "eta_minutes": order.eta_minutes,
        "eta_remaining_minutes": st["eta_remaining_minutes"],
        "placed_at": as_utc(order.placed_at).isoformat(),
        "cancelled_at": as_utc(order.cancelled_at).isoformat() if order.cancelled_at else None,
        "can_cancel": st["status"] in CANCELLABLE,
        "timeline": st["timeline"],
    }


def live_state(order: Order) -> tuple[dict[str, Any], bool, float | None]:
    """For live tracking: the order, whether it is finished, and seconds until its next status."""
    view = order_view(order)
    if view["status"] in ("DELIVERED", "CANCELLED"):
        return view, True, None
    now = utcnow()
    upcoming = [datetime.fromisoformat(t["at"]) for t in view["timeline"] if not t["reached"]]
    seconds = min((t - now).total_seconds() for t in upcoming)
    return view, False, max(0.05, seconds + 0.05)


def _query(user: User):
    return select(Order).where(Order.user_id == user.id).options(selectinload(Order.restaurant))


def get_order(db: Session, user: User, order_id: str | None = None) -> Order:
    if order_id:
        order = db.scalar(_query(user).where(Order.id == order_id.strip().upper()))
        if order is None:  # also for other users' orders: 404, not 403
            raise NotFound("ORDER_NOT_FOUND", f"No order {order_id} for this user.")
        return order
    order = db.scalar(_query(user).order_by(Order.placed_at.desc()).limit(1))
    if order is None:
        raise NotFound("NO_ORDERS", "This user has not placed any orders yet.")
    return order


def list_orders(db: Session, user: User, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.scalars(_query(user).order_by(Order.placed_at.desc()).limit(limit))
    return [order_view(o) for o in rows]


def cancel_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = get_order(db, user, order_id)
    status = compute_status(order)["status"]
    if status == "CANCELLED":
        return order_view(order)  # idempotent
    if status not in CANCELLABLE:
        raise DomainError(
            "CANNOT_CANCEL",
            f"Order {order.id} is {status} and can no longer be cancelled. "
            "Orders can be cancelled only while PLACED or ACCEPTED.",
            details={"status": status},
        )
    order.cancelled_at = utcnow()
    db.commit()
    notify(topic(order.id))
    return order_view(order)
