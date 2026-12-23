"""Fail-closed UOG replay boundary for offline AppAgent exploration.

The adapter exposes only screenshots and click results to AppAgent.  UOG ids,
elements and transitions are used internally and are never added to prompts.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import cv2
import numpy as np
from sqlalchemy import or_, select

from baselines.appagent.physical_adapter.elements import VisualElement
from baselines.appagent.physical_adapter.explorer import PhysicalObservation
from database.models.knowledge import (
    KnowledgeElement,
    KnowledgePage,
    KnowledgePageScreenshot,
    KnowledgeTransition,
)


REPLAY_FAILURE_CODES = {
    "initial_page_unresolved",
    "source_screenshot_missing",
    "element_unmatched",
    "element_ambiguous",
    "transition_missing",
    "transition_ambiguous",
    "same_page_state_unavailable",
    "target_screenshot_missing",
    "screenshot_decode_failed",
    "invalid_model_response",
}


class ReplayDataError(RuntimeError):
    def __init__(self, code: str, detail: str):
        if code not in REPLAY_FAILURE_CODES:
            raise ValueError(f"unsupported replay failure code: {code}")
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class CanonicalScreenshot:
    page_id: str
    image: np.ndarray
    image_hash: str
    source: str


@dataclass(frozen=True)
class MatchedElement:
    element_id: str
    page_id: str
    display_text: str
    bbox: tuple[float, float, float, float]


def normalize_element_name(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    return re.sub(r"\s+", "", text)


def parse_normalized_bbox(position: object) -> tuple[float, float, float, float] | None:
    """Strictly parse a JSON/list/string bbox and normalize it to 0..1."""

    value = position
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", text)
            if len(numbers) != 4:
                return None
            value = [float(number) for number in numbers]
    if isinstance(value, dict):
        value = value.get("bbox")
    if isinstance(value, str):
        text = value.strip()
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", text)
            if len(numbers) != 4:
                return None
            value = [float(number) for number in numbers]
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        coords = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    if not all(np.isfinite(item) for item in coords):
        return None
    scale = 1000.0 if max(abs(item) for item in coords) > 1.0 else 1.0
    coords = [item / scale for item in coords]
    x1, y1, x2, y2 = coords
    if min(coords) < 0.0 or max(coords) > 1.0 or x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def match_clicked_element(
    *,
    action: dict,
    image_size: tuple[int, int],
    elements: Sequence[KnowledgeElement],
) -> MatchedElement:
    """Map one AppAgent tag click to one UOG element without fuzzy guesses."""

    args = action.get("args") or {}
    app_bbox = args.get("appagent_bbox")
    if not isinstance(app_bbox, (list, tuple)) or len(app_bbox) != 4:
        raise ReplayDataError("element_unmatched", "AppAgent element bbox is missing or invalid")
    width, height = image_size
    if width <= 0 or height <= 0:
        raise ReplayDataError("element_unmatched", "source image dimensions are invalid")
    try:
        ax1, ay1, ax2, ay2 = [float(value) for value in app_bbox]
    except (TypeError, ValueError) as exc:
        raise ReplayDataError("element_unmatched", "AppAgent element bbox is invalid") from exc
    if ax2 <= ax1 or ay2 <= ay1:
        raise ReplayDataError("element_unmatched", "AppAgent element bbox is empty")
    point = ((ax1 + ax2) / (2.0 * width), (ay1 + ay2) / (2.0 * height))

    coordinate = args.get("coordinate")
    if not isinstance(coordinate, (list, tuple)) or len(coordinate) != 2:
        raise ReplayDataError("element_unmatched", "AppAgent click coordinate is missing")
    try:
        coordinate_point = (float(coordinate[0]) / 1000.0, float(coordinate[1]) / 1000.0)
    except (TypeError, ValueError) as exc:
        raise ReplayDataError("element_unmatched", "AppAgent click coordinate is invalid") from exc
    if max(abs(point[0] - coordinate_point[0]), abs(point[1] - coordinate_point[1])) > 0.01:
        raise ReplayDataError("element_unmatched", "AppAgent bbox center and click coordinate disagree")

    candidates: list[MatchedElement] = []
    for element in elements:
        bbox = parse_normalized_bbox(element.position)
        if bbox is None:
            continue
        x1, y1, x2, y2 = bbox
        if x1 <= point[0] <= x2 and y1 <= point[1] <= y2:
            candidates.append(
                MatchedElement(
                    element_id=element.element_id,
                    page_id=element.page_id,
                    display_text=str(element.display_text or element.function or ""),
                    bbox=bbox,
                )
            )

    if not candidates:
        raise ReplayDataError("element_unmatched", "no UOG element contains the clicked center")
    if len(candidates) == 1:
        return candidates[0]

    requested_name = normalize_element_name(args.get("component"))
    exact = [
        candidate
        for candidate in candidates
        if requested_name and normalize_element_name(candidate.display_text) == requested_name
    ]
    if len(exact) == 1:
        return exact[0]
    raise ReplayDataError(
        "element_ambiguous",
        f"clicked center belongs to {len(candidates)} UOG elements and exact name is not unique",
    )


def decode_screenshot(payload: bytes, *, source: str) -> tuple[np.ndarray, str]:
    digest = hashlib.sha256(payload).hexdigest()
    image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ReplayDataError("screenshot_decode_failed", f"could not decode {source}")
    return image, digest


class UOGReplayEnvironment:
    """Observation and click boundary backed by read-only UOG data."""

    def __init__(
        self,
        db_session_factory,
        element_provider,
        *,
        device_id: str = "default",
        initial_page_map_path: str | Path,
        backend_root: str | Path,
        trace_callback: Callable[[dict], None] | None = None,
        element_cache: dict[str, tuple[VisualElement, ...]] | None = None,
        perception_metadata_getter: Callable[[], dict] | None = None,
    ):
        self.db_session_factory = db_session_factory
        self.element_provider = element_provider
        self.device_id = device_id
        self.initial_page_map_path = Path(initial_page_map_path)
        self.backend_root = Path(backend_root)
        self.trace_callback = trace_callback
        self.element_cache = element_cache if element_cache is not None else {}
        self.perception_metadata_getter = perception_metadata_getter
        self.current_page_id: str | None = None
        self.history: list[str] = []
        self.frame_seq = 0
        self.last_error: ReplayDataError | None = None
        self.visited_pages: list[str] = []
        self.model_calls = {"element_detection": 0}
        self.timings_ms = {"element_detection": 0.0}
        self._screenshots: dict[str, CanonicalScreenshot] = {}

    def _trace(self, payload: dict) -> None:
        if self.trace_callback is not None:
            self.trace_callback(payload)

    def _load_initial_map(self) -> dict:
        try:
            payload = json.loads(self.initial_page_map_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReplayDataError(
                "initial_page_unresolved",
                f"could not read versioned mapping {self.initial_page_map_path}",
            ) from exc
        return payload

    async def set_initial_page(self, initial_page_label: str) -> str:
        mapping = self._load_initial_map().get("mappings", {}).get(initial_page_label)
        if not isinstance(mapping, dict):
            raise ReplayDataError(
                "initial_page_unresolved",
                f"initial label {initial_page_label!r} is absent from versioned mapping",
            )
        page_ids = [str(value) for value in mapping.get("page_ids", []) if str(value)]
        page_names = [str(value) for value in mapping.get("page_names", []) if str(value)]
        if not page_ids and not page_names:
            raise ReplayDataError("initial_page_unresolved", "mapping has no exact candidates")
        async with self.db_session_factory() as db:
            rows = (
                await db.execute(
                    select(KnowledgePage).where(
                        KnowledgePage.device_id == self.device_id,
                        or_(
                            KnowledgePage.page_id.in_(page_ids),
                            KnowledgePage.page_name.in_(page_names),
                        ),
                    )
                )
            ).scalars().all()
        unique = {row.page_id: row for row in rows}
        if len(unique) != 1:
            raise ReplayDataError(
                "initial_page_unresolved",
                f"label {initial_page_label!r} matched {len(unique)} pages; expected exactly one",
            )
        self.current_page_id = next(iter(unique))
        await self._load_screenshot(self.current_page_id, role="source")
        self.history.clear()
        self.frame_seq = 1
        self.visited_pages = [self.current_page_id]
        self._trace(
            {
                "event": "initial_page_resolved",
                "initial_page_label": initial_page_label,
                "page_id": self.current_page_id,
                "page_name": unique[self.current_page_id].page_name,
            }
        )
        return self.current_page_id

    async def _get_page(self, page_id: str) -> KnowledgePage | None:
        async with self.db_session_factory() as db:
            return (
                await db.execute(
                    select(KnowledgePage).where(
                        KnowledgePage.device_id == self.device_id,
                        KnowledgePage.page_id == page_id,
                    )
                )
            ).scalar_one_or_none()

    async def _load_screenshot(self, page_id: str, *, role: str) -> CanonicalScreenshot:
        cached = self._screenshots.get(page_id)
        if cached is not None:
            return cached
        missing_code = "source_screenshot_missing" if role == "source" else "target_screenshot_missing"
        page = await self._get_page(page_id)
        if page is None:
            raise ReplayDataError(missing_code, f"UOG page {page_id!r} does not exist")

        if page.screenshot_path:
            path = Path(page.screenshot_path)
            if not path.is_absolute():
                path = self.backend_root / path
            if not path.is_file():
                raise ReplayDataError(missing_code, f"screenshot path is missing: {path}")
            try:
                payload = path.read_bytes()
            except OSError as exc:
                raise ReplayDataError(missing_code, f"could not read screenshot path: {path}") from exc
            image, image_hash = decode_screenshot(payload, source=str(path))
            screenshot = CanonicalScreenshot(page_id, image, image_hash, f"path:{path}")
        else:
            async with self.db_session_factory() as db:
                references = (
                    await db.execute(
                        select(KnowledgePageScreenshot).where(
                            KnowledgePageScreenshot.device_id == self.device_id,
                            KnowledgePageScreenshot.page_id == page_id,
                            KnowledgePageScreenshot.is_reference.is_(True),
                        ).order_by(KnowledgePageScreenshot.id.asc())
                    )
                ).scalars().all()
            if not references:
                raise ReplayDataError(
                    missing_code,
                    f"page {page_id!r} has no reference screenshot",
                )
            # Multiple visual variants are valid.  Always choose the oldest
            # persisted reference (smallest database id) so replay, tags and
            # generated document UIDs remain reproducible across runs.
            reference = min(
                references,
                key=lambda item: (
                    item.id is None,
                    item.id if item.id is not None else 0,
                ),
            )
            image, computed_hash = decode_screenshot(
                bytes(reference.screenshot_bytes), source=f"database:{page_id}:{reference.id}"
            )
            screenshot = CanonicalScreenshot(
                page_id,
                image,
                computed_hash,
                f"database:{reference.id}",
            )
        self._screenshots[page_id] = screenshot
        return screenshot

    async def _detect_elements(self, screenshot: CanonicalScreenshot) -> tuple[VisualElement, ...]:
        cached = self.element_cache.get(screenshot.image_hash)
        if cached is not None:
            return cached
        import time

        started = time.perf_counter()
        try:
            if hasattr(self.element_provider, "detect_async"):
                detected = await self.element_provider.detect_async(screenshot.image.copy())
            else:
                import asyncio

                detected = await asyncio.to_thread(self.element_provider.detect, screenshot.image.copy())
        except Exception as exc:
            metadata = (
                self.perception_metadata_getter()
                if self.perception_metadata_getter is not None
                else {}
            )
            self._trace(
                {
                    "event": "element_detection_model_response",
                    "success": False,
                    "image_hash": screenshot.image_hash,
                    "raw_response": str(getattr(self.element_provider, "last_response", "") or ""),
                    "response_metadata": metadata,
                    "parse_error": str(exc),
                }
            )
            raise ReplayDataError("invalid_model_response", f"element detection failed: {exc}") from exc
        finally:
            self.timings_ms["element_detection"] += (time.perf_counter() - started) * 1000.0
            self.model_calls["element_detection"] += 1
        if not detected:
            raise ReplayDataError("invalid_model_response", "element detector returned no tappable elements")
        metadata = (
            self.perception_metadata_getter()
            if self.perception_metadata_getter is not None
            else {}
        )
        self._trace(
            {
                "event": "element_detection_model_response",
                "success": True,
                "image_hash": screenshot.image_hash,
                "raw_response": str(getattr(self.element_provider, "last_response", "") or ""),
                "response_metadata": metadata,
                "detected_element_count": len(detected),
            }
        )
        frozen = tuple(detected)
        self.element_cache[screenshot.image_hash] = frozen
        return frozen

    async def observe(self, after_frame_seq: int | None = None) -> PhysicalObservation:
        if self.current_page_id is None:
            raise ReplayDataError("initial_page_unresolved", "replay initial page was not set")
        screenshot = await self._load_screenshot(self.current_page_id, role="source")
        elements = await self._detect_elements(screenshot)
        self._trace(
            {
                "event": "observation",
                "page_id": self.current_page_id,
                "image_hash": screenshot.image_hash,
                "image_source": screenshot.source,
                "frame_seq": self.frame_seq,
                "element_count": len(elements),
                "cache_key": screenshot.image_hash,
            }
        )
        return PhysicalObservation(screenshot.image.copy(), list(elements), None, self.frame_seq)

    async def execute_click(self, action: dict) -> tuple[bool, str | None]:
        self.last_error = None
        try:
            if self.current_page_id is None:
                raise ReplayDataError("initial_page_unresolved", "replay initial page was not set")
            source_page_id = self.current_page_id
            source_shot = await self._load_screenshot(source_page_id, role="source")
            async with self.db_session_factory() as db:
                elements = (
                    await db.execute(
                        select(KnowledgeElement).where(
                            KnowledgeElement.device_id == self.device_id,
                            KnowledgeElement.page_id == source_page_id,
                        )
                    )
                ).scalars().all()
            height, width = source_shot.image.shape[:2]
            matched = match_clicked_element(
                action=action,
                image_size=(width, height),
                elements=elements,
            )
            async with self.db_session_factory() as db:
                transitions = (
                    await db.execute(
                        select(KnowledgeTransition).where(
                            KnowledgeTransition.device_id == self.device_id,
                            KnowledgeTransition.source_page_id == source_page_id,
                            KnowledgeTransition.trigger_element_id == matched.element_id,
                        )
                    )
                ).scalars().all()
            transitions = [
                transition
                for transition in transitions
                if str(transition.action or "").strip().casefold() in {"click", "tap"}
            ]
            if not transitions:
                raise ReplayDataError(
                    "transition_missing",
                    f"no transition for ({source_page_id}, {matched.element_id})",
                )
            target_ids = {transition.target_page_id for transition in transitions}
            if len(transitions) != 1 or len(target_ids) != 1:
                raise ReplayDataError(
                    "transition_ambiguous",
                    f"({source_page_id}, {matched.element_id}) has {len(transitions)} transitions",
                )
            transition = transitions[0]
            if transition.target_page_id == source_page_id:
                raise ReplayDataError(
                    "same_page_state_unavailable",
                    f"transition {transition.transition_id} stays on the same canonical page",
                )
            target_shot = await self._load_screenshot(transition.target_page_id, role="target")
            self.history.append(source_page_id)
            self.current_page_id = transition.target_page_id
            self.frame_seq += 1
            if self.current_page_id not in self.visited_pages:
                self.visited_pages.append(self.current_page_id)
            self._trace(
                {
                    "event": "replay_click",
                    "appagent_tag": (action.get("args") or {}).get("appagent_display_index"),
                    "appagent_uid": (action.get("args") or {}).get("appagent_uid"),
                    "appagent_name": (action.get("args") or {}).get("component"),
                    "appagent_bbox": (action.get("args") or {}).get("appagent_bbox"),
                    "click_coordinate": (action.get("args") or {}).get("coordinate"),
                    "source_page_id": source_page_id,
                    "matched_element_id": matched.element_id,
                    "matched_element_name": matched.display_text,
                    "matched_element_bbox": list(matched.bbox),
                    "transition_id": transition.transition_id,
                    "target_page_id": transition.target_page_id,
                    "before_image_hash": source_shot.image_hash,
                    "after_image_hash": target_shot.image_hash,
                }
            )
            return True, None
        except ReplayDataError as exc:
            self.last_error = exc
            self._trace({"event": "replay_failure", "code": exc.code, "detail": exc.detail})
            return False, str(exc)

    async def execute_back(self) -> bool:
        self.last_error = None
        if not self.history:
            self.last_error = ReplayDataError("transition_missing", "replay BACK history is empty")
            self._trace(
                {"event": "replay_failure", "code": self.last_error.code, "detail": self.last_error.detail}
            )
            return False
        target_page_id = self.history[-1]
        try:
            target_shot = await self._load_screenshot(target_page_id, role="target")
        except ReplayDataError as exc:
            self.last_error = exc
            self._trace({"event": "replay_failure", "code": exc.code, "detail": exc.detail})
            return False
        source_page_id = self.current_page_id
        self.history.pop()
        self.current_page_id = target_page_id
        self.frame_seq += 1
        self._trace(
            {
                "event": "replay_back",
                "source_page_id": source_page_id,
                "target_page_id": target_page_id,
                "after_image_hash": target_shot.image_hash,
            }
        )
        return True
