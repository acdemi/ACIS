"""Reproducible wall clock for evaluation runs.

Set ``ACIS_FIXED_NOW`` to an ISO-8601 timestamp to pin the clock used by
simulated sensors and weather.  Unset (or invalid) keeps the original
``datetime.now()`` behaviour, so interactive use is unchanged.
"""

from __future__ import annotations

import os
from datetime import datetime

FIXED_NOW_ENV = "ACIS_FIXED_NOW"


def parse_fixed_now(raw: str | None) -> datetime | None:
    """Return the pinned timestamp, or ``None`` when unset/invalid."""
    if not raw or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.strip())
    except ValueError:
        return None


def now() -> datetime:
    """Current time, pinned by ``ACIS_FIXED_NOW`` when configured."""
    pinned = parse_fixed_now(os.environ.get(FIXED_NOW_ENV))
    return pinned if pinned is not None else datetime.now()
