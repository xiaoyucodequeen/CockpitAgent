"""RoboTest PoP-Center exploration planner.

Reproduces Section 3.4 of "Practical Non-Intrusive GUI Exploration Testing with
Visual-based Robotic Arms" (Yu et al., ICSE 2024).

PoP = Principle of Proximity. The planner picks the next click target as the
closest unvisited widget to the midpoint of the last 2 operations. When the
reference point is in the outer rim of the screen or no candidates remain,
it falls back to a random-direction swipe. A 3-step same-center loop guard
also triggers a swipe escape.

The planner intentionally does **not** consume any natural-language prompt.
RoboTest is an exploration tool, not a task agent (per 讨论总结.md, 2025-05-15).

Returned action dicts are compatible with the project's standard schema
(see backend/agents/uitars_action_parser.py):
    {
        "action_type": "click" | "swipe",
        "args": {"coordinate": [x, y], "component"?: str, "direction"?: str},
        "thought": str,
        "action_desc": str,
    }
Coordinates are scaled to the 0-1000 system that ExecutionBackend expects.
"""

from __future__ import annotations

import logging
import math
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    from .robotest_widget_detector import Widget
except ImportError:  # tests load the module by file path; package context is absent
    from robotest_widget_detector import Widget  # type: ignore[no-redef]

logger = logging.getLogger(__name__)


@dataclass
class PoPPlannerConfig:
    history_size: int = 2
    recent_actions_size: int = 5
    loop_guard_threshold: int = 3
    edge_margin_ratio: float = 0.10
    visited_quant_px: int = 40
    random_seed: Optional[int] = None


@dataclass
class _PlannerState:
    history: deque = field(default_factory=lambda: deque(maxlen=2))
    visited_centers: set = field(default_factory=set)
    recent_action_keys: deque = field(default_factory=lambda: deque(maxlen=5))
    step_count: int = 0


def _euclid(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _midpoint(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)


def _quantize(c: tuple[float, float], q: int) -> tuple[int, int]:
    return (int(c[0] // q), int(c[1] // q))


def _at_edge(p: tuple[float, float], w: int, h: int, margin: float) -> bool:
    mx, my = margin * w, margin * h
    return p[0] < mx or p[0] > w - mx or p[1] < my or p[1] > h - my


def _scale_to_1000(p: tuple[float, float], w: int, h: int) -> list[int]:
    """ROI pixel coords -> project-standard 1000x1000 schema."""
    x = max(0, min(1000, int(round(p[0] * 1000.0 / max(1, w)))))
    y = max(0, min(1000, int(round(p[1] * 1000.0 / max(1, h)))))
    return [x, y]


class RoboTestPoPPlanner:
    """Stateful PoP-Center planner.

    Construct one per exploration session. Call ``plan(widgets, screen_size)``
    each step and feed the returned action through ExecutionBackend. Call
    ``reset()`` between sessions or pass a fresh instance.
    """

    def __init__(self, config: Optional[PoPPlannerConfig] = None):
        self.config = config or PoPPlannerConfig()
        self._state = _PlannerState(
            history=deque(maxlen=self.config.history_size),
            recent_action_keys=deque(maxlen=self.config.recent_actions_size),
        )
        self._rng = random.Random(self.config.random_seed)

    def reset(self) -> None:
        self._state = _PlannerState(
            history=deque(maxlen=self.config.history_size),
            recent_action_keys=deque(maxlen=self.config.recent_actions_size),
        )

    @property
    def step_count(self) -> int:
        return self._state.step_count

    def plan(self, widgets: list[Widget], screen_size: tuple[int, int]) -> dict[str, Any]:
        W, H = screen_size
        if W <= 0 or H <= 0:
            raise ValueError(f"invalid screen size: {screen_size}")

        ref = self._reference_point(W, H)
        candidates = self._unvisited(widgets)
        loop_tripped = self._is_loop()

        if loop_tripped:
            logger.info("Loop guard tripped at step %d; emitting edge-escape swipe",
                        self._state.step_count + 1)
            return self._commit(self._random_swipe(W, H, reason="loop_guard"), W, H)

        if _at_edge(ref, W, H, self.config.edge_margin_ratio) or not candidates:
            reason = "edge_escape" if not candidates else "at_edge"
            return self._commit(self._random_swipe(W, H, reason=reason), W, H)

        target = self._pick_target(candidates, ref)
        action = {
            "action_type": "click",
            "args": {
                "coordinate": _scale_to_1000(target.center, W, H),
                "component": (target.text[:30] if target.text else "non_text_widget"),
            },
            "thought": (
                f"PoP-Center: ref={ref[0]:.0f},{ref[1]:.0f}; "
                f"dist={_euclid(target.center, ref):.1f}px; "
                f"target_type={target.type}; bbox={target.bbox}"
            ),
            "action_desc": (
                f"click({target.text or 'non_text_widget'}@"
                f"{int(target.center[0])},{int(target.center[1])})"
            ),
            "_robotest": {
                "pixel_center": [target.center[0], target.center[1]],
                "screen_size": [W, H],
                "reference_point": [ref[0], ref[1]],
                "candidate_count": len(candidates),
            },
        }
        return self._commit(action, W, H)

    def _reference_point(self, W: int, H: int) -> tuple[float, float]:
        hist = self._state.history
        if len(hist) >= 2:
            return _midpoint(hist[-2], hist[-1])
        if len(hist) == 1:
            return hist[-1]
        return (W / 2.0, H / 2.0)

    def _unvisited(self, widgets: list[Widget]) -> list[Widget]:
        q = self.config.visited_quant_px
        visited = self._state.visited_centers
        return [w for w in widgets if _quantize(w.center, q) not in visited]

    def _pick_target(self, candidates: list[Widget], ref: tuple[float, float]) -> Widget:
        return min(
            candidates,
            key=lambda w: (_euclid(w.center, ref), hash(tuple(w.bbox))),
        )

    def _random_swipe(self, W: int, H: int, reason: str) -> dict[str, Any]:
        direction = self._rng.choice(["up", "down", "left", "right"])
        return {
            "action_type": "swipe",
            "args": {
                "coordinate": _scale_to_1000((W / 2.0, H / 2.0), W, H),
                "direction": direction,
            },
            "thought": f"PoP-Center fallback ({reason}); random direction={direction}",
            "action_desc": f"swipe({direction}, reason={reason})",
            "_robotest": {
                "pixel_center": [W / 2.0, H / 2.0],
                "screen_size": [W, H],
                "fallback_reason": reason,
            },
        }

    def _is_loop(self) -> bool:
        threshold = self.config.loop_guard_threshold
        keys = self._state.recent_action_keys
        if len(keys) < threshold:
            return False
        tail = list(keys)[-threshold:]
        return all(k == tail[0] for k in tail) and tail[0][0] == "click"

    def _commit(self, action: dict[str, Any], W: int, H: int) -> dict[str, Any]:
        info = action.get("_robotest", {})
        pixel_center = tuple(info.get("pixel_center") or (W / 2.0, H / 2.0))
        if action["action_type"] == "click":
            q = _quantize(pixel_center, self.config.visited_quant_px)
            self._state.history.append(pixel_center)
            self._state.visited_centers.add(q)
            self._state.recent_action_keys.append(("click", q))
        else:
            self._state.recent_action_keys.append(
                ("swipe", action["args"].get("direction", "none"))
            )
        self._state.step_count += 1
        return action
