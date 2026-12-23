"""Strict parsing and coordinate conversion for click-only AppAgent actions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Mapping, Sequence

from .elements import VisualElement


class ActionParseError(ValueError):
    pass


@dataclass(frozen=True)
class ExploreAction:
    action_type: Literal["tap", "FINISH"]
    element_index: int | None
    observation: str
    thought: str
    summary: str
    raw_response: str


@dataclass(frozen=True)
class Reflection:
    decision: Literal["INEFFECTIVE", "BACK", "CONTINUE", "SUCCESS"]
    thought: str
    documentation: str = ""


@dataclass(frozen=True)
class TaskAction:
    action_type: Literal["tap", "grid", "FINISH"]
    element_index: int | None
    observation: str
    thought: str
    summary: str


@dataclass(frozen=True)
class GridTapAction:
    action_type: Literal["tap", "FINISH"]
    area: int | None
    subarea: str | None
    observation: str
    thought: str
    summary: str


def _field(response: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}:\s*(.*?)\s*$", response, re.MULTILINE)
    if not match:
        raise ActionParseError(f"missing {name} field")
    return match.group(1).strip()


def _parse_tap_element_index(action_text: str) -> int | None:
    """Accept the positional AppAgent form and its common keyword variant."""

    match = re.fullmatch(
        r"tap\(\s*(?:(?:element\s*=\s*)?)(\d+)\s*\)",
        action_text,
    )
    return int(match.group(1)) if match else None


def parse_explore_response(response: str, element_count: int) -> ExploreAction:
    """Parse the official AppAgent response shape with a strict action allowlist."""

    observation = _field(response, "Observation")
    thought = _field(response, "Thought")
    action_text = _field(response, "Action")
    summary = _field(response, "Summary")
    if action_text == "FINISH":
        return ExploreAction("FINISH", None, observation, thought, summary, response)
    index = _parse_tap_element_index(action_text)
    if index is None:
        raise ActionParseError(
            f"unsupported physical AppAgent action {action_text!r}; "
            "only tap(n), tap(element=n), or FINISH are allowed"
        )
    if not 1 <= index <= element_count:
        raise ActionParseError(f"element index {index} is outside 1..{element_count}")
    return ExploreAction("tap", index, observation, thought, summary, response)


def parse_reflection_response(response: str) -> Reflection:
    decision = _field(response, "Decision").upper()
    thought = _field(response, "Thought")
    if decision not in {"INEFFECTIVE", "BACK", "CONTINUE", "SUCCESS"}:
        raise ActionParseError(f"unsupported reflection decision {decision!r}")
    documentation = ""
    if decision != "INEFFECTIVE":
        documentation = _field(response, "Documentation")
    return Reflection(decision, thought, documentation)  # type: ignore[arg-type]


def parse_task_response(response: str, element_count: int) -> TaskAction:
    observation = _field(response, "Observation")
    thought = _field(response, "Thought")
    action_text = _field(response, "Action")
    summary = _field(response, "Summary")
    if action_text == "FINISH":
        return TaskAction("FINISH", None, observation, thought, summary)
    if re.fullmatch(r"grid\(\s*\)", action_text):
        return TaskAction("grid", None, observation, thought, summary)
    index = _parse_tap_element_index(action_text)
    if index is None:
        raise ActionParseError(
            f"unsupported physical AppAgent task action {action_text!r}; "
            "only tap(n), tap(element=n), grid(), or FINISH are allowed"
        )
    if not 1 <= index <= element_count:
        raise ActionParseError(f"element index {index} is outside 1..{element_count}")
    return TaskAction("tap", index, observation, thought, summary)


GRID_SUBAREAS = {
    "center",
    "top-left",
    "top",
    "top-right",
    "left",
    "right",
    "bottom-left",
    "bottom",
    "bottom-right",
}


def parse_grid_response(response: str, area_count: int) -> GridTapAction:
    observation = _field(response, "Observation")
    thought = _field(response, "Thought")
    action_text = _field(response, "Action")
    summary = _field(response, "Summary")
    if action_text == "FINISH":
        return GridTapAction("FINISH", None, None, observation, thought, summary)
    match = re.fullmatch(r'tap\(\s*(\d+)\s*,\s*"([a-z-]+)"\s*\)', action_text)
    if not match:
        raise ActionParseError(
            f"unsupported AppAgent grid action {action_text!r}; only tap(area, \"subarea\") or FINISH are allowed"
        )
    area, subarea = int(match.group(1)), match.group(2)
    if not 1 <= area <= area_count:
        raise ActionParseError(f"grid area {area} is outside 1..{area_count}")
    if subarea not in GRID_SUBAREAS:
        raise ActionParseError(f"unsupported grid subarea {subarea!r}")
    return GridTapAction("tap", area, subarea, observation, thought, summary)


def resolve_element(action: ExploreAction, elements: Sequence[VisualElement]) -> VisualElement:
    if action.action_type != "tap" or action.element_index is None:
        raise ValueError("only tap actions resolve to elements")
    return elements[action.element_index - 1]


def element_center_to_backend_coordinate(
    element: VisualElement,
    image_size: tuple[int, int],
    roi_info: Mapping[str, object] | None,
) -> list[int]:
    """Map an ROI element center to PhysicalBackend's 0..1000 coordinate space."""

    width, height = image_size
    if width <= 0 or height <= 0:
        raise ValueError("image dimensions must be positive")
    x, y = element.center
    if roi_info and roi_info.get("bbox_4000"):
        rx, ry, rw, rh = (float(v) for v in roi_info["bbox_4000"])  # type: ignore[index]
        x_4000 = rx + x / width * rw
        y_3000 = ry + y / height * rh
        norm_x, norm_y = x_4000 / 4.0, y_3000 / 3.0
    else:
        norm_x, norm_y = x / width * 1000.0, y / height * 1000.0
    return [max(0, min(1000, round(norm_x))), max(0, min(1000, round(norm_y)))]


def point_to_backend_coordinate(
    x: int,
    y: int,
    image_size: tuple[int, int],
    roi_info: Mapping[str, object] | None,
) -> list[int]:
    point = VisualElement(1, "grid_point", (x, y, x, y), "grid")
    return element_center_to_backend_coordinate(point, image_size, roi_info)
