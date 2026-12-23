"""Human-confirmed one-click UOG capture workflow for the AI test page."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select

from agents.safety_gate import HierarchicalSafetyGate
from agents.ui_element_detector import detect_ui_elements
from agents.uitars_worker import (
    get_uitars_worker,
    get_uitars_worker_factory,
)
from agents.uog_recorder import UOGRecorder
from database.models.knowledge import (
    KnowledgeElement,
    KnowledgePage,
    KnowledgeTransition,
)

logger = logging.getLogger(__name__)


class UOGCaptureError(RuntimeError):
    """A user-visible capture failure."""


class UOGCaptureConflict(UOGCaptureError):
    """The chat session already has an unresolved capture."""


class UOGCaptureManager:
    """Execute one grounded click, then wait for explicit graph confirmation."""

    TTL_SECONDS = 30 * 60
    POST_CLICK_DELAY_SECONDS = 1.5
    STABILITY_DELAY_SECONDS = 0.45
    VALID_MODELS = {
        "quantized",
        "doubao",
        "distilled-c",
        "uitars-2b-click-done",
    }
    ACTIVE_STATUSES = {"running", "review_required", "confirming"}

    def __init__(
        self,
        *,
        connection_manager,
        operation_manager,
        db_session_factory,
        robot_lock_manager,
        uitars_test_manager,
        page_state_estimator,
        device_id: str = "default",
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.db_session_factory = db_session_factory
        self.robot_lock_manager = robot_lock_manager
        self.uitars_test_manager = uitars_test_manager
        self.page_state_estimator = page_state_estimator
        self.device_id = device_id
        self.recorder = UOGRecorder(db_session_factory, device_id=device_id)
        self._captures: dict[str, dict] = {}
        self._capture_by_chat: dict[str, str] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._confirm_lock = asyncio.Lock()
        self._target_analysis_lock = asyncio.Lock()

    async def start_capture(
        self,
        *,
        instruction: str,
        chat_session_id: str,
        model_size: str = "distilled-c",
        enable_safety: bool = True,
        execution_mode: str = "physical",
        noise_level_mm: int = 0,
        device_id: str = "default",
    ) -> dict:
        await self._cleanup_expired()
        instruction = str(instruction or "").strip()
        chat_session_id = str(chat_session_id or "").strip()
        model_size = str(model_size or "distilled-c").lower().replace("_", "-")
        execution_mode = str(execution_mode or "physical").lower()

        if not instruction:
            raise ValueError("请输入一次明确点击，例如：点击能源管理")
        if not chat_session_id:
            raise ValueError("chat_session_id 不能为空")
        if model_size not in self.VALID_MODELS:
            raise ValueError(
                f"不支持的点击模型: {model_size}；"
                f"请选择 {', '.join(sorted(self.VALID_MODELS))}"
            )
        if execution_mode not in {"physical", "oracle"}:
            raise ValueError("execution_mode 仅支持 physical 或 oracle")
        if self.page_state_estimator is None:
            raise UOGCaptureError("CV-PSE 未初始化，无法进行 UOG 单步采集")
        if execution_mode == "physical":
            if not getattr(self.connection_manager, "agent_connections", []):
                raise UOGCaptureError(
                    "Agent 未连接，无法获取摄像头画面或控制机械臂"
                )
            is_robot_ready = getattr(
                self.connection_manager, "is_robot_ready", None
            )
            if callable(is_robot_ready) and not is_robot_ready():
                status = getattr(
                    self.connection_manager, "latest_robot_status", None
                )
                mode = (status or {}).get("mode_name") or (status or {}).get(
                    "mode"
                )
                raise UOGCaptureError(
                    f"机械臂未就绪（当前状态: {mode or '未知'}）"
                )

        active_id = self._capture_by_chat.get(chat_session_id)
        if active_id:
            active = self._captures.get(active_id)
            if active and active.get("status") in self.ACTIVE_STATUSES:
                raise UOGCaptureConflict(
                    f"当前会话仍有未处理采集记录: {active_id}"
                )

        capture_id = f"uog_capture_{uuid.uuid4().hex}"
        acquired = await self.robot_lock_manager.acquire_lock(
            "uog_capture",
            {
                "task_id": capture_id,
                "chat_session_id": chat_session_id,
                "instruction": instruction,
            },
        )
        if not acquired:
            lock = self.robot_lock_manager.get_lock_status()
            holder = lock.get("lock_holder") or "其他任务"
            raise UOGCaptureConflict(f"机器人正被占用（{holder}），请稍后再试")

        now = datetime.now(timezone.utc)
        record = {
            "capture_id": capture_id,
            "chat_session_id": chat_session_id,
            "instruction": instruction,
            "model_size": model_size,
            "enable_safety": bool(enable_safety),
            "execution_mode": execution_mode,
            "noise_level_mm": max(0, int(noise_level_mm or 0)),
            "device_id": device_id or self.device_id,
            "status": "running",
            "stage": "source_page",
            "stage_message": "正在获取点击前截图并识别来源页",
            "created_at": now,
            "updated_at": now,
            "expires_at": None,
            "before_image": None,
            "after_image": None,
            "source": None,
            "target": None,
            "model_action": None,
            "trigger_name": self._trigger_name_from_instruction(instruction),
            "existing_transition": False,
            "target_conflict": False,
            "conflict_targets": [],
            "target_analysis_status": None,
            "target_analysis_error": None,
            "result": None,
            "error": None,
        }
        self._captures[capture_id] = record
        self._capture_by_chat[chat_session_id] = capture_id
        task = asyncio.create_task(self._run_capture(record))
        self._tasks[capture_id] = task
        task.add_done_callback(lambda _task: self._tasks.pop(capture_id, None))
        return self._serialize(record)

    async def get_capture(self, capture_id: str) -> dict:
        await self._cleanup_expired()
        record = self._require_capture(capture_id)
        return self._serialize(record)

    async def get_image(self, capture_id: str, kind: str) -> bytes:
        await self._cleanup_expired()
        record = self._require_capture(capture_id)
        if kind not in {"before", "after"}:
            raise ValueError("图片类型仅支持 before 或 after")
        frame = record.get(f"{kind}_image")
        if not frame:
            raise UOGCaptureError(f"{kind} 截图尚未生成或已清理")
        return frame

    async def analyze_target_as_new_page(self, capture_id: str) -> dict:
        """Force Doubao to analyze the saved post-click frame as a new page."""
        async with self._target_analysis_lock:
            await self._cleanup_expired()
            record = self._require_capture(capture_id)
            if record.get("status") != "review_required":
                raise UOGCaptureConflict(
                    f"当前记录状态为 {record.get('status')}，不能分析目标页面"
                )

            frame = record.get("after_image")
            if not frame:
                raise UOGCaptureError("点击后截图已丢失，请重新采集")

            target = record.get("target") or {}
            if target.get("force_analyzed") and target.get("doubao") is not None:
                return self._serialize(record)

            original_page_id = target.get("pse_page_id") or target.get("page_id")
            original_page_name = (
                target.get("pse_page_name") or target.get("page_name")
            )
            record["target_analysis_status"] = "analyzing"
            record["target_analysis_error"] = None
            record["updated_at"] = datetime.now(timezone.utc)

            try:
                suggestion = await self._suggest_unknown_page(frame)
                if not isinstance(suggestion, dict):
                    suggestion = {
                        "page_name": "",
                        "elements": list(suggestion or []),
                    }
                suggestion["page_name"] = str(
                    suggestion.get("page_name") or ""
                ).strip()
                elements = suggestion.get("elements")
                suggestion["elements"] = (
                    elements if isinstance(elements, list) else []
                )

                target.update(
                    {
                        "pse_page_id": original_page_id,
                        "pse_page_name": original_page_name,
                        "page_id": None,
                        "page_name": None,
                        "confidence": 0.0,
                        "is_unknown": True,
                        "suggested_name": suggestion["page_name"],
                        "doubao": suggestion,
                        "force_analyzed": True,
                    }
                )
                record["target"] = target
                record["target_analysis_status"] = "completed"
                record["existing_transition"] = False
                record["target_conflict"] = False
                record["conflict_targets"] = []
                record["updated_at"] = datetime.now(timezone.utc)
                record["expires_at"] = record["updated_at"] + timedelta(
                    seconds=self.TTL_SECONDS
                )
                return self._serialize(record)
            except Exception as exc:
                record["target_analysis_status"] = "failed"
                record["target_analysis_error"] = str(exc)
                record["updated_at"] = datetime.now(timezone.utc)
                raise UOGCaptureError(
                    f"豆包分析目标页面失败: {exc}"
                ) from exc

    async def discard_capture(self, capture_id: str) -> dict:
        record = self._require_capture(capture_id)
        if record.get("status") == "running":
            raise UOGCaptureConflict("采集仍在执行，暂时不能放弃")
        if record.get("status") == "confirmed":
            return self._serialize(record)
        record["status"] = "discarded"
        record["stage"] = "discarded"
        record["stage_message"] = "本次采集已放弃，未写入 UOG"
        record["before_image"] = None
        record["after_image"] = None
        record["updated_at"] = datetime.now(timezone.utc)
        record["expires_at"] = None
        self._release_chat_slot(record)
        return self._serialize(record)

    async def confirm_capture(
        self,
        capture_id: str,
        *,
        source: dict,
        target: dict,
        trigger_name: Optional[str] = None,
    ) -> dict:
        async with self._confirm_lock:
            await self._cleanup_expired()
            record = self._require_capture(capture_id)
            if record.get("status") == "confirmed":
                return self._serialize(record)
            if record.get("status") != "review_required":
                raise UOGCaptureConflict(
                    f"当前记录状态为 {record.get('status')}，不能确认"
                )
            if record.get("target_analysis_status") == "analyzing":
                raise UOGCaptureConflict("豆包正在分析目标页面，请稍后再确认")
            if not record.get("before_image") or not record.get("after_image"):
                raise UOGCaptureError("待确认截图已丢失，请重新采集")

            await self._validate_page_selections(source, target)
            record["status"] = "confirming"
            record["stage"] = "confirming"
            record["stage_message"] = "正在保存页面与跳转关系"
            record["updated_at"] = datetime.now(timezone.utc)
            try:
                source_page = await self._resolve_page(
                    selection=source,
                    frame=record["before_image"],
                    detected=(record.get("source") or {}).get("doubao"),
                )
                if self._same_new_page_selection(source, target):
                    await self.recorder.append_reference_screenshot(
                        source_page["page_id"],
                        record["after_image"],
                    )
                    target_page = {**source_page, "created": False}
                else:
                    target_page = await self._resolve_page(
                        selection=target,
                        frame=record["after_image"],
                        detected=(record.get("target") or {}).get("doubao"),
                        preferred_existing=source_page,
                    )

                selected_trigger_name = (
                    str(trigger_name or "").strip()
                    or record.get("trigger_name")
                    or "人工确认点击"
                )
                trigger = await self._resolve_trigger_element(
                    source_page_id=source_page["page_id"],
                    coordinate=record["model_action"]["coordinate"],
                    instruction=record["instruction"],
                    trigger_name=selected_trigger_name,
                    create=True,
                )

                edge_created = False
                transition_saved = False
                if source_page["page_id"] != target_page["page_id"]:
                    edge_created = await self.recorder.record_transition(
                        source_page_id=source_page["page_id"],
                        target_page_id=target_page["page_id"],
                        trigger_element_id=trigger["element_id"],
                        action="click",
                        session_id=capture_id,
                        evidence_source="ai_test_uog_capture",
                    )
                    transition_saved = True

                await self._refresh_uog_runtime()
                result = {
                    "source_page": source_page,
                    "target_page": target_page,
                    "trigger_element": trigger,
                    "transition_saved": transition_saved,
                    "edge_created": edge_created,
                    "same_page": (
                        source_page["page_id"] == target_page["page_id"]
                    ),
                }
                record["result"] = result
                record["status"] = "confirmed"
                record["stage"] = "confirmed"
                record["stage_message"] = (
                    "页面截图已保存；前后同页，不写入跳转边"
                    if result["same_page"]
                    else (
                        "已新增 UOG 跳转关系"
                        if edge_created
                        else "已有跳转已增加一次人工确认证据"
                    )
                )
                record["expires_at"] = None
                record["updated_at"] = datetime.now(timezone.utc)
                self._release_chat_slot(record)
                return self._serialize(record)
            except Exception:
                record["status"] = "review_required"
                record["stage"] = "review_required"
                record["stage_message"] = "保存失败，可修正后重试确认"
                record["updated_at"] = datetime.now(timezone.utc)
                raise

    async def _run_capture(self, record: dict) -> None:
        capture_id = record["capture_id"]
        model_size = record["model_size"]
        try:
            await self.recorder.init()
            await self._progress(
                capture_id, 1, "thinking", "正在识别点击前的来源页面"
            )
            before = await self.uitars_test_manager._get_latest_frame()
            if not before:
                raise UOGCaptureError("没有可用的屏幕帧，请检查 Agent 摄像头连接")
            record["before_image"] = before
            source = await self._estimate_page(before, reset=True)
            record["source"] = source
            self._set_stage(record, "model_locating", "来源页识别完成，2B 正在定位点击坐标")

            await self._progress(
                capture_id,
                2,
                "thinking",
                f"来源页：{source.get('page_name') or '未知'}；模型正在定位",
            )
            worker = get_uitars_worker(
                session_id=capture_id,
                use_distilled=model_size == "distilled-c",
                model_size=model_size,
            )
            try:
                worker_frame = self.uitars_test_manager._resize_frame_for_worker(
                    before
                )
                output = await worker.locate(
                    frame=worker_frame,
                    action_description=record["instruction"],
                    history=[],
                )
            except Exception as exc:
                raise UOGCaptureError(f"点击模型调用失败: {exc}") from exc
            finally:
                get_uitars_worker_factory().release_worker(
                    capture_id,
                    use_distilled=model_size == "distilled-c",
                    model_size=model_size,
                )

            if output.action_type != "click":
                raw = str(output.raw_response or output.action_desc or "")[:300]
                raise UOGCaptureError(
                    f"点击模型必须返回 click，本次返回 {output.action_type}"
                    + (f"：{raw}" if raw else "")
                )
            coordinate = (output.args or {}).get("coordinate")
            if (
                not isinstance(coordinate, (list, tuple))
                or len(coordinate) < 2
            ):
                raise UOGCaptureError("点击模型返回了 click，但没有有效 coordinate")
            normalized_coordinate = [
                max(0.0, min(1000.0, float(coordinate[0]))),
                max(0.0, min(1000.0, float(coordinate[1]))),
            ]
            record["model_action"] = {
                "action_type": "click",
                "coordinate": normalized_coordinate,
                "component": str(
                    (output.args or {}).get("component")
                    or record["trigger_name"]
                    or "UI element"
                ),
                "thought": output.thought,
                "action_desc": output.action_desc,
                "raw_response": output.raw_response,
            }
            record["trigger_name"] = (
                record["model_action"]["component"] or record["trigger_name"]
            )
            await self._progress(
                capture_id,
                2,
                "parsed",
                (
                    f"模型返回 click({normalized_coordinate[0]:.0f}, "
                    f"{normalized_coordinate[1]:.0f})"
                ),
                coordinate=normalized_coordinate,
                action="click",
                thought=output.thought,
            )

            normalized_action = {
                "action_type": "click",
                "args": {
                    "coordinate": list(normalized_coordinate),
                    "component": record["trigger_name"],
                },
                "thought": output.thought,
                "action_desc": output.action_desc,
            }
            if record["enable_safety"]:
                safety = HierarchicalSafetyGate(task_type="atomic")
                check = safety.check(
                    normalized_action,
                    step_number=1,
                    frame=before,
                )
                if check.blocked:
                    raise UOGCaptureError(f"安全校验拦截: {check.reason}")

            # Coordinate remapping must happen before another frame refreshes
            # UITARSTestManager._current_roi_info.
            execution_coordinate = (
                self.uitars_test_manager._remap_roi_coordinate(
                    list(normalized_coordinate)
                )
            )
            execution_action = {
                **normalized_action,
                "args": {
                    **normalized_action["args"],
                    "coordinate": execution_coordinate,
                },
            }
            self._set_stage(record, "clicking", "正在执行唯一一次点击")
            await self._progress(
                capture_id, 3, "executing", "机械臂正在执行唯一一次点击"
            )
            execution_backend = self.uitars_test_manager._create_execution_backend(
                record["execution_mode"],
                record["noise_level_mm"],
            )
            success, error_message = await execution_backend.execute(
                execution_action,
                step_number=1,
                session_id=capture_id,
                connection_manager=self.connection_manager,
                operation_manager=self.operation_manager,
            )
            if not success:
                raise UOGCaptureError(
                    f"点击执行失败: {error_message or '机械臂未确认成功'}"
                )

            self._set_stage(record, "target_page", "点击完成，正在等待页面稳定")
            await self._progress(
                capture_id, 3, "executed", "点击执行成功，等待页面动画结束"
            )
            await asyncio.sleep(self.POST_CLICK_DELAY_SECONDS)
            after_first = await self.uitars_test_manager._get_latest_frame()
            if not after_first:
                raise UOGCaptureError("点击后未获取到屏幕帧")
            await asyncio.sleep(self.STABILITY_DELAY_SECONDS)
            after_second = await self.uitars_test_manager._get_latest_frame()
            if not after_second:
                raise UOGCaptureError("点击后第二帧获取失败")
            record["after_image"] = after_second

            await self._progress(
                capture_id, 4, "thinking", "正在用 CV-PSE 识别点击后的目标页面"
            )
            await self._estimate_page(
                after_first,
                reset=False,
                action=normalized_action,
            )
            target = await self._estimate_page(
                after_second,
                reset=False,
                action={"action_type": "wait", "args": {"time": 0.0}},
            )
            record["target"] = target

            unknown_jobs = []
            if not source.get("page_id"):
                unknown_jobs.append(("source", before))
            if not target.get("page_id"):
                unknown_jobs.append(("target", after_second))
            if unknown_jobs:
                suggestions = await asyncio.gather(
                    *[
                        self._suggest_unknown_page(frame)
                        for _, frame in unknown_jobs
                    ],
                    return_exceptions=True,
                )
                for (side, _), suggestion in zip(unknown_jobs, suggestions):
                    if isinstance(suggestion, Exception):
                        logger.warning(
                            "[UOGCapture] Doubao suggestion failed side=%s: %s",
                            side,
                            suggestion,
                        )
                        suggestion = {
                            "page_name": "",
                            "elements": [],
                            "error": str(suggestion),
                        }
                    record[side]["doubao"] = suggestion
                    record[side]["suggested_name"] = (
                        suggestion.get("page_name") or ""
                    )

            await self._fill_transition_preview(record)
            now = datetime.now(timezone.utc)
            record["status"] = "review_required"
            record["stage"] = "review_required"
            record["stage_message"] = "采集完成，等待人工确认后写入 UOG"
            record["updated_at"] = now
            record["expires_at"] = now + timedelta(seconds=self.TTL_SECONDS)
            await self._progress(
                capture_id,
                5,
                "completed",
                (
                    f"目标页：{target.get('page_name') or '未知'}；"
                    "等待人工确认后写入 UOG"
                ),
                review_capture_id=capture_id,
                review_required=True,
            )
        except Exception as exc:
            if isinstance(exc, UOGCaptureError):
                logger.warning(
                    "[UOGCapture] capture failed id=%s: %s",
                    capture_id,
                    exc,
                )
            else:
                logger.exception(
                    "[UOGCapture] unexpected failure id=%s", capture_id
                )
            record["status"] = "failed"
            record["stage"] = "error"
            record["stage_message"] = str(exc)
            record["error"] = str(exc)
            record["expires_at"] = None
            record["updated_at"] = datetime.now(timezone.utc)
            self._release_chat_slot(record)
            await self._progress(
                capture_id, 1, "error", str(exc), error_message=str(exc)
            )
        finally:
            await self.robot_lock_manager.release_lock(capture_id)

    async def _estimate_page(
        self,
        frame: bytes,
        *,
        reset: bool,
        action: Optional[dict] = None,
    ) -> dict:
        if reset:
            self.page_state_estimator.reset()
        belief = await self.page_state_estimator.estimate(
            frame,
            action or {"action_type": "wait", "args": {"time": 0.0}},
        )
        page_id = self.page_state_estimator.get_most_likely_page()
        evaluator = getattr(
            self.page_state_estimator.observation_evaluator, "__self__", None
        )
        raw_scores = dict(getattr(evaluator, "last_cv_scores", {}) or {})
        if not raw_scores:
            raw_scores = dict(getattr(belief, "probabilities", {}) or {})
        ranked = sorted(
            raw_scores.items(), key=lambda item: item[1], reverse=True
        )[:3]
        names = await self._page_names([pid for pid, _ in ranked])
        candidates = [
            {
                "page_id": pid,
                "page_name": names.get(pid, pid),
                "confidence": round(float(score), 4),
            }
            for pid, score in ranked
        ]
        confidence = float(raw_scores.get(page_id, 0.0)) if page_id else (
            float(ranked[0][1]) if ranked else 0.0
        )
        page_name = names.get(page_id) if page_id else None
        if page_id and not page_name:
            page_name = (await self._page_names([page_id])).get(page_id, page_id)
        return {
            "page_id": page_id,
            "page_name": page_name,
            "confidence": round(confidence, 4),
            "candidates": candidates,
            "is_unknown": page_id is None,
            "suggested_name": "",
            "doubao": None,
        }

    async def _suggest_unknown_page(self, frame: bytes) -> dict:
        result = await detect_ui_elements(frame, return_page=True)
        return result if isinstance(result, dict) else {
            "page_name": "",
            "elements": list(result or []),
        }

    async def _resolve_page(
        self,
        *,
        selection: dict,
        frame: bytes,
        detected: Optional[dict],
        preferred_existing: Optional[dict] = None,
    ) -> dict:
        selection = selection or {}
        existing_id = str(selection.get("page_id") or "").strip()
        if existing_id:
            names = await self._page_names([existing_id])
            if existing_id not in names:
                raise ValueError(f"选择的页面不存在: {existing_id}")
            await self.recorder.append_reference_screenshot(existing_id, frame)
            return {
                "page_id": existing_id,
                "page_name": names[existing_id],
                "created": False,
            }

        page_name = str(selection.get("new_page_name") or "").strip()
        if not page_name:
            raise ValueError("未知页面必须填写页面名称")
        page_id = self._manual_page_id(frame)
        if (
            preferred_existing
            and preferred_existing.get("page_id") == page_id
        ):
            await self.recorder.append_reference_screenshot(page_id, frame)
            return {**preferred_existing, "created": False}
        created = await self.recorder.save_confirmed_page(
            page_id=page_id,
            page_name=page_name,
            frame=frame,
            detected=detected,
        )
        if not created:
            page_name = (await self._page_names([page_id])).get(
                page_id, page_name
            )
        return {
            "page_id": page_id,
            "page_name": page_name,
            "created": created,
        }

    async def _validate_page_selections(
        self, source: dict, target: dict
    ) -> None:
        existing_ids = []
        for label, selection in (("来源", source or {}), ("目标", target or {})):
            page_id = str(selection.get("page_id") or "").strip()
            page_name = str(selection.get("new_page_name") or "").strip()
            if page_id:
                existing_ids.append(page_id)
            elif not page_name:
                raise ValueError(f"{label}未知页面必须填写页面名称")
        names = await self._page_names(existing_ids)
        missing = [page_id for page_id in existing_ids if page_id not in names]
        if missing:
            raise ValueError(f"选择的页面不存在: {', '.join(missing)}")

    async def _resolve_trigger_element(
        self,
        *,
        source_page_id: str,
        coordinate: list,
        instruction: str,
        trigger_name: str,
        create: bool,
    ) -> Optional[dict]:
        elements = await self._load_element_rows(source_page_id)
        x, y = float(coordinate[0]) / 1000.0, float(coordinate[1]) / 1000.0
        containing = []
        for element in elements:
            bbox = element.get("bbox")
            if bbox and bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]:
                area = max(0.0, bbox[2] - bbox[0]) * max(
                    0.0, bbox[3] - bbox[1]
                )
                containing.append((area, element))
        if containing:
            return min(containing, key=lambda item: item[0])[1]

        intended = self._trigger_name_from_instruction(instruction)
        for needle in (intended, trigger_name):
            normalized = self._normalize_name(needle)
            if not normalized:
                continue
            for element in elements:
                element_name = self._normalize_name(element["name"])
                if normalized in element_name or element_name in normalized:
                    return element

        if not create:
            return None
        name = trigger_name or intended or "人工确认点击"
        digest = hashlib.sha1(
            (
                f"{source_page_id}|{name}|"
                f"{round(float(coordinate[0]))}|{round(float(coordinate[1]))}"
            ).encode("utf-8")
        ).hexdigest()[:12]
        element_id = f"{source_page_id}_manual_{digest}"
        half_w, half_h = 0.025, 0.04
        bbox = [
            round(max(0.0, x - half_w), 6),
            round(max(0.0, y - half_h), 6),
            round(min(1.0, x + half_w), 6),
            round(min(1.0, y + half_h), 6),
        ]
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeElement).where(
                    KnowledgeElement.device_id == self.device_id,
                    KnowledgeElement.element_id == element_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                db.add(
                    KnowledgeElement(
                        element_id=element_id,
                        device_id=self.device_id,
                        page_id=source_page_id,
                        type="button",
                        display_text=name,
                        function=name,
                        position=json.dumps(
                            {
                                "bbox": bbox,
                                "confidence": "manual",
                                "source": "ai_test_uog_capture",
                                "click_coordinate": [
                                    float(coordinate[0]),
                                    float(coordinate[1]),
                                ],
                            },
                            ensure_ascii=False,
                        ),
                    )
                )
                await db.commit()
        return {"element_id": element_id, "name": name, "bbox": bbox}

    async def _load_element_rows(self, page_id: str) -> list[dict]:
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeElement).where(
                    KnowledgeElement.device_id == self.device_id,
                    KnowledgeElement.page_id == page_id,
                )
            )
            rows = result.scalars().all()
        output = []
        for row in rows:
            try:
                position = json.loads(row.position or "{}")
            except (TypeError, json.JSONDecodeError):
                position = {}
            bbox = self._normalize_bbox(position.get("bbox"))
            output.append(
                {
                    "element_id": row.element_id,
                    "name": row.display_text or row.function or row.element_id,
                    "bbox": bbox,
                }
            )
        return output

    async def _fill_transition_preview(self, record: dict) -> None:
        source_id = (record.get("source") or {}).get("page_id")
        target_id = (record.get("target") or {}).get("page_id")
        if not source_id or not target_id:
            return
        trigger = await self._resolve_trigger_element(
            source_page_id=source_id,
            coordinate=record["model_action"]["coordinate"],
            instruction=record["instruction"],
            trigger_name=record["trigger_name"],
            create=False,
        )
        if not trigger:
            return
        record["matched_trigger"] = trigger
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeTransition).where(
                    KnowledgeTransition.device_id == self.device_id,
                    KnowledgeTransition.source_page_id == source_id,
                    KnowledgeTransition.trigger_element_id
                    == trigger["element_id"],
                )
            )
            transitions = result.scalars().all()
        targets = sorted({item.target_page_id for item in transitions})
        record["existing_transition"] = target_id in targets
        record["conflict_targets"] = [
            page_id for page_id in targets if page_id != target_id
        ]
        record["target_conflict"] = bool(record["conflict_targets"])

    async def _refresh_uog_runtime(self) -> None:
        await self.recorder.init()
        transition_map = await self.recorder.load_transition_map()
        self.page_state_estimator.update_all_pages(
            set(self.recorder.known_pages)
        )
        self.page_state_estimator.update_page_names(
            await self.recorder.load_page_names()
        )
        self.page_state_estimator.update_transitions(transition_map)
        evaluator = getattr(
            self.page_state_estimator.observation_evaluator, "__self__", None
        )
        matcher = getattr(evaluator, "cv_matcher", None)
        if matcher and hasattr(matcher, "invalidate_cache"):
            matcher.invalidate_cache(self.device_id)

    async def _page_names(self, page_ids: list[str]) -> dict[str, str]:
        if not page_ids:
            return {}
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_id, KnowledgePage.page_name).where(
                    KnowledgePage.device_id == self.device_id,
                    KnowledgePage.page_id.in_(page_ids),
                )
            )
            return {page_id: page_name for page_id, page_name in result.all()}

    async def _progress(
        self,
        capture_id: str,
        step: int,
        stage: str,
        message: str,
        **extra,
    ) -> None:
        await self.uitars_test_manager._notify_progress(
            session_id=capture_id,
            step_number=step,
            stage=stage,
            data={"message": message, **extra},
        )

    async def _cleanup_expired(self) -> None:
        now = datetime.now(timezone.utc)
        for record in list(self._captures.values()):
            expires_at = record.get("expires_at")
            if (
                record.get("status") == "review_required"
                and expires_at
                and expires_at <= now
            ):
                record["status"] = "expired"
                record["stage"] = "expired"
                record["stage_message"] = "待确认记录已超过 30 分钟，未写入 UOG"
                record["before_image"] = None
                record["after_image"] = None
                record["expires_at"] = None
                record["updated_at"] = now
                self._release_chat_slot(record)

    def _require_capture(self, capture_id: str) -> dict:
        record = self._captures.get(str(capture_id or "").strip())
        if record is None:
            raise KeyError("采集记录不存在或后端已重启")
        return record

    def _release_chat_slot(self, record: dict) -> None:
        chat_session_id = record.get("chat_session_id")
        if self._capture_by_chat.get(chat_session_id) == record.get("capture_id"):
            self._capture_by_chat.pop(chat_session_id, None)

    @staticmethod
    def _set_stage(record: dict, stage: str, message: str) -> None:
        record["stage"] = stage
        record["stage_message"] = message
        record["updated_at"] = datetime.now(timezone.utc)

    @staticmethod
    def _manual_page_id(frame: bytes) -> str:
        return f"uog_manual_{hashlib.sha1(frame).hexdigest()[:16]}"

    @staticmethod
    def _normalize_bbox(value) -> Optional[list[float]]:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, json.JSONDecodeError):
                numbers = re.findall(r"-?\d+(?:\.\d+)?", value)
                value = [float(number) for number in numbers[:4]]
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            return None
        try:
            bbox = [float(item) for item in value]
        except (TypeError, ValueError):
            return None
        scale = 1000.0 if max(abs(item) for item in bbox) > 1.0 else 1.0
        return [item / scale for item in bbox]

    @staticmethod
    def _trigger_name_from_instruction(instruction: str) -> str:
        text = str(instruction or "").strip()
        text = re.sub(
            r"^(请|麻烦|帮我|现在|然后|再)*(点击|点开|轻触|打开|进入|选择)",
            "",
            text,
        )
        return text.strip(" ，。！？,.!?") or "人工确认点击"

    @staticmethod
    def _normalize_name(value: str) -> str:
        return re.sub(r"[\s，。！？、,.!?:：_\-]+", "", str(value or "")).lower()

    @classmethod
    def _same_new_page_selection(cls, source: dict, target: dict) -> bool:
        source = source or {}
        target = target or {}
        if source.get("page_id") or target.get("page_id"):
            return False
        source_name = cls._normalize_name(source.get("new_page_name"))
        target_name = cls._normalize_name(target.get("new_page_name"))
        return bool(source_name and source_name == target_name)

    @staticmethod
    def _serialize(record: dict) -> dict:
        output = {}
        for key, value in record.items():
            if key in {"before_image", "after_image"}:
                output[f"has_{key}"] = bool(value)
                continue
            if isinstance(value, datetime):
                output[key] = value.isoformat()
            else:
                output[key] = value
        return output
