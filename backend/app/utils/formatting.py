"""Small formatting helpers shared by the API and service layers."""
from __future__ import annotations

import math
from datetime import datetime, timezone


def iso_utc(dt: datetime | None = None) -> str:
    """ISO-8601 UTC timestamp ending in "Z". Naive datetimes are treated as UTC.

    `aware.isoformat() + "Z"` yields "...+00:00Z", which JavaScript's Date
    rejects ("Invalid Date"), so always go through this helper.
    """
    dt = dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def parse_utc(value: str) -> datetime:
    """Parse an ISO timestamp into an aware UTC datetime (naive means UTC)."""
    dt = datetime.fromisoformat(value.replace("+00:00Z", "+00:00").replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def round_price(value: float | None) -> float | None:
    """Round a price with enough decimals for its magnitude.

    Two decimals is fine for a $150 stock but wipes out a forex pair:
    1.0843 becomes 1.08 and entry, stop and target all collapse to one number.
    """
    if value is None or not math.isfinite(value):
        return None
    a = abs(value)
    return round(float(value), 2 if a >= 100 else 4 if a >= 1 else 8 if a < 0.01 else 6)
