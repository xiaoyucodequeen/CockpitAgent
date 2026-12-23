"""UI-TARS 测试管理器

Phase 0 重构后职责：
- 协调 thin AgentSManager 和 UI-TARS Worker
- 注入 context.md 作为语义上下文
- 管理安全 Gate 和执行层
- 不再依赖 UOG / PageStateEstimator / Navigator / TargetResolver

消融开关：
- enable_knowledge: 保留旧 UOG 路径的应急开关（默认关闭）
- enable_safety: 是否启用安全 Gate
- execution_mode: "physical" | "oracle"
- noise_level_mm: 物理执行噪声（仅 physical 模式）
"""
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from agents.action_verifier import ActionVerifier
from agents.agent_s_manager import get_agent_s_manager_factory
from agents.screen_agents import error_screen_agent
from config.settings import (
    ENABLE_FRAME_RESIZE,
    ENABLE_UOG,
    EXPERIMENTAL_DIRECT_WORKER,
    USE_DISTILLED_MODEL,
)
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from managers.real_trajectory_collector import get_real_trajectory_collector
from managers.todo_list_manager import TodoListManager
from sqlalchemy import select
from utils.action_executor import execute_action
from utils.context_loader import get_context_text
from utils.roi_utils import get_frame_with_bbox_roi, map_roi_coordinate_to_original
from utils.task_timing import TaskRunTiming, record_task_timing
from utils.websocket_utils import get_frame_from_websocket as _get_raw_frame

logger = logging.getLogger(__name__)

DEBUG_DATA_DIR = Path("tmp/uitars_test_debug")
DEBUG_DATA_DIR.mkdir(parents=True, exist_ok=True)

# 泊车任务只让 UOG 导航到稳定的应用列表页；进入泊车页面的最后一次
# 点击使用 AppList1 中已经采集的“泊车辅助”元素，而不依赖会变化的底栏。
PARKING_ENTRY_PAGE_ID = "uog_app_list1"
PARKING_ENTRY_ELEMENT_ID = "uog_app_list1_e25_泊车辅助"
PARKING_ENTRY_BBOX = (662, 452, 726, 572)
PARKING_ENTRY_COORDINATE = (
    (PARKING_ENTRY_BBOX[0] + PARKING_ENTRY_BBOX[2]) // 2,
    (PARKING_ENTRY_BBOX[1] + PARKING_ENTRY_BBOX[3]) // 2,
)


class UITARSTestManager:
    """UI-TARS 测试管理器"""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        operation_manager: OperationManager,
        todo_list_manager: TodoListManager,
        db_session_factory,
        device_id: str = "default",
        page_state_estimator=None,
        uog_context_injector=None,
        cv_explorer=None,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.todo_list_manager = todo_list_manager
        self.db_session_factory = db_session_factory
        self.device_id = device_id
        self.agent_s_factory = get_agent_s_manager_factory()
        self._cancelled_sessions: set[str] = set()
        self._current_roi_info: Optional[dict] = None

        # Phase 3+ 集成：PSE 和局部上下文注入（可选，向后兼容）
        self.page_state_estimator = page_state_estimator
        self.uog_context_injector = uog_context_injector
        self.cv_explorer = cv_explorer
        self._last_page_id: Optional[str] = None

    def cancel_session(self, session_id: str) -> None:
        """外部取消入口"""
        self._cancelled_sessions.add(session_id)
        logger.info(f"Session {session_id} 已被标记为取消")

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
        max_steps: int = 20,
        check_black_screen: bool = False,
        chat_session_id: Optional[str] = None,
        enable_knowledge: bool = ENABLE_UOG,
        enable_safety: bool = False,
        execution_mode: str = "physical",
        noise_level_mm: int = 0,
        task_type: str = "atomic",
        device_id: str = "default",
        enable_semantic_blacklist: bool = False,
        enable_driving_context: bool = False,
        enable_action_verifier: bool = True,
        enable_context: bool = True,
        enable_local_context: bool = True,  # Phase 3: 默认启用局部上下文
        enable_pse: bool = True,  # Phase 3: 默认启用 PSE
        direct_mode: Optional[bool] = None,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
        terminate_verifier: str = "qwen",
        run_timing: Optional[TaskRunTiming] = None,
        parking_operation: Optional[str] = None,
        parking_direction: Optional[str] = None,
        enable_assisted_parking: bool = False,
    ):
        """执行 UI-TARS 自主测试。

        Phase 3+ 集成：支持 PSE (PageStateEstimator) + 局部 UOG 上下文注入。
        enable_local_context: 使用 UOGContextInjector 注入局部上下文（替代全局 context.md）
        enable_pse: 使用 PageStateEstimator 进行页面状态估计
        enable_context: 保留全局 context.md 回退路径（B3 关闭）
        """
        if device_id != self.device_id:
            self.device_id = device_id

        test_start = time.perf_counter()
        task_steps: list[dict] = []
        task_finish_ms = 0.0
        task_final_status = "unknown"
        task_final_reason: Optional[str] = None
        task_finished = False
        direct_mode = direct_mode if direct_mode is not None else EXPERIMENTAL_DIRECT_WORKER
        use_distilled = use_distilled if use_distilled is not None else USE_DISTILLED_MODEL
        exploration_controller = (
            self.cv_explorer
            if task_type == "exploration" and self.cv_explorer is not None
            else None
        )
        normalized_model_size = (model_size or "").lower().replace("_", "-")
        if normalized_model_size in {
            "doubao-distilled-2b",
            "quantized-distilled-2b",
        } and exploration_controller is None:
            enable_knowledge = True
        if exploration_controller is not None:
            # UOG owns exploration. PSE observes pages and distilled-c only
            # grounds the single atomic click selected by the controller.
            enable_pse = True
            enable_context = False
            enable_local_context = False
            enable_action_verifier = False
            direct_mode = False
            use_distilled = True
            model_size = model_size or "distilled-c"
            enable_knowledge = False
        if enable_knowledge:
            # 完整UOG模式：PSE服务于控制器，但不把页面地图或历史注入点击模型。
            # 未显式指定模型时使用当前蒸馏点击模型。
            enable_pse = True
            enable_context = False
            enable_local_context = False
            enable_action_verifier = False
            direct_mode = False
            model_size = model_size or "distilled-c"
        selected_model_size = model_size or "default"
        terminate_verifier = (terminate_verifier or "qwen").lower()
        selected_terminate_verifier = (
            terminate_verifier if terminate_verifier in ("qwen", "doubao") else "qwen"
        )

        trajectory_collector = get_real_trajectory_collector()

        logger.info(
            f"开始 UI-TARS 测试: {instruction} | "
            f"safety={enable_safety} mode={execution_mode} noise={noise_level_mm}mm "
            f"direct={direct_mode} distilled={use_distilled} model_size={selected_model_size} "
            f"av={enable_action_verifier} "
            f"local_ctx={enable_local_context} pse={enable_pse} "
            f"terminate_verifier={selected_terminate_verifier}"
        )

        # 加载 context.md（全局回退路径）
        context_prepare_start = time.perf_counter()
        context_text = ""
        if enable_context and not enable_local_context:
            try:
                context_text = get_context_text()
                logger.info(f"[Context] 已加载 context.md ({len(context_text)} 字符)")
            except Exception as e:
                logger.warning(f"[Context] 加载 context.md 失败: {e}")
                context_text = ""
        else:
            logger.info("[Context] context.md 已禁用或局部上下文优先")
        context_prepare_ms = (time.perf_counter() - context_prepare_start) * 1000

        # 初始化局部上下文注入器（如果未注入）
        uog_context_injector = self.uog_context_injector
        if enable_local_context and uog_context_injector is None:
            try:
                from agents.uog_context_injector import UOGContextInjector
                uog_context_injector = UOGContextInjector(self.db_session_factory)
                self.uog_context_injector = uog_context_injector
                logger.info("[UOGContextInjector] 已初始化")
            except Exception as e:
                logger.warning(f"[UOGContextInjector] 初始化失败: {e}")
                uog_context_injector = None

        # 初始化 PSE（如果未注入且启用）
        page_state_estimator = self.page_state_estimator
        if enable_pse and page_state_estimator is None:
            logger.warning("[PSE] PageStateEstimator 未注入，页面状态估计不可用")
            page_state_estimator = None

        # 初始化 TargetResolver + Navigator。完整UOG模式下由共享控制器管理
        # 目标、路径、执行游标、验证和重规划；局部上下文模式保留旧行为。
        target_page_id: Optional[str] = None
        navigator = None
        target_resolver = None
        uog_controller = None
        target_resolve_ms = 0.0
        navigator_init_ms = 0.0
        if enable_local_context or enable_knowledge:
            try:
                t_navigator_init = time.perf_counter()
                from agents.navigator import Navigator

                navigator = Navigator(self.db_session_factory, device_id=self.device_id)
                navigator_init_ms = (time.perf_counter() - t_navigator_init) * 1000
            except Exception as e:
                navigator_init_ms = (
                    (time.perf_counter() - t_navigator_init) * 1000
                    if "t_navigator_init" in locals()
                    else 0.0
                )
                logger.warning(f"[Navigator] 初始化失败: {e}")

            try:
                from agents.target_resolver import TargetResolver

                target_resolver = TargetResolver(
                    self.db_session_factory,
                    device_id=self.device_id,
                    allow_llm_fallback=not enable_knowledge,
                    enable_assisted_parking=enable_assisted_parking,
                    parking_entry_page_id=(
                        PARKING_ENTRY_PAGE_ID
                        if enable_assisted_parking
                        else None
                    ),
                )
                if enable_knowledge and navigator is not None:
                    from agents.uog_task_controller import UOGTaskController

                    uog_controller = UOGTaskController(
                        resolver=target_resolver,
                        navigator=navigator,
                    )
                    logger.info("[UOGController] 已初始化，等待首帧CV PSE")
                elif enable_local_context:
                    t_target_resolve = time.perf_counter()
                    resolution = await target_resolver.resolve(
                        instruction=instruction,
                        current_page_id=None,
                        top_k=1,
                    )
                    target_resolve_ms = (
                        time.perf_counter() - t_target_resolve
                    ) * 1000
                    if resolution.sub_goals and resolution.sub_goals[0].candidates:
                        target_page_id = resolution.sub_goals[0].candidates[0].page_id
                        logger.info(
                            f"[TargetResolver] 任务目标: {instruction} -> {target_page_id}"
                        )
            except Exception as e:
                target_resolve_ms = (
                    (time.perf_counter() - t_target_resolve) * 1000
                    if "t_target_resolve" in locals()
                    else 0.0
                )
                logger.warning(f"[TargetResolver] 解析目标失败: {e}")

        # 获取 Manager 实例
        manager = self.agent_s_factory.get_manager(
            session_id,
            direct_mode=direct_mode,
            use_distilled=use_distilled,
            model_size=model_size,
        )
        manager.reset()

        if exploration_controller is not None:
            await exploration_controller.start(
                device_id=self.device_id,
                max_steps=max_steps,
                name=f"UOG exploration {session_id}",
                session_id=session_id,
            )

        await self._create_session(
            session_id=session_id,
            instruction=instruction,
            enable_knowledge=enable_knowledge,
            enable_safety=enable_safety,
            execution_mode=execution_mode,
            noise_level_mm=noise_level_mm,
            task_type=task_type,
        )
        await self.todo_list_manager.update_session_status(
            session_id=session_id, status="running"
        )

        # 初始化 ActionVerifier
        action_verifier = None
        if enable_action_verifier:
            action_verifier = ActionVerifier()
            logger.info(
                "[TerminateVerifier] %s",
                ActionVerifier.describe_terminate_verifier(selected_terminate_verifier),
            )
            logger.info("初始化 ActionVerifier")
        else:
            logger.info("ActionVerifier 已禁用（B5 模式）")

        # 初始化安全 Gate
        if not enable_action_verifier:
            logger.info(
                "[TerminateVerifier] disabled because ActionVerifier is disabled by baseline/action_verifier=false"
            )

        safety_gate = None
        if enable_safety:
            from agents.safety_gate import HierarchicalSafetyGate

            historical_success_rate = await self._query_historical_success_rate(task_type)
            safety_gate = HierarchicalSafetyGate(
                enable_physical=True,
                enable_behavior=True,
                enable_logical=True,
                task_type=task_type,
                enable_dynamic_threshold=False,
                historical_success_rate=historical_success_rate,
                enable_semantic_blacklist=enable_semantic_blacklist,
                enable_driving_context=enable_driving_context,
            )
            logger.info(f"启用分层安全 Gate (HSM)：task_type={task_type}")

        # 初始化执行后端
        execution_backend = self._create_execution_backend(
            mode=execution_mode,
            noise_level_mm=noise_level_mm,
        )

        parking_vision = None

        task_init_ms = (time.perf_counter() - test_start) * 1000
        if run_timing is not None:
            run_timing.bind(session_id=session_id, instruction=instruction)
            run_timing.set_initialization_complete()
        step_loop_start = time.perf_counter()
        history: list[dict] = []
        frame_before_last_action: Optional[bytes] = None
        last_action: dict = {"action_type": "click"}
        current_page_id: Optional[str] = None

        def record_run_module(
            module_name: str,
            duration_ms: float,
            *,
            step_number: Optional[int] = None,
            success: bool = True,
            error_type: Optional[str] = None,
            metadata: Optional[dict] = None,
        ) -> None:
            if run_timing is None:
                return
            run_timing.record_module(
                module_name,
                duration_ms,
                step_number=step_number,
                start_elapsed_ms=max(0.0, run_timing.elapsed_ms() - duration_ms),
                success=success,
                error_type=error_type,
                metadata=metadata,
            )

        async def finish(
            final_status: str,
            reason: Optional[str],
            *,
            terminal_progress_already_sent: bool = False,
        ):
            nonlocal task_finish_ms, task_final_status, task_final_reason, task_finished
            if task_finished:
                return
            finish_start = time.perf_counter()
            if safety_gate:
                stats = safety_gate.stats()
                logger.info(
                    f"[HSM Stats] session={session_id} final={final_status} "
                    f"physical={stats['physical_violations']} "
                    f"behavior={stats['behavior_violations']} "
                    f"logical={stats['logical_violations']} "
                    f"total={stats['total_violations']} "
                    f"clicks={stats['click_count']} "
                    f"blocked={stats['blocked_actions_count']}"
                )

            await self._finish_session(
                session_id,
                final_status,
                reason,
                chat_session_id,
                visited_states=(
                    list(
                        exploration_controller.state_summary(session_id)[
                            "visited_pages"
                        ]
                    )
                    if exploration_controller is not None
                    else (
                        list(uog_controller.visited_pages)
                        if uog_controller is not None
                        else (
                            getattr(manager.state, "visited_states", [])
                            if manager.state
                            else []
                        )
                    )
                ),
                visited_transitions=[],
                direct_mode=direct_mode,
                use_distilled=use_distilled,
                model_size=model_size,
            )
            if not terminal_progress_already_sent:
                terminal_success = final_status == "success"
                await self._notify_progress(
                    session_id=session_id,
                    step_number=len(task_steps),
                    stage="completed" if terminal_success else "error",
                    data=(
                        {
                            "status": final_status,
                            "message": reason or "任务已完成",
                        }
                        if terminal_success
                        else {
                            "status": final_status,
                            "error_type": "task_failed",
                            "error_message": reason or "任务执行失败",
                        }
                    ),
                )
            task_finish_ms = (time.perf_counter() - finish_start) * 1000
            task_final_status = final_status
            task_final_reason = reason
            task_finished = True

        trajectory_collector.start_session(
            session_id=session_id,
            task=instruction,
            execution_mode=execution_mode,
            model_size=selected_model_size,
            use_distilled=use_distilled,
        )

        try:
            for step in range(1, max_steps + 1):
                step_start = time.perf_counter()
                step_timing: dict = {
                    "context_prepare_ms": round(context_prepare_ms, 2),
                }

                def append_task_step(
                    action_type_value: str,
                    success_value: Optional[bool] = None,
                    error_message: Optional[str] = None,
                ) -> None:
                    record = {
                        "step_number": step,
                        "action_type": action_type_value,
                        "success": success_value,
                        "step_total_ms": round((time.perf_counter() - step_start) * 1000, 2),
                        "elapsed_from_task_start_ms": round((time.perf_counter() - test_start) * 1000, 2),
                        **step_timing,
                    }
                    if current_page_id:
                        record["current_page_id"] = current_page_id
                    if uog_controller is not None:
                        record["uog_state"] = uog_controller.state_summary()
                    elif exploration_controller is not None:
                        record["uog_state"] = (
                            exploration_controller.state_summary(session_id)
                        )
                    if error_message:
                        record["error_message"] = error_message
                    task_steps.append(record)

                logger.info("[Step %s/%s]", step, max_steps)

                if await self._check_cancelled(session_id):
                    logger.info(f"会话 {session_id} 已被取消")
                    await finish("failure", "用户取消了测试")
                    break

                # 1. 获取最新帧
                t_frame = time.perf_counter()
                frame_data = await self._get_latest_frame()
                step_timing["frame_get_ms"] = round((time.perf_counter() - t_frame) * 1000, 2)
                if frame_data is None:
                    append_task_step("frame_error", success_value=False, error_message="无法获取屏幕帧")
                    await finish("failure", "无法获取屏幕帧")
                    break

                # 2. 可选：黑屏检查
                t_health = time.perf_counter()
                if check_black_screen:
                    is_black = await self._check_screen_health(frame_data)
                    if is_black:
                        step_timing["screen_health_check_ms"] = round((time.perf_counter() - t_health) * 1000, 2)
                        append_task_step("screen_health_failed", success_value=False, error_message="检测到黑屏")
                        await finish("failure", "检测到黑屏")
                        break
                step_timing["screen_health_check_ms"] = round((time.perf_counter() - t_health) * 1000, 2)

                # 3. 可选 frame resize（统一 Simulator 与 Physical 输入尺寸）
                t_resize = time.perf_counter()
                worker_frame = frame_data
                if ENABLE_FRAME_RESIZE:
                    try:
                        worker_frame = self._resize_frame_for_worker(
                            frame_data, max_size=672
                        )
                    except Exception as e:
                        logger.warning(f"[FrameResize] 失败，使用原图: {e}")
                        worker_frame = frame_data
                step_timing["frame_resize_ms"] = round((time.perf_counter() - t_resize) * 1000, 2)

                # 3.5. 页面状态估计（PSE）
                # 注意：PSE 必须基于未压缩原图 frame_data，而非 worker_frame。
                # CVPageMatcher 内部会自行 decode 到 640×360 灰度做特征匹配，
                # 若传入已压缩帧会引入二次缩放误差，降低页面识别准确率。
                observed_page_id: Optional[str] = None
                waiting_for_parking_page = (
                    uog_controller is not None
                    and uog_controller.phase.value == "waiting_for_parking_page"
                )
                if waiting_for_parking_page:
                    if parking_vision is None:
                        from parking_assist.vision import ParkingVision

                        parking_vision = ParkingVision()
                    parking_cv_started = time.perf_counter()
                    parking_cv_success = True
                    parking_cv_error_type = None
                    parking_page_detected = False
                    parking_evidence = {}
                    try:
                        parking_observation = parking_vision.analyze(frame_data)
                        current_parking_operation = parking_vision.current_operation(
                            parking_observation
                        )
                        parking_page_detected = current_parking_operation is not None
                        parking_evidence = {
                            "operation": current_parking_operation,
                            "parking_page_score": parking_observation.parking_page_score,
                            "operation_label_scores": dict(
                                parking_observation.operation_label_scores
                            ),
                        }
                        logger.info(
                            "[ParkingAssist] 页面探测 current=%s tabs=%.3f labels=%s matched=%s",
                            current_parking_operation,
                            parking_observation.parking_page_score,
                            {
                                key: round(value, 3)
                                for key, value in parking_observation.operation_label_scores.items()
                            },
                            parking_page_detected,
                        )
                        if parking_page_detected:
                            logger.info(
                                "[ParkingAssist] 固定BBox确认%s模式 score=%.3f",
                                "泊入" if current_parking_operation == "park_in" else "泊出",
                                parking_observation.parking_page_score,
                            )
                    except Exception as e:
                        parking_cv_success = False
                        parking_cv_error_type = type(e).__name__
                        parking_evidence = {"error": str(e)}
                        logger.warning("[ParkingAssist] 固定BBox检测失败: %s", e)
                    finally:
                        parking_cv_ms = (
                            time.perf_counter() - parking_cv_started
                        ) * 1000
                        step_timing["parking_cv_analyze_ms"] = round(
                            parking_cv_ms, 2
                        )
                        record_run_module(
                            "parking_cv_analyze",
                            parking_cv_ms,
                            step_number=step,
                            success=parking_cv_success,
                            error_type=parking_cv_error_type,
                            metadata={"purpose": "parking_page_probe"},
                        )
                    uog_controller.observe_parking_page(
                        parking_page_detected,
                        parking_evidence,
                    )
                run_pse_this_step = (
                    page_state_estimator is not None
                    and enable_pse
                    and (
                        uog_controller is None
                        or uog_controller.should_run_pse_before_next_action
                    )
                )
                if run_pse_this_step:
                    try:
                        t_pse = time.perf_counter()
                        belief = await page_state_estimator.estimate(frame_data, last_action)
                        estimated_page_id = page_state_estimator.get_most_likely_page()
                        step_timing["pse_estimate_ms"] = round((time.perf_counter() - t_pse) * 1000, 2)
                        if estimated_page_id:
                            observed_page_id = estimated_page_id
                            current_page_id = estimated_page_id
                            self._last_page_id = current_page_id
                            logger.debug(f"[PSE] 当前页面: {current_page_id}")
                        else:
                            logger.debug("[PSE] 页面不确定，置信度不足")
                    except Exception as e:
                        step_timing["pse_estimate_ms"] = round((time.perf_counter() - t_pse) * 1000, 2) if "t_pse" in locals() else 0.0
                        logger.warning(f"[PSE] 状态估计失败: {e}")
                else:
                    step_timing["pse_estimate_ms"] = 0.0
                    if (
                        uog_controller is not None
                        and uog_controller.started
                        and not uog_controller.should_run_pse_before_next_action
                    ):
                        logger.info(
                            "[PSE] 模型页内接管或任务已完成，本步跳过页面识别"
                        )

                # 3.6 完整UOG任务控制。首次解析必须发生在初始PSE之后。
                # UOG导航动作后用PSE验证页面；模型页内接管期间则连续看新截图，
                # 直到done后才恢复PSE并定位后续子任务的起点。
                uog_decision = None
                step_timing["uog_controller_ms"] = 0.0
                if uog_controller is not None:
                    try:
                        t_uog_controller = time.perf_counter()
                        if not uog_controller.started:
                            await uog_controller.start(
                                instruction,
                                observed_page_id,
                                parking_operation=parking_operation,
                                parking_direction=parking_direction,
                            )
                        elif run_pse_this_step:
                            await uog_controller.observe_page(observed_page_id)
                        if uog_controller.has_no_plan:
                            # UOG cannot build a reliable route.  This is a
                            # routing result, not a task failure: omit
                            # uog_action so AgentSManager uses its normal
                            # selected-model pipeline.
                            uog_decision = None
                        else:
                            uog_decision = uog_controller.next_action()
                        step_timing["uog_controller_ms"] = round(
                            (time.perf_counter() - t_uog_controller) * 1000,
                            2,
                        )
                        target_page_id = uog_controller.target_page_id
                        logger.info(
                            "[UOGController] phase=%s action=%s expected=%s "
                            "path_step=%s/%s",
                            uog_controller.phase.value,
                            uog_decision.action_type if uog_decision else "normal_model",
                            uog_decision.expected_page_id if uog_decision else None,
                            uog_decision.path_step if uog_decision else 0,
                            len(uog_controller.path_actions),
                        )
                    except Exception as e:
                        step_timing["uog_controller_ms"] = round(
                            (time.perf_counter() - t_uog_controller) * 1000,
                            2,
                        )
                        logger.error("[UOGController] 状态更新失败: %s", e, exc_info=True)
                        append_task_step(
                            "uog_controller_error",
                            success_value=False,
                            error_message=str(e),
                        )
                        await finish("failure", f"UOG控制器异常: {e}")
                        break
                elif exploration_controller is not None:
                    try:
                        t_uog_controller = time.perf_counter()
                        uog_decision = await exploration_controller.observe(
                            session_id=session_id,
                            frame=frame_data,
                            observed_page_id=observed_page_id,
                            last_action=last_action,
                        )
                        exploration_state = (
                            exploration_controller.state_summary(session_id)
                        )
                        current_page_id = exploration_state.get(
                            "current_page_id"
                        )
                        step_timing["uog_controller_ms"] = round(
                            (time.perf_counter() - t_uog_controller) * 1000,
                            2,
                        )
                        logger.info(
                            "[UOGExplorer] page=%s action=%s trigger=%s reason=%s",
                            current_page_id,
                            uog_decision.action_type,
                            uog_decision.args.get("element_id"),
                            uog_decision.control_reason,
                        )
                    except Exception as e:
                        step_timing["uog_controller_ms"] = round(
                            (time.perf_counter() - t_uog_controller) * 1000,
                            2,
                        )
                        logger.error(
                            "[UOGExplorer] state update failed: %s",
                            e,
                            exc_info=True,
                        )
                        append_task_step(
                            "uog_explorer_error",
                            success_value=False,
                            error_message=str(e),
                        )
                        await finish("failure", f"UOG 探索控制器异常: {e}")
                        break

                if task_finished:
                    break

                # 只有Task Controller执行到泊车subgoal后，才点击专用入口。
                if (
                    uog_controller is not None
                    and uog_decision is not None
                    and uog_decision.action_type == "open_parking_page"
                ):
                    roi_coordinate = list(PARKING_ENTRY_COORDINATE)
                    mapped_coordinate = (
                        self._remap_roi_coordinate(roi_coordinate)
                        if self._current_roi_info
                        else roi_coordinate
                    )
                    entry_action = {
                        "action_type": "click",
                        "args": {
                            "coordinate": mapped_coordinate,
                            "component": "泊车辅助",
                            "element_id": PARKING_ENTRY_ELEMENT_ID,
                        },
                        "thought": "泊车任务已到达AppList1，点击已采集的泊车辅助元素",
                        "action_desc": "点击泊车辅助",
                    }
                    logger.info(
                        "[ParkingAssist] 已到达AppList1，点击入口 element=%s coordinate=%s",
                        PARKING_ENTRY_ELEMENT_ID,
                        roi_coordinate,
                    )
                    entry_action_started = time.perf_counter()
                    success, error = await execution_backend.execute(
                        action=entry_action,
                        step_number=step,
                        session_id=session_id,
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )
                    entry_action_ms = (
                        time.perf_counter() - entry_action_started
                    ) * 1000
                    step_timing["parking_physical_action_ms"] = round(
                        entry_action_ms, 2
                    )
                    record_run_module(
                        "physical_action",
                        entry_action_ms,
                        step_number=step,
                        success=success,
                        error_type=None if success else "parking_entry_click_failed",
                        metadata={"component": "泊车辅助", "source": "parking_entry"},
                    )
                    if run_timing is not None:
                        run_timing.count_action("click", step)
                    save_action_started = time.perf_counter()
                    await self._save_action(
                        session_id=session_id,
                        step_number=step,
                        action=entry_action,
                        success=success,
                        error_message=error,
                    )
                    save_action_ms = (
                        time.perf_counter() - save_action_started
                    ) * 1000
                    step_timing["parking_save_action_ms"] = round(
                        save_action_ms, 2
                    )
                    record_run_module(
                        "save_action",
                        save_action_ms,
                        step_number=step,
                        success=True,
                        metadata={"component": "泊车辅助"},
                    )
                    if not success:
                        await uog_controller.report_action_result(
                            False,
                            uog_decision,
                        )
                        append_task_step(
                            "parking_entry",
                            success_value=False,
                            error_message=error,
                        )
                        await asyncio.sleep(0.5)
                        step_timing["screen_wait_ms"] = 500.0
                        continue
                    await uog_controller.report_action_result(
                        True,
                        uog_decision,
                    )
                    frame_before_last_action = frame_data
                    last_action = entry_action
                    entry_wait_started = time.perf_counter()
                    await asyncio.sleep(0.8)
                    entry_wait_ms = (
                        time.perf_counter() - entry_wait_started
                    ) * 1000
                    step_timing["screen_wait_ms"] = round(entry_wait_ms, 2)
                    append_task_step("parking_entry", success_value=True)
                    continue

                # 完整泊车使用专用控制器。右侧环境画面不进入PSE；固定BBox
                # 已确认泊车页后，控制器一次性完成选择、启动和完成监测。
                if (
                    uog_controller is not None
                    and uog_decision is not None
                    and uog_decision.action_type == "run_assisted_parking"
                ):
                    from parking_assist.controller import ParkingAssistController
                    from parking_assist.models import (
                        ParkingIntent,
                        ParkingOperation,
                        ParkOutDirection,
                    )
                    from parking_assist.selector import DoubaoParkingSpaceSelector

                    parking_operation_value = uog_decision.args.get("operation")
                    parking_direction_value = uog_decision.args.get("direction")
                    parking_intent = ParkingIntent(
                        operation=ParkingOperation(parking_operation_value),
                        direction=(
                            ParkOutDirection(parking_direction_value)
                            if parking_direction_value is not None
                            else None
                        ),
                    )

                    cached_frame = [
                        self.connection_manager.latest_frame_seq,
                        frame_data,
                    ]

                    async def parking_frame_provider():
                        seq, _ = self.connection_manager.get_latest_frame_snapshot()
                        if seq != cached_frame[0]:
                            next_frame = await self._get_latest_frame()
                            if next_frame is None:
                                raise RuntimeError("无法获取泊车摄像头画面")
                            cached_frame[:] = [seq, next_frame]
                        return cached_frame[0], cached_frame[1]

                    async def parking_click_executor(coordinate, component):
                        roi_coordinate = list(coordinate)
                        mapped_coordinate = (
                            self._remap_roi_coordinate(roi_coordinate)
                            if self._current_roi_info
                            else roi_coordinate
                        )
                        parking_action = {
                            "action_type": "click",
                            "args": {
                                "coordinate": mapped_coordinate,
                                "component": component,
                            },
                            "thought": "专用泊车控制器固定流程",
                            "action_desc": f"点击{component}",
                        }
                        action_started = time.perf_counter()
                        success, error = await execution_backend.execute(
                            action=parking_action,
                            step_number=step,
                            session_id=session_id,
                            connection_manager=self.connection_manager,
                            operation_manager=self.operation_manager,
                        )
                        action_ms = (time.perf_counter() - action_started) * 1000
                        step_timing["parking_physical_action_ms"] = round(
                            step_timing.get("parking_physical_action_ms", 0.0)
                            + action_ms,
                            2,
                        )
                        record_run_module(
                            "physical_action",
                            action_ms,
                            step_number=step,
                            success=success,
                            error_type=(
                                None if success else "parking_click_failed"
                            ),
                            metadata={
                                "component": component,
                                "source": "parking_assist",
                            },
                        )
                        if run_timing is not None:
                            run_timing.count_action("click", step)
                        save_started = time.perf_counter()
                        await self._save_action(
                            session_id=session_id,
                            step_number=step,
                            action=parking_action,
                            success=success,
                            error_message=error,
                        )
                        save_ms = (time.perf_counter() - save_started) * 1000
                        step_timing["parking_save_action_ms"] = round(
                            step_timing.get("parking_save_action_ms", 0.0)
                            + save_ms,
                            2,
                        )
                        record_run_module(
                            "save_action",
                            save_ms,
                            step_number=step,
                            metadata={"component": component},
                        )
                        return success, error

                    def parking_timing_recorder(
                        module_name, duration_ms, success, metadata
                    ):
                        record_run_module(
                            module_name,
                            duration_ms,
                            step_number=step,
                            success=success,
                            error_type=(
                                metadata.get("error_type")
                                if metadata else None
                            ),
                            metadata=metadata,
                        )
                        if (
                            run_timing is not None
                            and module_name == "parking_space_model"
                        ):
                            run_timing.count_model_call(
                                "parking_space_selector", step
                            )

                    selector = (
                        DoubaoParkingSpaceSelector()
                        if parking_intent.operation == ParkingOperation.PARK_IN
                        else None
                    )
                    parking_controller = ParkingAssistController(
                        vision=parking_vision,
                        frame_provider=parking_frame_provider,
                        click_executor=parking_click_executor,
                        space_selector=selector,
                        timing_recorder=parking_timing_recorder,
                    )
                    notify_started = time.perf_counter()
                    await self._notify_progress(
                        session_id=session_id,
                        step_number=step,
                        stage="parking_assist",
                        data={"message": "专用泊车模块已接管"},
                    )
                    notify_ms = (time.perf_counter() - notify_started) * 1000
                    record_run_module(
                        "notify_progress",
                        notify_ms,
                        step_number=step,
                        metadata={"stage": "parking_assist"},
                    )
                    parking_completion_timeout_seconds = 120.0
                    step_timing["parking_completion_timeout_ms"] = int(
                        parking_completion_timeout_seconds * 1000
                    )
                    parking_result = await parking_controller.run(
                        parking_intent,
                        completion_timeout_seconds=parking_completion_timeout_seconds,
                        cancelled=lambda: self._check_cancelled(session_id),
                    )
                    step_timing["parking_selected_space"] = (
                        parking_result.selected_space
                    )
                    step_timing["parking_action_count"] = len(
                        parking_result.actions
                    )
                    step_timing["parking_result_evidence"] = (
                        parking_result.evidence
                    )
                    append_task_step(
                        "parking_assist",
                        success_value=parking_result.success,
                        error_message=(
                            None if parking_result.success else parking_result.reason
                        ),
                    )
                    uog_controller.report_parking_result(parking_result)
                    continue

                # PSE 状态确认属于 UOG 内部观察，不是需要发布给 Worker
                # 或机械臂执行的任务动作。旧实现把它包装成 wait() 走完整
                # Manager/安全 Gate/执行/写库链路，既制造大量日志，也让
                # 一次观察额外等待。这里直接等待下一帧并进入下一轮 PSE。
                if (
                    uog_decision is not None
                    and uog_decision.action_type == "wait"
                    and (
                        uog_controller is not None
                        or exploration_controller is not None
                    )
                ):
                    observation_delay = float(
                        (uog_decision.args or {}).get("time", 0.5)
                    )
                    max_observation_delay = (
                        3.0
                        if uog_decision.control_reason == "post_parking_settle"
                        else 1.0
                    )
                    observation_delay = max(
                        0.0, min(observation_delay, max_observation_delay)
                    )
                    logger.info(
                        "[UOG] PSE观察中 step=%s page=%s expected=%s "
                        "reason=%s",
                        step,
                        current_page_id or "UNKNOWN",
                        uog_decision.expected_page_id,
                        uog_decision.control_reason,
                    )
                    await self._notify_progress(
                        session_id=session_id,
                        step_number=step,
                        stage="thinking",
                        data={
                            "message": (
                                "正在采集下一帧验证页面状态"
                                "（不调用模型、不执行机械臂）"
                            ),
                            "uog_control_reason": (
                                uog_decision.control_reason
                            ),
                        },
                    )
                    await asyncio.sleep(observation_delay)
                    step_timing["screen_wait_ms"] = round(
                        observation_delay * 1000, 2
                    )
                    append_task_step(
                        "pse_observation",
                        success_value=True,
                    )
                    continue

                # 3.7. 局部上下文注入（仅旧消融模式；完整UOG不注入模型）
                local_context = None
                planned_path = None
                step_timing["navigator_find_paths_ms"] = 0.0
                step_timing["planned_path_found"] = False
                step_timing["local_context_chars"] = 0
                if navigator is not None and target_page_id is not None and current_page_id is not None:
                    try:
                        t_nav_path = time.perf_counter()
                        paths = await navigator.find_paths(
                            start_page_id=current_page_id,
                            target_page_id=target_page_id,
                            top_k=1,
                        )
                        step_timing["navigator_find_paths_ms"] = round((time.perf_counter() - t_nav_path) * 1000, 2)
                        if paths:
                            planned_path = paths[0]
                            step_timing["planned_path_found"] = True
                    except Exception as e:
                        step_timing["navigator_find_paths_ms"] = (
                            round((time.perf_counter() - t_nav_path) * 1000, 2)
                            if "t_nav_path" in locals()
                            else 0.0
                        )
                        logger.warning(f"[Navigator] 路径规划失败: {e}")

                if uog_context_injector is not None and enable_local_context and current_page_id:
                    try:
                        t_local_context = time.perf_counter()
                        local_context = await uog_context_injector.build(
                            page_id=current_page_id,
                            device_id=self.device_id,
                            instruction=instruction,
                            target_page_id=target_page_id,
                            planned_path=planned_path,
                        )
                        step_timing["local_context_build_ms"] = round((time.perf_counter() - t_local_context) * 1000, 2)
                        step_timing["local_context_chars"] = len(local_context or "")
                        if local_context:
                            logger.info(f"[LocalContext] 已构建 ({len(local_context)} 字符)")
                        else:
                            logger.info(f"[LocalContext] 无局部上下文 (page_id={current_page_id})")
                    except Exception as e:
                        step_timing["local_context_build_ms"] = round((time.perf_counter() - t_local_context) * 1000, 2) if "t_local_context" in locals() else 0.0
                        logger.warning(f"[LocalContext] 构建失败: {e}")
                else:
                    step_timing["local_context_build_ms"] = 0.0

                # 4. 调用 Manager 决策
                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="thinking",
                    data={"message": "Agent S Manager 正在规划下一步..."},
                )

                observation = {
                    "screenshot": worker_frame,
                    "context_text": context_text if not enable_local_context else "",
                    "local_context": local_context,
                    "history": history,
                }
                if uog_decision is not None:
                    observation["uog_action"] = uog_decision.to_dict()
                if task_type == "exploration" and uog_decision is None:
                    from agents.uitars_worker import EXPLORATION_SYSTEM_PROMPT

                    observation["system_prompt"] = EXPLORATION_SYSTEM_PROMPT

                try:
                    worker_timing: dict = {}
                    t_model = time.perf_counter()
                    info, action = await manager.predict(
                        instruction=instruction,
                        observation=observation,
                        timing=worker_timing,
                    )
                    step_timing["model_predict_ms"] = round((time.perf_counter() - t_model) * 1000, 2)
                    step_timing["worker_build_messages_ms"] = worker_timing.get("worker_build_messages_ms", 0.0)
                    step_timing["worker_api_call_ms"] = worker_timing.get("worker_api_call_ms", 0.0)
                    step_timing["worker_parse_response_ms"] = worker_timing.get("worker_parse_response_ms", 0.0)
                    t_postprocess = time.perf_counter()
                    logger.debug(
                        f"Manager 响应: action={action['action_type']}, info={info}"
                    )

                    if not action.get("thought"):
                        action["thought"] = info.get("plan", "")
                    if not action.get("action_desc"):
                        action["action_desc"] = (
                            f"{action['action_type']}({action.get('args', {})})"
                        )
                except Exception as e:
                    logger.error(f"Manager 调用失败: {e}")
                    append_task_step("manager_error", success_value=False, error_message=str(e))
                    await self._handle_error(
                        session_id, step, history, "manager_error", str(e)
                    )
                    continue

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                # 模型在 UOG 页内接管阶段返回的 done/fail 是局部控制事件，
                # 不是全局 terminate，也不应进入 SafetyGate 或机械臂执行后端。
                local_uog_event = action.get("action_type")
                if local_uog_event in {
                    "uog_subgoal_complete",
                    "uog_subgoal_failed",
                }:
                    local_success = local_uog_event == "uog_subgoal_complete"
                    await manager.report_action_result(success=local_success)
                    if uog_controller is None or uog_decision is None:
                        await finish("failure", "收到UOG局部事件但控制器状态缺失")
                        append_task_step(
                            local_uog_event,
                            success_value=False,
                            error_message="missing UOG controller state",
                        )
                        break

                    await uog_controller.report_action_result(
                        True,
                        uog_decision,
                        executed_action_type=local_uog_event,
                    )
                    await self._notify_progress(
                        session_id=session_id,
                        step_number=step,
                        stage="thinking" if local_success else "failed",
                        data={
                            "message": (
                                (
                                    "页内子任务完成，全部UOG子目标已完成"
                                    if uog_controller.is_complete
                                    else "页内子任务完成，等待PSE重新定位后继续后续子任务"
                                )
                                if local_success
                                else "页内模型报告当前子任务失败"
                            ),
                            "action_type": local_uog_event,
                            "subtask": info.get("subtask"),
                            "subtask_id": info.get("subtask_id"),
                            "uog_control_reason": info.get("uog_control_reason"),
                            "uog_goal_type": info.get("uog_goal_type"),
                            "uog_goal_index": info.get("uog_goal_index"),
                            "uog_goal_count": info.get("uog_goal_count"),
                            "uog_delegate_anchor_page_id": info.get(
                                "uog_delegate_anchor_page_id"
                            ),
                            "uog_remaining_goals": max(
                                0,
                                len(uog_controller.goals)
                                - uog_controller.goal_index,
                            ),
                        },
                    )
                    if uog_controller.is_failed:
                        await finish(
                            "failure",
                            uog_controller.failure_reason or "UOG页内子任务失败",
                        )
                        append_task_step(
                            local_uog_event,
                            success_value=False,
                            error_message=uog_controller.failure_reason,
                        )
                        break

                    last_action = {"action_type": "wait", "args": {}}
                    append_task_step(local_uog_event, success_value=True)
                    continue

                # 5. 安全 Gate
                t_safety = time.perf_counter()
                if safety_gate:
                    gate_result = safety_gate.check(action, step)
                    if gate_result.blocked:
                        trajectory_collector.invalidate_session(
                            session_id, f"安全Gate拦截: {gate_result.reason}"
                        )
                        layer_label = gate_result.layer or "unknown"
                        logger.warning(
                            f"[HSM:{layer_label}] 拦截 step={step}: {gate_result.reason}"
                        )
                        await self._notify_progress(
                            session_id=session_id,
                            step_number=step,
                            stage="safety_blocked",
                            data={
                                "layer": layer_label,
                                "violation_type": gate_result.violation_type,
                                "reason": gate_result.reason,
                            },
                        )
                        await self._save_action(
                            session_id=session_id,
                            step_number=step,
                            action=action,
                            success=False,
                            error_message=f"[HSM:{layer_label}] {gate_result.reason}",
                        )
                        await manager.report_action_result(success=False)
                        if uog_controller is not None and uog_decision is not None:
                            await uog_controller.report_action_result(
                                False,
                                uog_decision,
                            )
                        elif (
                            exploration_controller is not None
                            and uog_decision is not None
                        ):
                            await exploration_controller.report_action_result(
                                session_id,
                                False,
                                uog_decision,
                            )
                        step_timing["safety_gate_ms"] = round((time.perf_counter() - t_safety) * 1000, 2)
                        append_task_step(
                            action.get("action_type", "unknown"),
                            success_value=False,
                            error_message=f"[HSM:{layer_label}] {gate_result.reason}",
                        )
                        if layer_label == "logical":
                            await finish(
                                "failure", f"安全 Gate(L3) 拦截: {gate_result.reason}"
                            )
                            break
                        continue
                step_timing["safety_gate_ms"] = round((time.perf_counter() - t_safety) * 1000, 2)

                action_type = action["action_type"]
                thought = action.get("thought", "")
                action_desc = action.get("action_desc", "")
                model_output_coordinate = None
                if action_type == "click":
                    raw_coordinate = (action.get("args") or {}).get("coordinate")
                    if isinstance(raw_coordinate, (list, tuple)):
                        model_output_coordinate = list(raw_coordinate[:2])

                logger.info(
                    "[Agent] action=%s thought=%s command=%s",
                    action_type,
                    thought,
                    action_desc,
                )

                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="parsed",
                    data={
                        "thought": thought,
                        "action": action_desc,
                        "action_type": action_type,
                        "subtask": info.get("subtask"),
                        "subtask_id": info.get("subtask_id"),
                    },
                )

                # 6. 终止检查
                if action_type == "terminate":
                    step_timing["terminate_decision_ms"] = round((time.perf_counter() - t_postprocess) * 1000, 2)
                    terminate_verified = False
                    if (
                        task_type == "exploration"
                        and step < 10
                        and not info.get("uog_controlled")
                    ):
                        trajectory_collector.invalidate_session(
                            session_id, "终止动作被最小探索步数规则拒绝"
                        )
                        logger.warning(
                            f"探索任务在 step={step} 请求终止，拒绝（最少 10 步）"
                        )
                        await self._reject_terminate(
                            session_id, step, history, manager, "探索仅执行 {step} 步，继续探索"
                        )
                        append_task_step(
                            action_type,
                            success_value=False,
                            error_message="terminate rejected: exploration minimum steps not reached",
                        )
                        continue

                    status = action["args"].get("status", "unknown")

                    if status == "success" and info.get("uog_model_delegated"):
                        terminate_verified = True
                        step_timing["terminate_verifier_provider"] = "uog_model_delegate_done"
                        step_timing["action_verifier_ms"] = 0.0
                        step_timing["action_verifier_valid"] = True
                        step_timing["action_verifier_reason"] = (
                            "目标页已由CV PSE确认，页内任务由模型返回agent.done()"
                        )
                        await manager.report_action_result(success=True)
                        if uog_controller is not None and uog_decision is not None:
                            await uog_controller.report_action_result(
                                True,
                                uog_decision,
                                executed_action_type=action_type,
                            )
                            if uog_controller.is_failed:
                                await finish(
                                    "failure",
                                    uog_controller.failure_reason
                                    or "UOG模型接管阶段失败",
                                )
                                append_task_step(
                                    action_type,
                                    success_value=False,
                                    error_message=uog_controller.failure_reason,
                                )
                                break
                            if not uog_controller.is_complete:
                                append_task_step(action_type, success_value=True)
                                continue
                    elif status == "success" and info.get("uog_controlled"):
                        # UOG已经通过CV PSE逐步验证路径并确认全部子目标。
                        # 不再要求Worker先输出动作，也不调用终止大模型。
                        terminate_verified = True
                        step_timing["terminate_verifier_provider"] = "uog_cv"
                        step_timing["action_verifier_ms"] = 0.0
                        step_timing["action_verifier_valid"] = True
                        step_timing["action_verifier_reason"] = (
                            "UOG路径与目标页面已由CV PSE确认"
                        )
                    elif status == "success":
                        has_executed_action = any(
                            h.get("action_type") in ("click", "double_click", "doubleClick", "dblclick", "swipe")
                            and h.get("success")
                            for h in history
                        )
                        # With an online verifier, an implausible early done can
                        # be rejected and fed back to the model. LLM-only has no
                        # verifier by design: done only stops the agent, while
                        # task success is evaluated by the shared experiment
                        # evaluator after the run.
                        if action_verifier is not None and not has_executed_action:
                            trajectory_collector.invalidate_session(
                                session_id, "未执行成功click就请求终止"
                            )
                            logger.warning(
                                "Worker 在未执行任何 click/swipe 的情况下请求 terminate，拒绝终止"
                            )
                            await self._reject_terminate(
                                session_id,
                                step,
                                history,
                                manager,
                                "未执行任何动作就请求终止",
                            )
                            append_task_step(
                                action_type,
                                success_value=False,
                                error_message="terminate rejected: no prior click/swipe succeeded",
                            )
                            continue

                        try:
                            t_verifier = time.perf_counter()
                            if action_verifier is None:
                                is_valid = True
                                reason = "模型done，仅停止执行；任务结果待统一评价"
                                step_timing["termination_source"] = "model_done"
                            elif selected_terminate_verifier == "qwen":
                                logger.info(
                                    "[TerminateVerifier] running provider=qwen"
                                )
                                is_valid, reason = await action_verifier.verify_task_completion_qwen(
                                    before_frame=frame_before_last_action,
                                    after_frame=frame_data,
                                    instruction=instruction,
                                )
                            elif frame_before_last_action is not None:
                                logger.info("[TerminateVerifier] running provider=doubao")
                                is_valid, reason = await action_verifier.verify(
                                    before_frame=frame_before_last_action,
                                    after_frame=frame_data,
                                    action=history[-1] if history else {},
                                    expected_change=instruction,
                                )
                            else:
                                logger.info("[TerminateVerifier] running provider=doubao")
                                is_valid, reason = await action_verifier.verify_goal_state(
                                    frame=frame_data, instruction=instruction
                                )
                            step_timing["action_verifier_ms"] = round((time.perf_counter() - t_verifier) * 1000, 2)
                            step_timing["action_verifier_valid"] = is_valid
                            step_timing["action_verifier_reason"] = reason
                            step_timing["terminate_verifier_provider"] = (
                                selected_terminate_verifier if action_verifier is not None else "disabled"
                            )
                            logger.info(
                                f"ActionVerifier 结果: valid={is_valid}, reason={reason}"
                            )
                            logger.info(
                                "[TerminateVerifier] final provider=%s valid=%s reason=%s",
                                selected_terminate_verifier if action_verifier is not None else "disabled",
                                is_valid,
                                reason,
                            )
                            if not is_valid:
                                trajectory_collector.invalidate_session(
                                    session_id, f"终止验证失败: {reason}"
                                )
                                logger.warning(
                                    f"Worker 认为完成但验证不通过: {reason}，继续执行"
                                )
                                await self._reject_terminate(
                                    session_id,
                                    step,
                                    history,
                                    manager,
                                    f"终止验证失败: {reason}",
                                )
                                append_task_step(
                                    action_type,
                                    success_value=False,
                                    error_message=f"terminate verification failed: {reason}",
                                )
                                continue
                            terminate_verified = True
                        except Exception as e:
                            step_timing["action_verifier_ms"] = round((time.perf_counter() - t_verifier) * 1000, 2)
                            step_timing["action_verifier_valid"] = True
                            step_timing["action_verifier_reason"] = f"verifier exception, default pass: {e}"
                            logger.error(f"ActionVerifier 验证异常: {e}")

                    collection_candidate = trajectory_collector.finalize_success(
                        session_id=session_id,
                        step_index=step,
                        frame=worker_frame,
                        final_status=status,
                        terminate_verified=terminate_verified,
                        done_action_desc=action_desc,
                    )

                    logger.info(f"任务终止，状态: {status}")
                    await self._notify_progress(
                        session_id=session_id,
                        step_number=step,
                        stage="completed",
                        data={
                            "status": status,
                            "message": f"任务已完成，状态: {status}",
                            "distillation_eligible": collection_candidate is not None,
                            "distillation_candidate_id": (
                                collection_candidate.get("candidate_id")
                                if collection_candidate
                                else None
                            ),
                            "distillation_click_count": (
                                collection_candidate.get("click_count", 0)
                                if collection_candidate
                                else 0
                            ),
                            "distillation_wait_count": (
                                collection_candidate.get("wait_count", 0)
                                if collection_candidate
                                else 0
                            ),
                            "action_verifier_valid": step_timing.get(
                                "action_verifier_valid"
                            ),
                            "action_verifier_reason": step_timing.get(
                                "action_verifier_reason"
                            ),
                            "action_verifier_provider": step_timing.get(
                                "terminate_verifier_provider"
                            ),
                        },
                    )
                    await finish(
                        final_status=status,
                        reason=None,
                        terminal_progress_already_sent=True,
                    )
                    append_task_step(action_type, success_value=(status == "success"))
                    break

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                # 7. 执行动作
                screen_action_types = ("click", "double_click", "doubleClick", "dblclick", "swipe")
                if action_type in screen_action_types:
                    frame_before_last_action = frame_data
                    last_action = action

                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="executing",
                    data={"message": f"正在执行: {action_desc}"},
                )

                # ROI 坐标映射
                if self._current_roi_info and action_type in screen_action_types:
                    coord = action["args"].get("coordinate")
                    if coord and len(coord) >= 2:
                        action["args"]["coordinate"] = self._remap_roi_coordinate(coord)
                step_timing["action_postprocess_ms"] = round((time.perf_counter() - t_postprocess) * 1000, 2)

                t_execute = time.perf_counter()
                success, error_msg = await execution_backend.execute(
                    action=action,
                    step_number=step,
                    session_id=session_id,
                    connection_manager=self.connection_manager,
                    operation_manager=self.operation_manager,
                )
                step_timing["physical_action_ms"] = round((time.perf_counter() - t_execute) * 1000, 2)

                trajectory_collector.record_executed_action(
                    session_id=session_id,
                    step_index=step,
                    action_type=action_type,
                    frame=worker_frame,
                    coordinate=model_output_coordinate,
                    success=success,
                )

                # 8. 保存动作记录
                t_save_notify = time.perf_counter()
                await self._save_action(
                    session_id=session_id,
                    step_number=step,
                    action=action,
                    success=success,
                    error_message=error_msg,
                )

                await manager.report_action_result(success=success)
                if uog_controller is not None and uog_decision is not None:
                    if uog_decision.action_type == "delegate":
                        controller_success = success and action_type == "click"
                    else:
                        controller_success = (
                            success
                            and action_type == uog_decision.action_type
                        )
                    await uog_controller.report_action_result(
                        controller_success,
                        uog_decision,
                        executed_action_type=action_type,
                    )
                elif (
                    exploration_controller is not None
                    and uog_decision is not None
                ):
                    controller_success = (
                        success
                        and action_type == uog_decision.action_type
                    )
                    await exploration_controller.report_action_result(
                        session_id,
                        controller_success,
                        uog_decision,
                    )

                await self._notify_progress(
                    session_id=session_id,
                    step_number=step,
                    stage="executed",
                    data={
                        "success": success,
                        "error_message": error_msg,
                        "message": f"{'✓ ' if success else '✗ '}{action_desc}",
                    },
                )

                history.append({
                    "step": step,
                    "action_type": action_type,
                    "description": action_desc,
                    "success": success,
                    "args": action.get("args", {}),
                })
                step_timing["save_and_notify_ms"] = round((time.perf_counter() - t_save_notify) * 1000, 2)

                if await self._check_cancelled(session_id):
                    await finish("failure", "用户取消了测试")
                    break

                # 9. 等待屏幕更新
                t_wait = time.perf_counter()
                if action_type in screen_action_types:
                    await asyncio.sleep(1.5)
                else:
                    await asyncio.sleep(0.5)
                step_timing["screen_wait_ms"] = round((time.perf_counter() - t_wait) * 1000, 2)
                append_task_step(action_type, success_value=success, error_message=error_msg)

            logger.info("[Task] 测试完成 steps=%s", len(history))

            if len(history) >= max_steps:
                await finish("failure", "达到最大步数限制")

        except asyncio.CancelledError:
            logger.warning("测试执行协程被取消（可能由RQ2超时触发）")
            await finish("failure", "任务超时或执行被取消")
            raise
        except Exception as e:
            logger.error(f"测试执行异常: {e}", exc_info=True)
            await finish("failure", f"执行异常: {str(e)}")
        finally:
            if exploration_controller is not None:
                await exploration_controller.flush_pending()
                await exploration_controller.stop(
                    session_id,
                    cancel_manager=False,
                )
            trajectory_collector.abandon_session(session_id)
            step_loop_wall_ms = (time.perf_counter() - step_loop_start) * 1000
            action_counts: dict[str, int] = {}
            for item in task_steps:
                item_action_type = item.get("action_type", "unknown")
                action_counts[item_action_type] = action_counts.get(item_action_type, 0) + 1

            summary = {
                "task_total_ms": round((time.perf_counter() - test_start) * 1000, 2),
                "task_init_ms": round(task_init_ms, 2),
                "step_loop_wall_ms": round(step_loop_wall_ms, 2),
                "step_total_sum_ms": round(sum(item.get("step_total_ms", 0) for item in task_steps), 2),
                "target_resolve_total_ms": round(target_resolve_ms, 2),
                "navigator_init_ms": round(navigator_init_ms, 2),
                "navigator_find_paths_total_ms": round(sum(item.get("navigator_find_paths_ms", 0) for item in task_steps), 2),
                "planned_path_found_count": sum(1 for item in task_steps if item.get("planned_path_found")),
                "pse_total_ms": round(sum(item.get("pse_estimate_ms", 0) for item in task_steps), 2),
                "uog_controller_total_ms": round(
                    sum(item.get("uog_controller_ms", 0) for item in task_steps),
                    2,
                ),
                "local_context_total_ms": round(sum(item.get("local_context_build_ms", 0) for item in task_steps), 2),
                "uitars_total_ms": round(sum(item.get("model_predict_ms", 0) for item in task_steps), 2),
                "uitars_api_total_ms": round(sum(item.get("worker_api_call_ms", 0) for item in task_steps), 2),
                "physical_action_total_ms": round(
                    sum(
                        item.get("physical_action_ms", 0)
                        + item.get("parking_physical_action_ms", 0)
                        for item in task_steps
                    ),
                    2,
                ),
                "screen_wait_total_ms": round(sum(item.get("screen_wait_ms", 0) for item in task_steps), 2),
                "action_verifier_total_ms": round(sum(item.get("action_verifier_ms", 0) for item in task_steps), 2),
                "task_finish_ms": round(task_finish_ms, 2),
                "step_count": len(task_steps),
                "action_counts": action_counts,
                "uog_state": (
                    exploration_controller.state_summary(session_id)
                    if exploration_controller is not None
                    else (
                        uog_controller.state_summary()
                        if uog_controller is not None
                        else None
                    )
                ),
            }
            record_task_timing(
                "task_done",
                session_id=session_id,
                instruction=instruction,
                status=task_final_status,
                reason=task_final_reason,
                summary=summary,
                steps=task_steps,
            )
            if run_timing is not None:
                init_parent = run_timing.initialization_span_id
                if navigator_init_ms > 0:
                    run_timing.record_module(
                        "navigator_init",
                        navigator_init_ms,
                        parent_span_id=init_parent,
                        parent_module="task_initialization",
                        metadata={"timing_source": "manager_monotonic_timer"},
                    )
                if target_resolve_ms > 0:
                    run_timing.record_module(
                        "target_resolve",
                        target_resolve_ms,
                        parent_span_id=init_parent,
                        parent_module="task_initialization",
                        metadata={"timing_source": "manager_monotonic_timer"},
                    )
                if task_finish_ms > 0:
                    run_timing.record_module(
                        "task_finish",
                        task_finish_ms,
                        metadata={"timing_source": "manager_monotonic_timer"},
                    )
                run_timing.ingest_uitars_steps(task_steps)
                run_timing.stage_terminal(
                    task_final_status,
                    task_final_reason,
                    extra={
                        "legacy_summary": summary,
                        "current_page_id": current_page_id,
                    },
                )

    async def _reject_terminate(
        self,
        session_id: str,
        step: int,
        history: list,
        manager,
        reason: str,
    ):
        """拒绝终止请求，记录 replan 动作并继续。"""
        history.append({
            "step": step,
            "action_type": "replan",
            "description": reason,
            "success": False,
            "args": {},
        })
        await self._save_action(
            session_id=session_id,
            step_number=step,
            action={
                "action_type": "replan",
                "args": {"text": reason},
                "thought": reason,
                "action_desc": "replan",
            },
            success=False,
            error_message=f"ActionVerifier: {reason}",
        )
        await manager.report_action_result(success=False)

    def _create_execution_backend(self, mode: str, noise_level_mm: int):
        """创建执行后端"""
        if mode == "oracle":
            from utils.execution_backend import OracleBackend

            return OracleBackend()
        else:
            from utils.execution_backend import PhysicalBackend

            return PhysicalBackend(noise_level_mm=noise_level_mm)

    @staticmethod
    def _resize_frame_for_worker(frame_data: bytes, max_size: int = 672) -> bytes:
        """将帧缩放为更小的尺寸以减少 vision token。"""
        from PIL import Image
        import io

        with Image.open(io.BytesIO(frame_data)) as img:
            width, height = img.size
            scale = min(max_size / width, max_size / height, 1.0)
            if scale < 1.0:
                new_size = (int(width * scale), int(height * scale))
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            output = io.BytesIO()
            img.convert("RGB").save(output, format="JPEG", quality=85)
            return output.getvalue()

    async def _get_latest_frame(self) -> Optional[bytes]:
        if self.connection_manager.latest_frame is None:
            logger.warning("没有可用的屏幕帧")
            return None

        self._current_roi_info = None

        try:
            from database.models.settings import TestSettings
            from sqlalchemy import select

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
            else:
                return _get_raw_frame(self.connection_manager.latest_frame)

        except Exception as e:
            logger.error(f"获取 ROI 帧失败: {e}")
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

        new_x = original_4000 / 4
        new_y = original_3000 / 3
        return [new_x, new_y]

    async def _query_historical_success_rate(self, task_type: str) -> Optional[float]:
        """查询同任务类型的历史成功率"""
        from database.models.llm_test import LLMTestSession

        async with self.db_session_factory() as db:
            result = await db.execute(
                select(LLMTestSession.final_status)
                .where(
                    LLMTestSession.task_type == task_type,
                    LLMTestSession.final_status.isnot(None),
                )
            )
            rows = result.all()
            if not rows:
                return None

            total = len(rows)
            success_count = sum(1 for row in rows if row[0] == "success")
            rate = success_count / total
            logger.info(
                f"[HistoricalSuccess] task_type={task_type}: "
                f"{success_count}/{total} = {rate:.2f}"
            )
            return rate

    async def _check_screen_health(self, frame: bytes) -> bool:
        try:
            from agno.media import Image

            result = await error_screen_agent.arun(images=[Image(content=frame)])
            return str(result.content).strip() == "black"
        except Exception as e:
            logger.warning(f"屏幕健康检查失败: {e}")
            return False

    async def _create_session(
        self,
        session_id: str,
        instruction: str,
        enable_knowledge: bool = False,
        enable_safety: bool = False,
        execution_mode: str = "physical",
        noise_level_mm: int = 0,
        task_type: str = "atomic",
    ):
        from database.models.llm_test import LLMTestSession

        async with self.db_session_factory() as db:
            session = LLMTestSession(
                session_id=session_id,
                user_instruction=instruction,
                status="running",
                task_type=task_type,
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
                component_name=action["args"].get("component")
                if action.get("args")
                else None,
                coordinate=action["args"].get("coordinate")
                if action.get("args")
                else None,
                success=success,
                error_message=error_message,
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
        chat_session_id: Optional[str] = None,
        visited_states: Optional[list] = None,
        visited_transitions: Optional[list] = None,
        direct_mode: bool = False,
        use_distilled: bool = False,
        model_size: Optional[str] = None,
    ):
        self.agent_s_factory.release_manager(
            session_id,
            direct_mode=direct_mode,
            use_distilled=use_distilled,
            model_size=model_size,
        )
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
                session.failure_reason = reason
                session.completed_at = datetime.utcnow()
                await db.commit()

        await self.todo_list_manager.update_session_status(
            session_id=session_id,
            status="completed" if final_status == "success" else "failed",
        )

        logger.info(f"会话 {session_id} 已结束: {final_status}")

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
            for connection in self.connection_manager.active_connections:
                try:
                    await connection.send_text(
                        json.dumps(notification, ensure_ascii=False)
                    )
                except Exception as e:
                    logger.error(f"发送进度通知失败: {e}")
        except Exception as e:
            logger.error(f"通知进度失败: {e}")

    async def _handle_error(
        self,
        session_id: str,
        step: int,
        history: list,
        error_type: str,
        error_message: str,
    ):
        logger.error(f"步骤 {step} 发生错误 ({error_type}): {error_message}")
        get_real_trajectory_collector().invalidate_session(
            session_id, f"运行步骤错误: {error_type}"
        )
        await self._notify_progress(
            session_id=session_id,
            step_number=step,
            stage="error",
            data={"error_type": error_type, "error_message": error_message},
        )


# 全局实例
_uitars_test_manager: Optional[UITARSTestManager] = None


def get_uitars_test_manager() -> Optional[UITARSTestManager]:
    return _uitars_test_manager


def set_uitars_test_manager(manager: UITARSTestManager):
    global _uitars_test_manager
    _uitars_test_manager = manager
