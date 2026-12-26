"""NDR ingest.

FR-2.7 polling is the source of truth - the webhook drops events, so we
       poll and dedupe on the way in
FR-4.3 every ingested NDR opens a timeline
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .store import Store
from .tms import TmsClient

log = logging.getLogger(__name__)


def to_row(event: dict[str, Any]) -> dict[str, Any]:
    """Map a TMS NDR event onto the columns the store keeps.

    Customer name, phone number and street address are deliberately dropped:
    no part of the conversation needs them, and a log table is the last
    place they should sit.
    """
    return {
        "awb": event["awb"],
        "ndr_id": event.get("ndr_id", ""),
        "brand": event.get("brand"),
        "reason_code": event.get("reason_code", ""),
        "courier_remark": event.get("courier_remark"),
        "attempt_no": event.get("attempt_no"),
        "attempted_at": event.get("attempted_at"),
        "payment_mode": event.get("payment_mode"),
        "cod_amount": event.get("cod_amount"),
        "city": (event.get("address") or {}).get("city"),
        "language_hint": (event.get("customer") or {}).get("preferred_language"),
    }


async def poll_once(
    client: TmsClient,
    store: Store,
    *,
    status: str = "open",
    per_page: int = 50,
) -> int:
    """One pass over the feed. Returns how many NDRs were new."""
    new = 0
    async for event in client.list_ndr(status=status, per_page=per_page):
        row = to_row(event)
        if store.record_ndr(row):
            store.add_timeline(row["awb"], "NDR_INGESTED", row["reason_code"])
            new += 1
    return new


async def poll_forever(
    client: TmsClient,
    store: Store,
    *,
    interval: float = 60.0,
    status: str = "open",
    per_page: int = 50,
) -> None:
    """Poll until cancelled. A failed pass is logged, not fatal."""
    while True:
        try:
            await poll_once(client, store, status=status, per_page=per_page)
        except Exception:
            log.exception("ndr poll failed")
        await asyncio.sleep(interval)
