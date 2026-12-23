from __future__ import annotations

import re
from typing import Optional

from .models import ParkingIntent, ParkingOperation, ParkOutDirection


_DIRECT_PARK_OUT_COMMANDS = {
    "向左泊出": ParkOutDirection.LEFT,
    "向左自动泊出": ParkOutDirection.LEFT,
    "向前泊出": ParkOutDirection.FORWARD,
    "向前自动泊出": ParkOutDirection.FORWARD,
    "向右泊出": ParkOutDirection.RIGHT,
    "向右自动泊出": ParkOutDirection.RIGHT,
}


def infer_direct_parking_intent(text: str) -> Optional[ParkingIntent]:
    """Recognize only explicit, unambiguous full-parking commands.

    In particular, ``点击泊出`` is deliberately not recognized: it remains a
    normal single-tab click task handled by the existing pipeline.
    """
    normalized = re.sub(r"\s+", "", str(text or "")).strip("。！!？?")
    if normalized in {"泊入", "自动泊入"}:
        return ParkingIntent(operation=ParkingOperation.PARK_IN)
    direction = _DIRECT_PARK_OUT_COMMANDS.get(normalized)
    if direction is None:
        return None
    return ParkingIntent(
        operation=ParkingOperation.PARK_OUT,
        direction=direction,
    )
