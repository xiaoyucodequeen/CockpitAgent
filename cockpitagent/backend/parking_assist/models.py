from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class ParkingOperation(str, Enum):
    PARK_IN = "park_in"
    PARK_OUT = "park_out"


class ParkOutDirection(str, Enum):
    LEFT = "left"
    FORWARD = "forward"
    RIGHT = "right"


@dataclass(frozen=True)
class ParkingIntent:
    operation: ParkingOperation
    direction: Optional[ParkOutDirection] = None

    def __post_init__(self) -> None:
        if self.operation == ParkingOperation.PARK_IN and self.direction is not None:
            raise ValueError("泊入任务不能携带泊出方向")


@dataclass(frozen=True)
class ParkingSpace:
    number: int
    bbox: tuple[int, int, int, int]
    center: tuple[int, int]
    confidence: str = "medium"


@dataclass
class ParkingResult:
    success: bool
    reason: str
    operation: ParkingOperation
    selected_space: Optional[int] = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
