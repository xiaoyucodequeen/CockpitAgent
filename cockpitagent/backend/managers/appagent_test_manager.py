"""Physical, non-intrusive AppAgent external-baseline manager.

Only shared experiment infrastructure is reused: camera transport, ROI crop,
session persistence and ExecutionBackend. UOG, PSE, local context, action
verification and project planners are intentionally absent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Sequence

import cv2
import numpy as np

# Backend production is commonly launched with ``backend`` as the working
# directory. Add the repository root so the auditable top-level baseline copy
# remains importable without moving integration code into the product package.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from baselines.appagent.physical_adapter.documents import DocumentStore
from baselines.appagent.physical_adapter.elements import (
    SemanticVisualElementProvider,
    VisualElementProvider,
)
from baselines.appagent.physical_adapter.explorer import (
    PhysicalAppAgentExplorer,
    PhysicalObservation,
)
from baselines.appagent.physical_adapter.model_adapter import OpenAICompatibleVisionModel
from baselines.appagent.physical_adapter.task_executor import PhysicalAppAgentTaskExecutor

from config import settings
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from managers.todo_list_manager import TodoListManager
from utils.roi_utils import get_frame_with_bbox_roi
from utils.task_timing import TaskRunTiming
from utils.websocket_utils import get_frame_from_websocket

logger = logging.getLogger(__name__)


def resolve_appagent_document_dir(
    *,
    repo_root: Path,
    device_id: str,
    task_type: str,
    requested_source: str = "auto_docs",
) -> tuple[Path, str]:
    if requested_source not in {"auto_docs", "uog_replay_docs"}:
        raise ValueError(
            "appagent_doc_source must be 'auto_docs' or 'uog_replay_docs'"
        )
    active_source = (
        "auto_docs" if str(task_type or "").casefold() == "exploration" else requested_source
    )
    return (
        repo_root / "outputs" / "appagent" / device_id / active_source,
        active_source,
    )


class CameraObservationSource:
    """Produce visual AppAgent observations from fresh external-camera frames."""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        element_provider: VisualElementProvider,
        frame_timeout: float = 8.0,
        stable_frame_count: int = 2,
        stable_diff_threshold: float = 2.0,
        run_timing: TaskRunTiming | None = None,
        step_number_getter: Callable[[], int] | None = None,
    ):
        self.connection_manager = connection_manager
        self.element_provider = element_provider
        self.frame_timeout = frame_timeout
        self.stable_frame_count = max(1, stable_frame_count)
        self.stable_diff_threshold = stable_diff_threshold
        self.run_timing = run_timing
        self.step_number_getter = step_number_getter
        self.last_observation: PhysicalObservation | None = None

    def _timing_step(self, *, after_action: bool = False) -> int | None:
        if not self.step_number_getter:
            return None
        return self.step_number_getter()

    @staticmethod
    def _preview(frame_message: str) -> np.ndarray:
        raw = get_frame_from_websocket(frame_message)
        if raw is None:
            raise ValueError("invalid camera frame message")
        array = np.frombuffer(raw, np.uint8)
        image = cv2.imdecode(array, cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise ValueError("invalid camera frame")
        return cv2.resize(image, (160, 120), interpolation=cv2.INTER_AREA)

    async def _select_frame(self, after_frame_seq: int | None) -> tuple[int, str]:
        wait_started = time.perf_counter()

        def record_wait() -> None:
            if self.run_timing is not None and after_frame_seq is not None:
                self.run_timing.record_module(
                    "post_action_stability_wait",
                    (time.perf_counter() - wait_started) * 1000,
                    step_number=self._timing_step(after_action=True),
                )

        deadline = time.monotonic() + self.frame_timeout
        previous: np.ndarray | None = None
        stable_count = 0
        last_seen_seq = -1
        newest: tuple[int, str] | None = None

        while time.monotonic() < deadline:
            seq, frame = self.connection_manager.get_latest_frame_snapshot()
            fresh = after_frame_seq is None or seq > after_frame_seq
            if frame and fresh and seq != last_seen_seq:
                newest = (seq, frame)
                if after_frame_seq is None or self.stable_frame_count == 1:
                    record_wait()
                    return newest
                preview = self._preview(frame)
                if previous is not None:
                    diff = float(np.mean(cv2.absdiff(preview, previous)))
                    stable_count = stable_count + 1 if diff <= self.stable_diff_threshold else 1
                    if stable_count >= self.stable_frame_count:
                        record_wait()
                        return newest
                else:
                    stable_count = 1
                previous = preview
                last_seen_seq = seq
            await asyncio.sleep(0.05)

        # A dynamic UI may never become pixel-still. It is still essential that
        # the returned frame is newer than the click, so use the newest fresh
        # frame rather than silently falling back to the stale pre-action frame.
        if newest is not None:
            logger.warning("AppAgent frame did not stabilize before timeout; using newest fresh frame")
            record_wait()
            return newest
        record_wait()
        raise TimeoutError("no camera frame newer than the AppAgent action")

    async def capture(self, after_frame_seq: int | None = None) -> PhysicalObservation:
        """Capture and decode a frame without running element detection."""
        seq, frame_message = await self._select_frame(after_frame_seq)
        decode_started = time.perf_counter()
        roi_bytes, roi_info = await get_frame_with_bbox_roi(frame_message)
        if not roi_bytes:
            roi_bytes = get_frame_from_websocket(frame_message)
            roi_info = None
        array = np.frombuffer(roi_bytes, np.uint8)
        image = cv2.imdecode(array, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("could not decode AppAgent ROI frame")
        if self.run_timing is not None:
            self.run_timing.record_module(
                "frame_decode_roi",
                (time.perf_counter() - decode_started) * 1000,
                step_number=self._timing_step(after_action=after_frame_seq is not None),
            )
        observation = PhysicalObservation(image, [], roi_info, seq)
        self.last_observation = observation
        return observation

    async def observe(self, after_frame_seq: int | None = None) -> PhysicalObservation:
        captured = await self.capture(after_frame_seq)
        detection_started = time.perf_counter()
        if hasattr(self.element_provider, "detect_async"):
            elements = await self.element_provider.detect_async(captured.image)
        else:
            elements = await asyncio.to_thread(self.element_provider.detect, captured.image)
        observation = PhysicalObservation(
            captured.image,
            elements,
            captured.roi_info,
            captured.frame_seq,
        )
        self.last_observation = observation
        if self.run_timing is not None:
            self.run_timing.record_module(
                "element_detection",
                (time.perf_counter() - detection_started) * 1000,
                step_number=self._timing_step(after_action=after_frame_seq is not None),
            )
        return observation


class _TimedVisionModel:
    """Attach AppAgent model calls to the shared RQ2 run without changing prompts."""

    def __init__(
        self,
        inner: OpenAICompatibleVisionModel,
        run_timing: TaskRunTiming | None,
        role: str,
        module_name: str,
        step_number_getter: Callable[[], int],
    ):
        self.inner = inner
        self.run_timing = run_timing
        self.role = role
        self.module_name = module_name
        self.step_number_getter = step_number_getter

    async def respond(self, prompt: str, images: Sequence[np.ndarray]) -> str:
        started = time.perf_counter()
        try:
            return await self.inner.respond(prompt, images)
        finally:
            if self.run_timing is not None:
                step_number = self.step_number_getter()
                duration_ms = (time.perf_counter() - started) * 1000
                self.run_timing.count_model_call(self.role, step_number)
                parent_span_id = self.run_timing.record_module(
                    self.module_name,
                    duration_ms,
                    step_number=step_number,
                    parent_module=("element_detection" if self.role == "perception" else None),
                    metadata={"model_role": self.role},
                )
                if self.role == "appagent_action":
                    self.run_timing.record_module(
                        "action_model_api",
                        duration_ms,
                        step_number=step_number,
                        parent_span_id=parent_span_id,
                        parent_module=self.module_name,
                        metadata={"model_role": self.role},
                    )

    async def close(self) -> None:
        await self.inner.close()


class AppAgentTestManager:
    """Bridge the AppAgent exploration loop into shared experiment services."""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        operation_manager: OperationManager,
        todo_list_manager: TodoListManager,
        db_session_factory,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.todo_list_manager = todo_list_manager
        self.db_session_factory = db_session_factory
        self._cancelled_sessions: set[str] = set()

    async def _check_cancelled(self, session_id: str) -> bool:
        if session_id in self._cancelled_sessions:
            return True
        session = await self.todo_list_manager.get_session(session_id)
        if session and session.status == "cancelled":
            self._cancelled_sessions.add(session_id)
            return True
        return False

    def cancel_session(self, session_id: str) -> None:
        """Make cancellation visible to the AppAgent loop immediately."""
        self._cancelled_sessions.add(session_id)

    async def _create_session(self, session_id: str, instruction: str) -> None:
        from database.models.llm_test import LLMTestSession

        async with self.db_session_factory() as db:
            db.add(
                LLMTestSession(
                    session_id=session_id,
                    user_instruction=instruction,
                    status="running",
                    created_at=datetime.utcnow(),
                    started_at=datetime.utcnow(),
                )
            )
            await db.commit()

    async def _save_action(
        self,
        session_id: str,
        step_number: int,
        action: dict,
        success: bool,
        error_message: str | None,
        screenshot_path: str | None,
    ) -> None:
        from database.models.llm_test import LLMTestAction, LLMTestSession
        from sqlalchemy import select

        async with self.db_session_factory() as db:
            db.add(
                LLMTestAction(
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
            )
            result = await db.execute(
                select(LLMTestSession).where(LLMTestSession.session_id == session_id)
            )
            session = result.scalar_one_or_none()
            if session:
                session.completed_steps = step_number
            await db.commit()

    async def _notify_progress(
        self, session_id: str, step_number: int, stage: str, data: dict
    ) -> None:
        payload = json.dumps(
            {
                "type": "llm_test_progress",
                "data": {
                    "session_id": session_id,
                    "step_number": step_number,
                    "stage": stage,
                    "timestamp": datetime.now().isoformat(),
                    **data,
                },
            },
            ensure_ascii=False,
        )
        for connection in list(self.connection_manager.active_connections):
            try:
                await connection.send_text(payload)
            except Exception:  # noqa: BLE001
                logger.exception("failed to send AppAgent progress notification")

    @staticmethod
    def _create_execution_backend(mode: str, noise_level_mm: int):
        if mode == "oracle":
            from utils.execution_backend import OracleBackend

            return OracleBackend()
        from utils.execution_backend import PhysicalBackend

        return PhysicalBackend(noise_level_mm=noise_level_mm)

    async def execute_test(
        self,
        instruction: str,
        session_id: str,
        max_steps: int = 10,
        check_black_screen: bool = False,
        chat_session_id: Optional[str] = None,
        enable_knowledge: bool = False,
        enable_safety: bool = False,
        execution_mode: str = "physical",
        noise_level_mm: int = 0,
        task_type: str = "exploration",
        device_id: Optional[str] = None,
        appagent_doc_source: str = "auto_docs",
        run_timing: TaskRunTiming | None = None,
        **_ignored,
    ):
        if enable_knowledge or enable_safety:
            logger.warning(
                "AppAgent ignores project knowledge/safety flags; only shared hardware ROI constraints remain"
            )
        device_key = device_id or "default"
        run_dir = REPO_ROOT / "outputs" / "appagent_runs" / session_id
        is_exploration = task_type.casefold() == "exploration"
        docs_dir, active_doc_source = resolve_appagent_document_dir(
            repo_root=REPO_ROOT,
            device_id=device_key,
            task_type=task_type,
            requested_source=appagent_doc_source,
        )
        logger.info(
            "AppAgent mode=%s document_source=%s directory=%s",
            task_type,
            active_doc_source,
            docs_dir,
        )

        await self._create_session(session_id, instruction)
        await self.todo_list_manager.update_session_status(session_id=session_id, status="running")
        if execution_mode == "oracle":
            backend = self._create_execution_backend(execution_mode, noise_level_mm)
        else:
            from utils.execution_backend import PhysicalBackend
            from utils.roi_utils import get_screen_bbox_from_db

            backend = PhysicalBackend(
                noise_level_mm=noise_level_mm,
                roi_bbox=await get_screen_bbox_from_db(),
            )
        action_number = 0
        timing_state = {"step_number": 1}

        def current_timing_step() -> int:
            return timing_state["step_number"]

        def record_appagent_module(module_name: str, duration_ms: float, step_number: int) -> None:
            timing_state["step_number"] = step_number
            if run_timing is not None:
                run_timing.record_module(
                    module_name,
                    duration_ms,
                    step_number=step_number,
                    metadata={"baseline": "AppAgent"},
                )

        raw_model = OpenAICompatibleVisionModel(
            settings.APPAGENT_BASE_URL,
            settings.APPAGENT_MODEL_ID,
            settings.APPAGENT_API_KEY,
            max_tokens=settings.APPAGENT_MAX_TOKENS,
            temperature=settings.APPAGENT_TEMPERATURE,
            timeout_seconds=settings.APPAGENT_MODEL_TIMEOUT,
        )
        raw_perception_model = OpenAICompatibleVisionModel(
            settings.APPAGENT_BASE_URL,
            settings.APPAGENT_MODEL_ID,
            settings.APPAGENT_API_KEY,
            max_tokens=settings.APPAGENT_PERCEPTION_MAX_TOKENS,
            temperature=0.0,
            timeout_seconds=settings.APPAGENT_MODEL_TIMEOUT,
            thinking_type=settings.APPAGENT_PERCEPTION_THINKING,
        )
        model = _TimedVisionModel(
            raw_model,
            run_timing,
            role="appagent_action",
            module_name="action_model_predict",
            step_number_getter=current_timing_step,
        )
        perception_model = _TimedVisionModel(
            raw_perception_model,
            run_timing,
            role="appagent_perception",
            module_name="element_detection_api",
            step_number_getter=current_timing_step,
        )
        element_provider = SemanticVisualElementProvider(perception_model.respond)
        source = CameraObservationSource(
            self.connection_manager,
            element_provider,
            frame_timeout=settings.APPAGENT_FRAME_TIMEOUT,
            stable_frame_count=settings.APPAGENT_STABLE_FRAME_COUNT,
            stable_diff_threshold=settings.APPAGENT_STABLE_DIFF_THRESHOLD,
            run_timing=run_timing,
            step_number_getter=current_timing_step,
        )

        async def execute_click(action: dict):
            nonlocal action_number
            action_number += 1
            notify_started = time.perf_counter()
            await self._notify_progress(
                session_id,
                action_number,
                "executing",
                {
                    "baseline": "AppAgent",
                    "thought": action.get("thought", ""),
                    "action": action.get("action_desc", ""),
                    "action_type": "click",
                },
            )
            if run_timing is not None:
                run_timing.record_module(
                    "notify_progress",
                    (time.perf_counter() - notify_started) * 1000,
                    step_number=current_timing_step(),
                )
            execution_started = time.perf_counter()
            try:
                success, error = await backend.execute(
                    action=action,
                    step_number=action_number,
                    session_id=session_id,
                    connection_manager=self.connection_manager,
                    operation_manager=self.operation_manager,
                )
            finally:
                if run_timing is not None:
                    run_timing.record_module(
                        "physical_action",
                        (time.perf_counter() - execution_started) * 1000,
                        step_number=current_timing_step(),
                    )
                    run_timing.count_action("click", current_timing_step())
            screenshot = run_dir / f"{action_number}_before.png"
            save_started = time.perf_counter()
            await self._save_action(
                session_id,
                action_number,
                action,
                success,
                error,
                str(screenshot) if screenshot.exists() else None,
            )
            if run_timing is not None:
                run_timing.record_module(
                    "save_action",
                    (time.perf_counter() - save_started) * 1000,
                    step_number=current_timing_step(),
                )
            return success, error

        async def execute_visible_back() -> bool:
            observation = source.last_observation
            # The ordinary post-click reflection capture intentionally has no
            # element list. Detect once only when BACK actually needs a visible
            # target; this is necessary localization, not routine re-detection.
            if observation is None or not observation.elements:
                observation = await source.observe()
            matches = [
                element
                for element in observation.elements
                if element.text.strip().casefold() in {"返回", "back"}
            ]
            if not matches:
                return False
            element = min(matches, key=lambda candidate: candidate.center[0])
            height, width = observation.image.shape[:2]
            from baselines.appagent.physical_adapter.actions import element_center_to_backend_coordinate

            coordinate = element_center_to_backend_coordinate(
                element, (width, height), observation.roi_info
            )
            success, _ = await execute_click(
                {
                    "action_type": "click",
                    "args": {"coordinate": coordinate, "component": element.text},
                    "thought": "AppAgent reflection requested BACK",
                    "action_desc": "tap visible back element",
                }
            )
            if success:
                await source.capture(after_frame_seq=observation.frame_seq)
            return success

        document_store = DocumentStore(docs_dir)
        if is_exploration:
            runner = PhysicalAppAgentExplorer(
                source,
                model,
                execute_click,
                document_store,
                run_dir,
                max_rounds=max_steps,
                back_executor=execute_visible_back,
                cancel_check=lambda: self._check_cancelled(session_id),
            )
        else:
            # Deployment is read-only with respect to AppAgent documentation.
            runner = PhysicalAppAgentTaskExecutor(
                source,
                model,
                execute_click,
                document_store,
                run_dir,
                max_rounds=max_steps,
                cancel_check=lambda: self._check_cancelled(session_id),
                timing_callback=record_appagent_module,
            )
        if run_timing is not None:
            run_timing.bind(session_id=session_id, instruction=instruction)
            run_timing.set_initialization_complete()
        try:
            result = await runner.run(instruction)
            success_statuses = {"finished", "max_rounds"} if is_exploration else {"finished"}
            if result.status in success_statuses:
                final_status = "success"
            elif result.status == "cancelled":
                final_status = "cancelled"
            else:
                final_status = "failure"
            await self._finish_appagent_session(
                session_id,
                final_status,
                result.status,
                action_number,
                getattr(result, "documents_generated", 0),
            )
            if run_timing is not None:
                final_step = max(1, int(getattr(result, "rounds", 0) or 1))
                run_timing.update_step(
                    final_step,
                    action_type=("terminate" if result.status == "finished" else result.status),
                    done_proposed=result.status == "finished",
                    done_accepted=True if result.status == "finished" else None,
                    error_type=(None if final_status == "success" else result.status),
                )
                run_timing.stage_terminal(
                    "success" if final_status == "success" else "failure",
                    result.status,
                    run_outcome=("cancelled" if final_status == "cancelled" else None),
                    extra={
                        "appagent_rounds": result.rounds,
                        "documents_generated": getattr(result, "documents_generated", 0),
                    },
                )
            return result
        except asyncio.CancelledError:
            user_cancelled = await self._check_cancelled(session_id)
            reason = "cancelled" if user_cancelled else "任务超时或执行被取消"
            final_status = "cancelled" if user_cancelled else "failure"
            logger.info("AppAgent task cancelled: session=%s user=%s", session_id, user_cancelled)
            await self._finish_appagent_session(
                session_id, final_status, reason, action_number, 0
            )
            if run_timing is not None:
                run_timing.stage_terminal(
                    "failure",
                    reason,
                    run_outcome=("cancelled" if user_cancelled else None),
                )
            raise
        except Exception as exc:
            if await self._check_cancelled(session_id):
                logger.info("AppAgent session %s stopped after in-flight work returned", session_id)
                await self._finish_appagent_session(
                    session_id, "cancelled", "cancelled", action_number, 0
                )
                if run_timing is not None:
                    run_timing.stage_terminal(
                        "failure", "cancelled", run_outcome="cancelled"
                    )
                raise
            logger.exception("AppAgent physical exploration failed")
            await self._finish_appagent_session(
                session_id, "failure", f"exception: {exc}", action_number, 0
            )
            if run_timing is not None:
                run_timing.stage_terminal("failure", f"exception: {exc}")
            raise
        finally:
            await model.close()
            if perception_model is not None:
                await perception_model.close()

    async def _finish_appagent_session(
        self,
        session_id: str,
        final_status: str,
        reason: str,
        action_count: int,
        documents_generated: int,
    ) -> None:
        from database.models.llm_test import LLMTestSession
        from sqlalchemy import select

        self._cancelled_sessions.discard(session_id)
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(LLMTestSession).where(LLMTestSession.session_id == session_id)
            )
            session = result.scalar_one_or_none()
            if session:
                session.status = (
                    "completed" if final_status == "success" else
                    "cancelled" if final_status == "cancelled" else
                    "failed"
                )
                session.final_status = "success" if final_status == "success" else "failure"
                session.failure_reason = json.dumps(
                    {
                        "reason": reason,
                        "action_count": action_count,
                        "documents_generated": documents_generated,
                        "baseline": "AppAgent",
                        "agent_finish_only": reason == "finished",
                    },
                    ensure_ascii=False,
                )
                session.completed_at = datetime.utcnow()
                await db.commit()
        await self.todo_list_manager.update_session_status(
            session_id=session_id,
            status=(
                "completed" if final_status == "success" else
                "cancelled" if final_status == "cancelled" else
                "failed"
            ),
        )
        terminal_stage = (
            "completed" if final_status == "success" else
            "cancelled" if final_status == "cancelled" else
            "error"
        )
        terminal_data = {
            "baseline": "AppAgent",
            "result_status": reason,
            "action_count": action_count,
            "documents_generated": documents_generated,
        }
        if terminal_stage == "completed":
            terminal_data["message"] = "AppAgent 任务完成"
        elif terminal_stage == "error":
            terminal_data["error_message"] = reason
        else:
            terminal_data["message"] = "AppAgent 任务已停止"
        await self._notify_progress(
            session_id,
            max(1, action_count + 1),
            terminal_stage,
            terminal_data,
        )


_appagent_test_manager: Optional[AppAgentTestManager] = None


def get_appagent_test_manager() -> Optional[AppAgentTestManager]:
    return _appagent_test_manager


def set_appagent_test_manager(manager: AppAgentTestManager) -> None:
    global _appagent_test_manager
    _appagent_test_manager = manager
