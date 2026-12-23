"""RoboTest exploration manager (Yu et al., ICSE 2024 baseline).

This is the **B-Robo** baseline: no LLM, no UOG knowledge, no safety gate.
Pure CV widget detection + PoP-Center exploration strategy. Pattern intentionally
mirrors UITARSTestManager so cancel / DB write / WebSocket notify / ROI remap /
ExecutionBackend dispatch are all identical and the JSONL collector in
scripts/run_experiments.py works without modification.

RoboTest is an **exploration tool, not a task agent** (per 讨论总结.md 2025-05-15).
The ``instruction`` argument is accepted to keep the API parallel to UITARS,
but it is recorded only as a session label — it does NOT influence widget
selection. Only exploration tasks should route through this manager.

Extra session-level metric collected here, beyond the shared LLMTestSession
columns:
    total_movement_distance_mm  — sum of robot-frame Euclidean distance between
                                  consecutive click/swipe centers, using the
                                  same 1mm ≈ 4px convention as
                                  PhysicalBackend.noise_level_mm.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from sqlalchemy import select

from agents.robotest_pop_planner import PoPPlannerConfig, RoboTestPoPPlanner
from agents.robotest_widget_detector import (
    RoboTestWidgetDetector,
    WidgetDetectorConfig,
)
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from managers.todo_list_manager import TodoListManager
from utils.roi_utils import get_frame_with_bbox_roi, map_roi_coordinate_to_original
from utils.websocket_utils import get_frame_from_websocket as _get_raw_frame

logger = logging.getLogger(__name__)

DEBUG_DATA_DIR = Path("tmp/robotest_test_debug")
DEBUG_DATA_DIR.mkdir(parents=True, exist_ok=True)

# Conversion factor matching PhysicalBackend: 1mm ≈ 4 pixels in the 4000x3000
# robot frame (see backend/utils/execution_backend.py noise_level_mm logic).
ROBOT_PX_PER_MM = 4.0


class RoboTestTestManager:
    def __init__(
        self,
        connection_manager: ConnectionManager,
        operation_manager: OperationManager,
        todo_list_manager: TodoListManager,
        db_session_factory,
        detector_config: Optional[WidgetDetectorConfig] = None,
        planner_config: Optional[PoPPlannerConfig] = None,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.todo_list_manager = todo_list_manager
        self.db_session_factory = db_session_factory
        self._cancelled_sessions: set[str] = set()
        self._current_roi_info: Optional[dict] = None
        self._detector_config = detector_config or WidgetDetectorConfig()
        self._planner_config = planner_config or PoPPlannerConfig()
        # Detector is per-manager (shared OCR engine across sessions to amortize
        # the ~5s PaddleOCR warmup); planner is per-session.
        self._detector = RoboTestWidgetDetector(self._detector_config)

    async def _check_cancelled(self, session_id: str) -> bool:
        if session_id in self._cancelled_sessions:
            return True
        session = await self.todo_list_manager.get_session(session_id)
        if session and session.status == "cancelled":
            self._cancelled_sessions.add(session_id)
            return True
        return False

    async def execute_test(
        self,
        instruction: str,
        session_id: str,
        max_steps: int = 50,
        check_black_screen: bool = False,
        chat_session_id: Optional[str] = None,
        enable_knowledge: bool = False,
        enable_safety: bool = False,
        execution_mode: str = "physical",
        noise_level_mm: int = 0,
        task_type: str = "exploration",
        device_id: Optional[str] = None,
    ):
        if enable_knowledge or enable_safety:
            logger.warning(
                "B-Robo received enable_knowledge=%s enable_safety=%s; both will "
                "be IGNORED (RoboTest baseline is CV-only).",
                enable_knowledge,
                enable_safety,
            )
        logger.info(
            "Starting RoboTest exploration: session=%s label=%r max_steps=%d "
            "mode=%s noise=%dmm task_type=%s",
            session_id,
            instruction[:60],
            max_steps,
            execution_mode,
            noise_level_mm,
            task_type,
        )

        planner = RoboTestPoPPlanner(self._planner_config)

        # Per-session screenshot directory. The evaluator (M7) reads frames
        # from these paths to classify pages and compute SC/TC/TRSC.
        session_shot_dir = DEBUG_DATA_DIR / session_id
        session_shot_dir.mkdir(parents=True, exist_ok=True)

        await self._create_session(
            session_id=session_id,
            instruction=instruction or f"[B-Robo exploration:{task_type}]",
        )
        await self.todo_list_manager.update_session_status(
            session_id=session_id, status="running"
        )

        execution_backend = self._create_execution_backend(execution_mode, noise_level_mm)

        total_distance_mm = 0.0
        last_robot_center: Optional[tuple[float, float]] = None
        history: list[dict] = []

        async def finish(final_status: str, reason: Optional[str]):
            await self._finish_session(
                session_id=session_id,
                final_status=final_status,
                reason=reason,
                total_distance_mm=total_distance_mm,
                history_len=len(history),
            )

        try:
            for step in range(1, max_steps + 1):
                logger.info("=" * 50)
                logger.info("RoboTest step %d/%d", step, max_steps)
                logger.info("=" * 50)

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                frame_data = await self._get_latest_frame()
                if frame_data is None:
                    await finish("failure", "无法获取屏幕帧")
                    break

                # Persist the pre-action frame so the evaluator can classify
                # the page that was visible BEFORE this step's click. Filename
                # encodes step number for ordered traversal.
                screenshot_path: Optional[str] = None
                try:
                    shot_file = session_shot_dir / f"step_{step:03d}_pre.jpg"
                    shot_file.write_bytes(frame_data)
                    screenshot_path = str(shot_file)
                except Exception:  # noqa: BLE001
                    logger.exception("failed to persist screenshot for step %d", step)

                if check_black_screen and await self._check_screen_health(frame_data):
                    await finish("failure", "检测到黑屏")
                    break

                # 1) Detect widgets (PaddleOCR + CV).
                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="thinking",
                    data={"message": "RoboTest 正在识别 widget..."},
                )
                try:
                    widgets, screen_size = await asyncio.to_thread(
                        self._detect_widgets, frame_data
                    )
                except Exception as e:  # noqa: BLE001
                    logger.exception("Widget detection failed at step %d", step)
                    await self._handle_error(
                        session_id, step, history, "detector_error", str(e)
                    )
                    continue

                logger.info(
                    "Step %d: detected %d widgets (text=%d, non_text=%d) on %dx%d",
                    step,
                    len(widgets),
                    sum(1 for w in widgets if w.type == "text"),
                    sum(1 for w in widgets if w.type == "non_text"),
                    screen_size[0],
                    screen_size[1],
                )

                # 2) Plan next action via PoP-Center.
                try:
                    action = planner.plan(widgets, screen_size)
                except Exception as e:  # noqa: BLE001
                    logger.exception("Planner failed at step %d", step)
                    await self._handle_error(
                        session_id, step, history, "planner_error", str(e)
                    )
                    continue

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                action_type = action["action_type"]
                logger.info(
                    "Step %d: %s | %s",
                    step,
                    action_type,
                    action.get("action_desc", ""),
                )

                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="parsed",
                    data={
                        "thought": action.get("thought", ""),
                        "action": action.get("action_desc", ""),
                        "action_type": action_type,
                        "widget_count": len(widgets),
                    },
                )

                # 3) ROI coordinate remap (same path as UITARSTestManager).
                if self._current_roi_info and action_type in ("click", "swipe"):
                    coord = action["args"].get("coordinate")
                    if coord and len(coord) >= 2:
                        action["args"]["coordinate"] = self._remap_roi_coordinate(coord)

                # 4) Execute via shared backend.
                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="executing",
                    data={"message": f"executing: {action.get('action_desc', '')}"},
                )
                success, error_msg = await execution_backend.execute(
                    action=action,
                    step_number=step,
                    session_id=session_id,
                    connection_manager=self.connection_manager,
                    operation_manager=self.operation_manager,
                )

                # 5) Movement distance accounting (post-ROI remap, in 1000x1000
                #    schema scaled to robot-frame mm).
                coord_now = action["args"].get("coordinate") if action.get("args") else None
                if action_type in ("click", "swipe") and coord_now and len(coord_now) >= 2:
                    robot_x = float(coord_now[0]) * 4.0  # 1000 -> 4000
                    robot_y = float(coord_now[1]) * 3.0  # 1000 -> 3000
                    if last_robot_center is not None:
                        dx = robot_x - last_robot_center[0]
                        dy = robot_y - last_robot_center[1]
                        total_distance_mm += math.hypot(dx, dy) / ROBOT_PX_PER_MM
                    last_robot_center = (robot_x, robot_y)

                # 6) Persist action.
                await self._save_action(
                    session_id=session_id,
                    step_number=step,
                    action=action,
                    success=success,
                    error_message=error_msg,
                    screenshot_path=screenshot_path,
                )

                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="executed",
                    data={
                        "success": success,
                        "error_message": error_msg,
                        "message": ("✓ " if success else "✗ ") + action.get("action_desc", ""),
                        "total_movement_distance_mm": total_distance_mm,
                    },
                )

                history.append(
                    {
                        "step": step,
                        "action_type": action_type,
                        "description": action.get("action_desc", ""),
                        "success": success,
                    }
                )

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                await asyncio.sleep(1.5 if action_type in ("click", "swipe") else 0.5)

            logger.info(
                "RoboTest session finished: steps=%d distance=%.2fmm",
                len(history),
                total_distance_mm,
            )
            if len(history) >= max_steps:
                # Reaching the explore budget is the **normal** end condition
                # for RoboTest. We mark it as success="success" with reason
                # max_steps_reached so the evaluator treats it as a completed
                # exploration session, not a failure.
                await finish("success", "max_steps_reached")

        except Exception as e:  # noqa: BLE001
            logger.exception("RoboTest test execution failed")
            await finish("failure", f"execute_test exception: {e}")

    def _detect_widgets(self, frame_data: bytes):
        arr = np.frombuffer(frame_data, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("invalid frame bytes (imdecode failed)")
        h, w = img.shape[:2]
        widgets = self._detector.detect(img)
        return widgets, (w, h)

    def _create_execution_backend(self, mode: str, noise_level_mm: int):
        if mode == "oracle":
            from utils.execution_backend import OracleBackend

            return OracleBackend()
        from utils.execution_backend import PhysicalBackend

        return PhysicalBackend(noise_level_mm=noise_level_mm)

    async def _get_latest_frame(self) -> Optional[bytes]:
        if self.connection_manager.latest_frame is None:
            logger.warning("no frame available yet")
            return None
        self._current_roi_info = None
        try:
            from database.models.settings import TestSettings

            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(TestSettings.use_roi_for_ai_test).where(TestSettings.id == 1)
                )
                use_roi = result.scalar_one_or_none()
            if use_roi is False:
                return _get_raw_frame(self.connection_manager.latest_frame)
            roi_bytes, roi_info = await get_frame_with_bbox_roi(
                self.connection_manager.latest_frame
            )
            if roi_bytes:
                if roi_info:
                    self._current_roi_info = roi_info
                return roi_bytes
            return _get_raw_frame(self.connection_manager.latest_frame)
        except Exception:  # noqa: BLE001
            logger.exception("ROI frame fetch failed; falling back to raw frame")
            return _get_raw_frame(self.connection_manager.latest_frame)

    def _remap_roi_coordinate(self, coordinate: list) -> list:
        if self._current_roi_info is None:
            return coordinate
        roi_w, roi_h = self._current_roi_info["roi_size"]
        roi_pixel_x = int(coordinate[0] * roi_w / 1000)
        roi_pixel_y = int(coordinate[1] * roi_h / 1000)
        original_4000, original_3000 = map_roi_coordinate_to_original(
            roi_pixel_x, roi_pixel_y, self._current_roi_info, target_4000_3000=True
        )
        return [original_4000 / 4, original_3000 / 3]

    async def _check_screen_health(self, frame: bytes) -> bool:
        try:
            from agents.screen_agents import error_screen_agent
            from agno.media import Image

            result = await error_screen_agent.arun(images=[Image(content=frame)])
            return str(result.content).strip() == "black"
        except Exception:  # noqa: BLE001
            logger.exception("black-screen check failed")
            return False

    async def _create_session(self, session_id: str, instruction: str):
        from database.models.llm_test import LLMTestSession

        async with self.db_session_factory() as db:
            session = LLMTestSession(
                session_id=session_id,
                user_instruction=instruction,
                status="running",
                created_at=datetime.utcnow(),
                started_at=datetime.utcnow(),
            )
            db.add(session)
            await db.commit()

    async def _save_action(
        self,
        session_id: str,
        step_number: int,
        action: dict,
        success: bool,
        error_message: Optional[str],
        screenshot_path: Optional[str] = None,
    ):
        from database.models.llm_test import LLMTestAction, LLMTestSession

        async with self.db_session_factory() as db:
            action_record = LLMTestAction(
                session_id=session_id,
                step_number=step_number,
                thought=action.get("thought"),
                action_desc=action.get("action_desc"),
                action_type=action["action_type"],
                arguments=action.get("args"),
                component_name=action.get("args", {}).get("component"),
                coordinate=action.get("args", {}).get("coordinate"),
                success=success,
                error_message=error_message,
                screenshot_path=screenshot_path,
                timestamp=datetime.utcnow(),
            )
            db.add(action_record)
            result = await db.execute(
                select(LLMTestSession).where(LLMTestSession.session_id == session_id)
            )
            session = result.scalar_one_or_none()
            if session:
                session.completed_steps = step_number
            await db.commit()

    async def _finish_session(
        self,
        session_id: str,
        final_status: str,
        reason: Optional[str],
        total_distance_mm: float,
        history_len: int,
    ):
        self._cancelled_sessions.discard(session_id)
        from database.models.llm_test import LLMTestSession

        async with self.db_session_factory() as db:
            result = await db.execute(
                select(LLMTestSession).where(LLMTestSession.session_id == session_id)
            )
            session = result.scalar_one_or_none()
            if session:
                session.status = "completed" if final_status == "success" else "failed"
                session.final_status = final_status
                # Pack RoboTest-specific metric into failure_reason as a JSON
                # blob so we don't have to migrate the schema. evaluator parses
                # this back out.
                payload = {
                    "reason": reason,
                    "total_movement_distance_mm": round(total_distance_mm, 2),
                    "history_len": history_len,
                    "baseline": "B-Robo",
                }
                session.failure_reason = json.dumps(payload, ensure_ascii=False)
                session.completed_at = datetime.utcnow()
                await db.commit()

        await self.todo_list_manager.update_session_status(
            session_id=session_id,
            status="completed" if final_status == "success" else "failed",
        )
        logger.info(
            "RoboTest session %s ended: status=%s reason=%s distance=%.2fmm",
            session_id,
            final_status,
            reason,
            total_distance_mm,
        )

    async def _notify_progress(
        self, session_id: str, step_number: int, stage: str, data: dict
    ):
        try:
            notification = {
                "type": "llm_test_progress",
                "data": {
                    "session_id": session_id,
                    "step_number": step_number,
                    "stage": stage,
                    "timestamp": datetime.now().isoformat(),
                    **data,
                },
            }
            payload = json.dumps(notification, ensure_ascii=False)
            for connection in self.connection_manager.active_connections:
                try:
                    await connection.send_text(payload)
                except Exception:  # noqa: BLE001
                    logger.exception("send progress notification failed")
        except Exception:  # noqa: BLE001
            logger.exception("notify_progress failed")

    async def _handle_error(
        self,
        session_id: str,
        step: int,
        history: list,
        error_type: str,
        error_message: str,
    ):
        logger.error("step %d %s: %s", step, error_type, error_message)
        await self._notify_progress(
            session_id=session_id,
            step_number=step,
            stage="error",
            data={"error_type": error_type, "error_message": error_message},
        )


_robotest_test_manager: Optional[RoboTestTestManager] = None


def get_robotest_test_manager() -> Optional[RoboTestTestManager]:
    return _robotest_test_manager


def set_robotest_test_manager(manager: RoboTestTestManager) -> None:
    global _robotest_test_manager
    _robotest_test_manager = manager
