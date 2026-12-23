"""Persistence helpers for UOG exploration.

The recorder deliberately does not decide what to explore.  It only persists
confirmed pages, their one-shot Doubao element inventory, and observed edges.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

from sqlalchemy import select

from agents.ui_element_detector import detect_ui_elements
from database.models.knowledge import (
    KnowledgeElement,
    KnowledgePage,
    KnowledgeTransition,
)

logger = logging.getLogger(__name__)

DOUBAO_ATTEMPTED_MARKER = "[exploration:doubao_attempted]"
DOUBAO_DETECTED_MARKER = "[exploration:doubao_detected]"


class UOGRecorder:
    """Write only evidence that has been confirmed by the exploration loop."""

    def __init__(
        self,
        db_session_factory,
        device_id: str = "default",
        *,
        element_detector: Optional[Callable[[bytes], Awaitable[list[dict]]]] = None,
    ):
        self.db_session_factory = db_session_factory
        self.device_id = device_id
        self.element_detector = element_detector or self._detect_page_once
        self.known_pages: set[str] = set()
        self.detected_pages: set[str] = set()
        self.pending_pages: dict[str, bytes] = {}
        self._page_lock = asyncio.Lock()

    async def init(self) -> None:
        """Load the current graph without creating obsolete seed pages."""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(
                    KnowledgePage.page_id,
                    KnowledgePage.description,
                ).where(KnowledgePage.device_id == self.device_id)
            )
            rows = result.all()
        self.known_pages = {row[0] for row in rows}
        self.detected_pages = {
            row[0]
            for row in rows
            if DOUBAO_ATTEMPTED_MARKER in (row[1] or "")
        }
        logger.info(
            "[UOGRecorder] loaded pages=%s doubao_attempted=%s device=%s",
            len(self.known_pages),
            len(self.detected_pages),
            self.device_id,
        )

    async def page_exists(self, page_id: str) -> bool:
        if page_id in self.known_pages:
            return True
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_id).where(
                    KnowledgePage.device_id == self.device_id,
                    KnowledgePage.page_id == page_id,
                )
            )
            exists = result.scalar_one_or_none() is not None
        if exists:
            self.known_pages.add(page_id)
        return exists

    async def load_page_names(self) -> dict[str, str]:
        """Load stable IDs and human-readable names for PSE diagnostics."""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_id, KnowledgePage.page_name).where(
                    KnowledgePage.device_id == self.device_id
                )
            )
            return {
                page_id: page_name or page_id
                for page_id, page_name in result.all()
            }

    async def load_elements(self, page_id: str) -> list[dict]:
        """Return the exact stored element ids used as exploration triggers."""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeElement).where(
                    KnowledgeElement.device_id == self.device_id,
                    KnowledgeElement.page_id == page_id,
                )
            )
            rows = result.scalars().all()

        elements: list[dict] = []
        for row in rows:
            try:
                position = json.loads(row.position or "{}")
            except (TypeError, json.JSONDecodeError):
                position = {}
            elements.append(
                {
                    "element_id": row.element_id,
                    "name": row.display_text or row.function or row.element_id,
                    "type": row.type or "unknown",
                    "bbox": position.get("bbox"),
                    "zone": position.get("zone"),
                    "confidence": position.get("confidence", "medium"),
                }
            )
        return elements

    async def save_discovered_page(self, page_id: str, frame: bytes) -> bool:
        """Persist a newly confirmed page and call Doubao at most once.

        The attempted marker is committed before the network call.  A failed
        detector call therefore cannot turn page re-entry into repeated paid
        calls; a manual repair/retry can still clear the marker explicitly.
        """
        async with self._page_lock:
            if await self.page_exists(page_id):
                logger.info(
                    "[UOGRecorder] page %s already exists; skip Doubao", page_id
                )
                return False

            async with self.db_session_factory() as db:
                db.add(
                    KnowledgePage(
                        page_id=page_id,
                        device_id=self.device_id,
                        page_name=f"自动探索页面 {page_id[-8:]}",
                        description=(
                            "UOG 自主探索发现；"
                            f"{DOUBAO_ATTEMPTED_MARKER}"
                        ),
                    )
                )
                await db.commit()
            self.known_pages.add(page_id)
            self.detected_pages.add(page_id)

            await self._save_screenshot_and_features(
                page_id,
                frame,
                is_reference=False,
                source="exploration",
            )

            try:
                detected = await self.element_detector(frame)
            except Exception as exc:
                logger.exception(
                    "[UOGRecorder] one-shot Doubao detection failed page=%s: %s",
                    page_id,
                    exc,
                )
                async with self.db_session_factory() as db:
                    result = await db.execute(
                        select(KnowledgePage).where(
                            KnowledgePage.device_id == self.device_id,
                            KnowledgePage.page_id == page_id,
                        )
                    )
                    page = result.scalar_one_or_none()
                    if page:
                        page.description = (
                            f"{page.description or ''} "
                            "[exploration:doubao_failed]"
                        ).strip()
                    await db.commit()
                return True

            if isinstance(detected, dict):
                page_name = str(detected.get("page_name") or "").strip()
                elements = list(detected.get("elements") or [])
            else:
                page_name = ""
                elements = list(detected or [])

            async with self.db_session_factory() as db:
                for index, element in enumerate(elements):
                    name = str(element.get("name") or "").strip()
                    bbox = element.get("bbox")
                    if not name or not isinstance(bbox, list) or len(bbox) != 4:
                        continue
                    numeric_bbox = [float(value) for value in bbox]
                    scale = 1000.0 if max(numeric_bbox) > 1.0 else 1.0
                    normalized_bbox = [
                        round(value / scale, 6) for value in numeric_bbox
                    ]
                    element_id = self._element_id(page_id, index, name)
                    db.add(
                        KnowledgeElement(
                            element_id=element_id,
                            device_id=self.device_id,
                            page_id=page_id,
                            type=str(element.get("type") or "unknown"),
                            display_text=name,
                            position=json.dumps(
                                {
                                    "bbox": normalized_bbox,
                                    "zone": element.get("zone"),
                                    "confidence": element.get(
                                        "confidence", "medium"
                                    ),
                                    "source": "doubao_once",
                                },
                                ensure_ascii=False,
                            ),
                            function=name,
                        )
                    )

                result = await db.execute(
                    select(KnowledgePage).where(
                        KnowledgePage.device_id == self.device_id,
                        KnowledgePage.page_id == page_id,
                    )
                )
                page = result.scalar_one_or_none()
                if page:
                    if page_name:
                        page.page_name = page_name
                    page.description = (
                        f"{page.description or ''} {DOUBAO_DETECTED_MARKER}"
                    ).strip()
                await db.commit()

            logger.info(
                "[UOGRecorder] new page=%s, Doubao elements=%s",
                page_id,
                len(elements),
            )
            return True

    async def save_confirmed_page(
        self,
        *,
        page_id: str,
        page_name: str,
        frame: bytes,
        detected: Optional[dict] = None,
        source: str = "ai_test_uog_capture",
    ) -> bool:
        """Save a manually confirmed page without calling the detector again.

        ``detected`` is the cached one-shot Doubao result collected before the
        confirmation UI is shown.  The user-confirmed page name always wins.
        """
        page_id = str(page_id or "").strip()
        page_name = str(page_name or "").strip()
        if not page_id or not page_name:
            raise ValueError("page_id 和 page_name 不能为空")

        async with self._page_lock:
            exists = await self.page_exists(page_id)
            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(KnowledgePage).where(
                        KnowledgePage.device_id == self.device_id,
                        KnowledgePage.page_id == page_id,
                    )
                )
                page = result.scalar_one_or_none()
                if page is None:
                    page = KnowledgePage(
                        page_id=page_id,
                        device_id=self.device_id,
                        page_name=page_name,
                        description=(
                            "AI 测试 UOG 单步采集人工确认；"
                            f"{DOUBAO_ATTEMPTED_MARKER}"
                        ),
                    )
                    db.add(page)
                await db.commit()

            self.known_pages.add(page_id)
            self.detected_pages.add(page_id)
            await self._save_screenshot_and_features(
                page_id,
                frame,
                is_reference=True,
                source=source,
            )

            if not exists and detected:
                await self._save_detected_elements(page_id, detected)

            logger.info(
                "[UOGRecorder] manually confirmed page=%s name=%s new=%s",
                page_id,
                page_name,
                not exists,
            )
            return not exists

    async def append_reference_screenshot(
        self,
        page_id: str,
        frame: bytes,
        *,
        source: str = "ai_test_uog_capture",
    ) -> None:
        """Append a deduplicated CV reference screenshot to an existing page."""
        if not await self.page_exists(page_id):
            raise ValueError(f"页面不存在: {page_id}")
        await self._save_screenshot_and_features(
            page_id,
            frame,
            is_reference=True,
            source=source,
        )

    async def _save_detected_elements(self, page_id: str, detected: dict) -> None:
        elements = list((detected or {}).get("elements") or [])
        async with self.db_session_factory() as db:
            for index, element in enumerate(elements):
                name = str(element.get("name") or "").strip()
                bbox = element.get("bbox")
                if not name or not isinstance(bbox, list) or len(bbox) != 4:
                    continue
                numeric_bbox = [float(value) for value in bbox]
                scale = 1000.0 if max(numeric_bbox) > 1.0 else 1.0
                normalized_bbox = [
                    round(value / scale, 6) for value in numeric_bbox
                ]
                element_id = self._element_id(page_id, index, name)
                db.add(
                    KnowledgeElement(
                        element_id=element_id,
                        device_id=self.device_id,
                        page_id=page_id,
                        type=str(element.get("type") or "unknown"),
                        display_text=name,
                        position=json.dumps(
                            {
                                "bbox": normalized_bbox,
                                "zone": element.get("zone"),
                                "confidence": element.get(
                                    "confidence", "medium"
                                ),
                                "source": "doubao_uog_capture",
                            },
                            ensure_ascii=False,
                        ),
                        function=name,
                    )
                )

            result = await db.execute(
                select(KnowledgePage).where(
                    KnowledgePage.device_id == self.device_id,
                    KnowledgePage.page_id == page_id,
                )
            )
            page = result.scalar_one_or_none()
            if page and DOUBAO_DETECTED_MARKER not in (page.description or ""):
                page.description = (
                    f"{page.description or ''} {DOUBAO_DETECTED_MARKER}"
                ).strip()
            await db.commit()

    async def record_transition(
        self,
        *,
        source_page_id: str,
        target_page_id: str,
        trigger_element_id: str,
        action: str = "click",
        session_id: Optional[str] = None,
        evidence_source: str = "uog_exploration",
    ) -> bool:
        """Upsert one observed navigation edge.

        Same-page state changes are intentionally not represented as navigation
        edges.  The unique graph key is the source, target and exact trigger.
        """
        if (
            not source_page_id
            or not target_page_id
            or source_page_id == target_page_id
            or not trigger_element_id
        ):
            return False
        if not await self.page_exists(source_page_id):
            logger.warning("[UOGRecorder] missing source page %s", source_page_id)
            return False
        if not await self.page_exists(target_page_id):
            logger.warning("[UOGRecorder] missing target page %s", target_page_id)
            return False

        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeTransition).where(
                    KnowledgeTransition.device_id == self.device_id,
                    KnowledgeTransition.source_page_id == source_page_id,
                    KnowledgeTransition.target_page_id == target_page_id,
                    KnowledgeTransition.trigger_element_id == trigger_element_id,
                )
            )
            existing = result.scalar_one_or_none()
            evidence = {
                "source": evidence_source,
                "confirmed_count": 1,
                "last_session_id": session_id,
            }
            if existing:
                try:
                    previous = json.loads(existing.feedback or "{}")
                except (TypeError, json.JSONDecodeError):
                    previous = {}
                evidence["confirmed_count"] = (
                    int(previous.get("confirmed_count", 0)) + 1
                )
                existing.action = action
                existing.condition = "post_action_page_confirmed"
                existing.feedback = json.dumps(evidence, ensure_ascii=False)
                created = False
            else:
                key = (
                    f"{self.device_id}|{source_page_id}|{target_page_id}|"
                    f"{trigger_element_id}"
                )
                digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
                db.add(
                    KnowledgeTransition(
                        device_id=self.device_id,
                        transition_id=f"uog_auto_{digest}",
                        source_page_id=source_page_id,
                        trigger_element_id=trigger_element_id,
                        action=action,
                        target_page_id=target_page_id,
                        condition="post_action_page_confirmed",
                        feedback=json.dumps(evidence, ensure_ascii=False),
                    )
                )
                created = True
            await db.commit()

        logger.info(
            "[UOGRecorder] confirmed %s --[%s/%s]--> %s (%s)",
            source_page_id,
            trigger_element_id,
            action,
            target_page_id,
            "new" if created else "seen-again",
        )
        return created

    async def load_transition_map(self) -> dict[tuple[str, str], list[str]]:
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(
                    KnowledgeTransition.source_page_id,
                    KnowledgeTransition.action,
                    KnowledgeTransition.target_page_id,
                ).where(KnowledgeTransition.device_id == self.device_id)
            )
            rows = result.all()
        transition_map: dict[tuple[str, str], list[str]] = {}
        for source, action, target in rows:
            transition_map.setdefault((source, action), [])
            if target not in transition_map[(source, action)]:
                transition_map[(source, action)].append(target)
        return transition_map

    # Compatibility wrappers used by older scripts.
    async def record_initial(self, frame: bytes, page_id: str) -> str:
        if page_id and page_id != "UNKNOWN" and not await self.page_exists(page_id):
            await self.save_discovered_page(page_id, frame)
        return page_id

    async def record_step(
        self,
        frame: bytes,
        action: dict,
        source_page_id: str,
        page_id: str,
    ) -> str:
        trigger = (action.get("args") or {}).get("element_id")
        if trigger and page_id and page_id != source_page_id:
            await self.record_transition(
                source_page_id=source_page_id,
                target_page_id=page_id,
                trigger_element_id=trigger,
                action=action.get("action_type", "click"),
            )
        return page_id

    async def flush_pending(self) -> None:
        self.pending_pages.clear()

    @staticmethod
    def _element_id(page_id: str, index: int, name: str) -> str:
        safe = "".join(
            ch if ch.isalnum() or ch in "_-" else "_" for ch in name
        ).strip("_")[:24]
        return f"{page_id}_e{index:03d}_{safe or 'element'}"

    @staticmethod
    async def _detect_page_once(frame: bytes) -> dict:
        result = await detect_ui_elements(frame, return_page=True)
        return result if isinstance(result, dict) else {"elements": result}

    @staticmethod
    def _decode_frame_to_gray(frame: bytes):
        import cv2
        import numpy as np

        from agents.cv_page_matcher import RES_SIZE

        image = cv2.imdecode(np.frombuffer(frame, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("failed to decode frame")
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, RES_SIZE, interpolation=cv2.INTER_AREA)

    async def _save_screenshot_and_features(
        self,
        page_id: str,
        frame: bytes,
        *,
        is_reference: bool = False,
        source: str = "exploration",
    ) -> None:
        try:
            from agents.cv_page_matcher import CVPageMatcher
            from agents.page_feature_store import PageFeatureStore

            gray = self._decode_frame_to_gray(frame)
            features = {
                "phash": CVPageMatcher._phash_from_gray(gray),
                "dhash": CVPageMatcher._dhash_from_gray(gray),
                "orb_descriptor": CVPageMatcher._compute_orb_from_gray(gray),
            }
            await PageFeatureStore(self.db_session_factory).save(
                page_id=page_id,
                device_id=self.device_id,
                frame=frame,
                features=features,
                is_reference=is_reference,
                source=source,
            )
        except Exception as exc:
            logger.warning(
                "[UOGRecorder] feature persistence failed for %s: %s",
                page_id,
                exc,
            )
            await self._save_screenshot_to_file(page_id, frame)

    async def _save_screenshot_to_file(self, page_id: str, frame: bytes) -> str:
        screenshot_dir = Path(f"data/screenshots/{self.device_id}")
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = screenshot_dir / f"{page_id}_{int(time.time())}.jpg"
        path.write_bytes(frame)
        return str(path)
