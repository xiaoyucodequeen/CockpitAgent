"""Convert external-camera widget detections into AppAgent UI elements.

The number painted on a screenshot is deliberately separate from ``uid``:
numbers are valid only for one observation, whereas AppAgent documentation is
stored by a stable element identifier.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable, Protocol, Sequence

import cv2
import numpy as np


class WidgetDetector(Protocol):
    def detect(self, frame: bytes | np.ndarray) -> Sequence[Any]: ...


SEMANTIC_ELEMENT_PROMPT = """You are the visual perception adapter for AppAgent on an in-vehicle infotainment screen. Identify every visibly tappable UI element in the screenshot, including text buttons, cards, tabs, switches and icon-only buttons. Do not include decorative background regions.

Return strict JSON only:
{"elements":[{"name":"stable concise name","type":"button|card|tab|switch|icon","bbox":[x1,y1,x2,y2]}]}

All bbox coordinates must be normalized integers in the range 0..1000 relative to the screenshot. Do not return markdown or explanatory text."""


def _first_json_object(value: str) -> dict:
    start = value.find("{")
    if start < 0:
        raise ValueError("element detector returned no JSON object")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(value)):
        char = value[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                parsed = json.loads(value[start:index + 1])
                if not isinstance(parsed, dict):
                    raise ValueError("element detector JSON root must be an object")
                return parsed
    raise ValueError("element detector returned incomplete JSON")


@dataclass(frozen=True)
class VisualElement:
    display_index: int
    uid: str
    bbox: tuple[int, int, int, int]
    element_type: str
    text: str = ""
    confidence: float | None = None

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def appagent_bbox(self) -> tuple[tuple[int, int], tuple[int, int]]:
        x1, y1, x2, y2 = self.bbox
        return ((x1, y1), (x2, y2))


def _normalise_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip().lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "", text)
    return text[:24]


def _dhash(crop: np.ndarray) -> str:
    if crop.size == 0:
        return "empty"
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    resized = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = resized[:, 1:] > resized[:, :-1]
    value = 0
    for bit in bits.flat:
        value = (value << 1) | int(bit)
    return f"{value:016x}"


def _stable_uid(
    image: np.ndarray,
    bbox: tuple[int, int, int, int],
    element_type: str,
    text: str,
) -> str:
    """Build a jitter-tolerant visual resource id.

    Geometry is quantised to 5% bins. Text widgets use OCR text as the visual
    anchor; icon-like widgets use a small difference hash of their crop.
    """

    height, width = image.shape[:2]
    x1, y1, x2, y2 = bbox
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    bw, bh = x2 - x1, y2 - y1

    def q(value: float, total: int) -> int:
        return max(0, min(20, int(round(value / max(1, total) * 20))))

    safe_text = _normalise_text(text)
    if safe_text:
        anchor = safe_text
    else:
        crop = image[max(0, y1):min(height, y2), max(0, x1):min(width, x2)]
        anchor = _dhash(crop)[:10]
    raw = f"{element_type}|{anchor}|{q(cx, width)}|{q(cy, height)}|{q(bw, width)}|{q(bh, height)}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    readable = re.sub(r"[^\w-]+", "_", anchor)[:18] or "widget"
    return f"visual_{element_type}_{readable}_{digest}"


def _read_widget(widget: Any) -> tuple[str, tuple[int, int, int, int], str, float | None]:
    if isinstance(widget, dict):
        element_type = str(widget.get("type", "widget"))
        bbox_value = widget.get("bbox")
        text = str(widget.get("text") or "")
        confidence = widget.get("conf")
    else:
        element_type = str(getattr(widget, "type", "widget"))
        bbox_value = getattr(widget, "bbox", None)
        text = str(getattr(widget, "text", "") or "")
        confidence = getattr(widget, "conf", None)
    if not isinstance(bbox_value, Iterable):
        raise ValueError("widget is missing bbox")
    values = tuple(int(round(float(v))) for v in bbox_value)
    if len(values) != 4:
        raise ValueError(f"bbox must contain four values, got {values!r}")
    return element_type, values, text, float(confidence) if confidence is not None else None


class VisualElementProvider:
    """Wrap a pure-vision detector and produce deterministic AppAgent elements."""

    def __init__(self, detector: WidgetDetector):
        self.detector = detector

    def detect(self, image: bytes | np.ndarray) -> list[VisualElement]:
        if isinstance(image, bytes):
            array = np.frombuffer(image, dtype=np.uint8)
            frame = cv2.imdecode(array, cv2.IMREAD_COLOR)
            if frame is None:
                raise ValueError("could not decode image bytes")
        else:
            frame = image
        if frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError(f"expected BGR image, got shape {frame.shape}")

        height, width = frame.shape[:2]
        candidates: list[tuple[str, tuple[int, int, int, int], str, float | None]] = []
        for widget in self.detector.detect(frame):
            element_type, bbox, text, confidence = _read_widget(widget)
            x1, y1, x2, y2 = bbox
            x1, y1 = max(0, min(width - 1, x1)), max(0, min(height - 1, y1))
            x2, y2 = max(0, min(width, x2)), max(0, min(height, y2))
            if x2 <= x1 or y2 <= y1:
                continue
            candidates.append((element_type, (x1, y1, x2, y2), text, confidence))

        # Match AppAgent's visual reading order. A 2% y-bin prevents tiny OCR
        # jitter from arbitrarily swapping horizontally adjacent elements.
        row_height = max(1, int(round(height * 0.02)))
        candidates.sort(key=lambda item: (((item[1][1] + item[1][3]) // 2) // row_height, item[1][0]))

        result: list[VisualElement] = []
        seen: set[tuple[int, int, int, int]] = set()
        for element_type, bbox, text, confidence in candidates:
            if bbox in seen:
                continue
            seen.add(bbox)
            result.append(
                VisualElement(
                    display_index=len(result) + 1,
                    uid=_stable_uid(frame, bbox, element_type, text),
                    bbox=bbox,
                    element_type=element_type,
                    text=text,
                    confidence=confidence,
                )
            )
        return result


class SemanticVisualElementProvider:
    """Use the baseline's vision model only as the missing XML perception bridge."""

    def __init__(self, responder: Callable[[str, Sequence[np.ndarray]], Awaitable[str]]):
        self._responder = responder
        self.last_page_name = ""
        self.last_response = ""

    async def detect_async(self, image: np.ndarray) -> list[VisualElement]:
        response = await self._responder(SEMANTIC_ELEMENT_PROMPT, [image])
        self.last_response = response
        payload = _first_json_object(response)
        self.last_page_name = str(payload.get("page_name") or "")
        height, width = image.shape[:2]
        confidence_map = {"high": 0.95, "medium": 0.75, "low": 0.5}
        widgets = []
        for item in payload.get("elements", []):
            if not isinstance(item, dict):
                continue
            bbox = item.get("bbox")
            if not isinstance(bbox, list) or len(bbox) != 4:
                continue
            try:
                x1, y1, x2, y2 = [float(value) for value in bbox]
            except (TypeError, ValueError):
                continue
            if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.0:
                x1, y1, x2, y2 = x1 * 1000, y1 * 1000, x2 * 1000, y2 * 1000
            if min(x1, y1, x2, y2) < 0 or max(x1, y1, x2, y2) > 1000:
                continue
            pixel_bbox = [
                round(x1 / 1000 * width),
                round(y1 / 1000 * height),
                round(x2 / 1000 * width),
                round(y2 / 1000 * height),
            ]
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            confidence = confidence_map.get(str(item.get("confidence") or "").lower(), 0.75)
            widgets.append(
                {
                    "type": str(item.get("type") or "widget").lower(),
                    "bbox": pixel_bbox,
                    "text": name,
                    "conf": confidence,
                }
            )
        elements = VisualElementProvider(_StaticDetector(widgets)).detect(image)
        if not elements:
            raise ValueError("semantic element detector returned no valid tappable elements")
        return elements


class _StaticDetector:
    def __init__(self, widgets: Sequence[dict]):
        self.widgets = widgets

    def detect(self, _frame: bytes | np.ndarray) -> Sequence[dict]:
        return self.widgets
