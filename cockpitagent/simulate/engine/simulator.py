"""模拟引擎：复用真实系统的 Thin Manager + Safety Gate + Oracle 链路

Phase 0 重构后：
- 不再依赖 PageStateEstimator / KnowledgeRetriever / Navigator / TargetResolver
- 直接注入 context.md 作为语义上下文
- 与真实系统使用相同的 AgentSManager.predict() + Safety Gate.check() + OracleBackend.execute()
"""
import io
import logging
import uuid
from typing import Optional

from agents.page_state_estimator import PageStateEstimator
from agents.uog_context_injector import UOGContextInjector
from agents.agent_s_manager import AgentSManagerFactory
from agents.navigator import Navigator
from agents.safety_gate import HierarchicalSafetyGate, SafetyCheckResult
from agents.target_resolver import TargetResolver
from agents.uog_task_controller import UOGTaskController
from config.settings import EXPERIMENTAL_DIRECT_WORKER
from database.base import async_session
from simulate.engine.pse_uog_initializer import PSEUOGInitializer
from simulate.engine.step_timer import StepTimer
from utils.context_loader import get_context_text
from utils.execution_backend import OracleBackend

logger = logging.getLogger(__name__)


# ===== Worker 输入压缩工具 =====

def _resize_frame_for_worker(frame: bytes, resize_ratio: float = 1.0) -> bytes:
    """按比例缩放截图以减少 vision token 消耗。

    Args:
        frame: JPEG 字节
        resize_ratio: 1.0=原图, 0.75=缩到75%, 0.5=缩到50%
    """
    if resize_ratio >= 1.0:
        return frame
    try:
        from PIL import Image

        with Image.open(io.BytesIO(frame)) as img:
            w, h = img.size
            new_size = (max(1, int(w * resize_ratio)), max(1, int(h * resize_ratio)))
            img_resized = img.resize(new_size, Image.LANCZOS)
            buf = io.BytesIO()
            img_resized.save(buf, format="JPEG", quality=85)
            new_bytes = buf.getvalue()
            logger.info(
                f"[Resize] {w}×{h} → {new_size[0]}×{new_size[1]} "
                f"({len(frame)//1024}KB → {len(new_bytes)//1024}KB, ratio={resize_ratio})"
            )
            return new_bytes
    except Exception as e:
        logger.warning(f"[SimulateSession] 图片缩放失败，使用原图: {e}")
        return frame


class SimulateSession:
    """模拟会话（连续模式使用）

    Phase 0 简化组件链：
    - AgentSManager: thin Manager + Worker
    - HierarchicalSafetyGate: 三层安全检查
    - OracleBackend: 模拟执行
    """

    def __init__(
        self,
        session_id: str,
        instruction: str,
        device_id: str = "default",
        enable_safety: bool = True,
        task_type: str = "atomic",
        direct_mode: bool = False,
        model_size: str = "7B",
        enable_context: bool = False,
        enable_pse: bool = False,
        enable_local_context: bool = False,
        enable_uog_controller: bool = False,
        resize_ratio: float = 0.5,
    ):
        self.session_id = session_id
        self.instruction = instruction
        self.device_id = device_id
        self.enable_safety = enable_safety
        self.task_type = task_type
        self.direct_mode = direct_mode
        self.model_size = model_size
        self.enable_context = enable_context
        self.is_hybrid_model_strategy = (
            model_size.lower().replace("_", "-") in {
                "doubao-distilled-2b",
                "quantized-distilled-2b",
            }
        )
        # Hybrid routing depends on UOG's navigation/in-page phase boundary.
        # Enforce it server-side as well as in the simulator UI.
        self.enable_uog_controller = (
            enable_uog_controller or self.is_hybrid_model_strategy
        )
        # UOG控制模式必须由PSE观测真实页面，但不会把PSE/UOG上下文注入模型。
        self.enable_pse = enable_pse or self.enable_uog_controller
        self.enable_local_context = (
            enable_local_context and not self.enable_uog_controller
        )
        self.resize_ratio = resize_ratio
        self.step_number = 0
        self.history: list[dict] = []

        self.manager_factory: Optional[AgentSManagerFactory] = None
        self.safety_gate: Optional[HierarchicalSafetyGate] = None
        self.oracle_backend = OracleBackend(delay_sec=0)

        # Phase-3 组件（按需初始化）
        self.page_state_estimator: Optional[PageStateEstimator] = None
        self.uog_context_injector: Optional[UOGContextInjector] = None
        self.current_page_id: Optional[str] = None
        self._last_action: dict = {"action_type": "click"}
        self._navigator: Optional[Navigator] = None
        self.target_page_id: Optional[str] = None
        self.target_page_name: Optional[str] = None
        self.uog_controller: Optional[UOGTaskController] = None

    async def init_components(self):
        """初始化精简后的组件。"""
        # 1. AgentSManager（工厂自动创建 UITARSWorker）
        self.manager_factory = AgentSManagerFactory(
            direct_mode=self.direct_mode,
            model_size=self.model_size,
        )
        manager = self.manager_factory.get_manager(self.session_id)
        manager.reset()

        # 2. Safety Gate（三层：Physical / Behavior / Logical）
        if self.enable_safety:
            self.safety_gate = HierarchicalSafetyGate(
                task_type=self.task_type,
                enable_physical=True,
                enable_behavior=True,
                enable_logical=True,
            )

        # 3. Phase-3 PSE + UOG 局部上下文（按需）
        if self.enable_pse or self.enable_local_context or self.enable_uog_controller:
            try:
                initializer = PSEUOGInitializer(async_session, device_id=self.device_id)
                self.page_state_estimator, self.uog_context_injector = await initializer.initialize()
                logger.info(
                    f"[SimulateSession] PSE/UOG 已初始化: "
                    f"pse={self.enable_pse}, local_context={self.enable_local_context}"
                )
            except Exception as e:
                logger.warning(f"[SimulateSession] PSE/UOG 初始化失败: {e}")
                self.page_state_estimator = None
                self.uog_context_injector = None

        # 4. 路径规划组件。UOG控制模式复用完整任务状态机；旧局部上下文
        # 模式仍保留用于历史消融实验。
        if self.enable_local_context or self.enable_uog_controller:
            try:
                self._navigator = Navigator(async_session, device_id=self.device_id)
            except Exception as e:
                logger.warning(f"[SimulateSession] Navigator 初始化失败: {e}")
                self._navigator = None

            try:
                resolver = TargetResolver(
                    async_session,
                    device_id=self.device_id,
                    allow_llm_fallback=not self.enable_uog_controller,
                )
                if self.enable_uog_controller and self._navigator is not None:
                    self.uog_controller = UOGTaskController(
                        resolver=resolver,
                        navigator=self._navigator,
                    )
                    logger.info(
                        "[SimulateSession] 完整UOG控制器已初始化，等待首帧PSE"
                    )
                    resolution = None
                else:
                    resolution = await resolver.resolve(
                        instruction=self.instruction,
                        current_page_id=None,
                        top_k=1,
                    )
                if (
                    resolution is not None
                    and resolution.sub_goals
                    and resolution.sub_goals[0].candidates
                ):
                    self.target_page_id = resolution.sub_goals[0].candidates[0].page_id
                    self.target_page_name = resolution.sub_goals[0].candidates[0].page_name
                    logger.info(
                        f"[SimulateSession] 任务目标: {self.instruction} -> {self.target_page_id}"
                    )
            except Exception as e:
                logger.warning(f"[SimulateSession] TargetResolver 解析失败: {e}")

        logger.info(
            f"[SimulateSession] 组件初始化完成: session={self.session_id} "
            f"direct={self.direct_mode} model_size={self.model_size} "
            f"pse={self.enable_pse} local_context={self.enable_local_context} "
            f"uog_controller={self.enable_uog_controller}"
        )

    async def run_step(self, roi_frame: bytes) -> dict:
        """执行单步模拟（带计时）。

        链路：
        1. context.md 注入
        2. AgentSManager.predict() → (info, action)
        3. Safety Gate.check() → 安全检查
        4. OracleBackend.execute() → 模拟执行
        5. manager.report_action_result() → 反馈结果
        """
        self.step_number += 1
        timer = StepTimer(step_number=self.step_number, session_id=self.session_id)

        logger.info(f"\n{'='*60}")
        logger.info(f"[SimulateSession] Step {self.step_number}")
        logger.info(f"{'='*60}")

        # 1. 加载 context.md（可由开关控制）
        with timer.measure("context_load_ms"):
            try:
                context_text = get_context_text() if self.enable_context else ""
            except Exception as e:
                logger.warning(f"[Context] 加载失败: {e}")
                context_text = ""

        # 2. PSE 页面估计（用原图，不压缩——CV 匹配需要保留细节）
        # 页内模型接管期间，新截图直接交给模型，不在模型点击之间运行PSE。
        observed_page_id = None if self.enable_pse else self.current_page_id
        run_pse_this_step = (
            self.enable_pse
            and self.page_state_estimator is not None
            and (
                self.uog_controller is None
                or self.uog_controller.should_run_pse_before_next_action
            )
        )
        if run_pse_this_step:
            with timer.measure("pse_estimate_ms"):
                await self.page_state_estimator.estimate(roi_frame, self._last_action)
                observed_page_id = self.page_state_estimator.get_most_likely_page()
                if observed_page_id:
                    self.current_page_id = observed_page_id
                    logger.info(f"[PSE] 当前页面: {observed_page_id}")

        # 本帧识别失败时必须把 None 交给 UOG，不能复用上一帧缓存页面。
        # self.current_page_id 只保存最近一次确认页面，供状态展示等场景使用。
        current_page_id = observed_page_id

        # 2.5 完整UOG控制：首帧完成目标解析，后续帧验证上一步转移。
        uog_decision = None
        if self.enable_uog_controller and self.uog_controller is not None:
            with timer.measure("uog_controller_ms"):
                if not self.uog_controller.started:
                    await self.uog_controller.start(
                        self.instruction,
                        current_page_id,
                    )
                elif run_pse_this_step:
                    await self.uog_controller.observe_page(current_page_id)
                if self.uog_controller.has_no_plan:
                    # Do not inject a synthetic UOG action.  With no reliable
                    # route, the existing manager/model pipeline handles the
                    # original instruction normally.
                    uog_decision = None
                else:
                    uog_decision = self.uog_controller.next_action()
            logger.info(
                "[UOGController] phase=%s action=%s expected=%s path_step=%s",
                self.uog_controller.phase.value,
                uog_decision.action_type if uog_decision else "normal_model",
                uog_decision.expected_page_id if uog_decision else None,
                uog_decision.path_step if uog_decision else 0,
            )

        # 3. UOG 局部上下文（基于 PSE 估算的 page_id，需要在 frame resize 前做，因为不需要 frame）
        local_context = None
        planned_path = None
        if (
            self.enable_local_context
            and self._navigator is not None
            and self.target_page_id is not None
            and current_page_id is not None
        ):
            with timer.measure("navigator_plan_ms"):
                try:
                    paths = await self._navigator.find_paths(
                        start_page_id=current_page_id,
                        target_page_id=self.target_page_id,
                        top_k=1,
                    )
                    if paths:
                        planned_path = paths[0]
                        logger.info(f"[Navigator] 计划路径: {' -> '.join(planned_path['path'])}")
                except Exception as e:
                    logger.warning(f"[SimulateSession] 路径规划失败: {e}")

        if self.enable_local_context and self.uog_context_injector is not None and current_page_id:
            with timer.measure("uog_build_ms"):
                local_context = await self.uog_context_injector.build(
                    page_id=current_page_id,
                    device_id=self.device_id,
                    instruction=self.instruction,
                    target_page_id=self.target_page_id,
                    planned_path=planned_path,
                )
                if local_context:
                    logger.info(f"[LocalContext] 已构建 ({len(local_context)} 字符)")

        # 4. Frame 压缩（比例缩放，减少 vision token）
        with timer.measure("frame_resize_ms"):
            worker_frame = _resize_frame_for_worker(roi_frame, resize_ratio=self.resize_ratio)
            if self.resize_ratio < 1.0:
                original_size = len(roi_frame)
                worker_size = len(worker_frame)
                logger.info(
                    f"[SimulateSession] Worker 截图压缩: "
                    f"{original_size // 1024}KB → {worker_size // 1024}KB "
                    f"(ratio={self.resize_ratio})"
                )

        # 5. Manager 决策
        manager = self.manager_factory.get_manager(self.session_id)
        display_model_id = {
            "doubao-distilled-2b": "Distilled-2B + Doubao",
            "quantized-distilled-2b": "Distilled-2B + UI-TARS-7B-AWQ",
        }.get(self.model_size.lower().replace("_", "-"), manager.worker.model_id)

        observation = {
            "screenshot": worker_frame,
            "context_text": context_text if not local_context else "",
            "local_context": local_context,
            "history": self.history,
        }
        if uog_decision is not None:
            observation["uog_action"] = uog_decision.to_dict()

        try:
            worker_timing: dict = {}
            with timer.measure("manager_predict_ms"):
                info, action = await manager.predict(
                    instruction=self.instruction,
                    observation=observation,
                    timing=worker_timing,
                )
            # 将 Worker 内部细粒度计时复制回 StepTimer
            timer.record("worker_build_messages_ms", worker_timing.get("worker_build_messages_ms", 0.0))
            timer.record("worker_api_call_ms", worker_timing.get("worker_api_call_ms", 0.0))
            timer.record("worker_parse_response_ms", worker_timing.get("worker_parse_response_ms", 0.0))
            logger.info(
                f"[Manager] plan={info.get('plan', '')}, "
                f"action={action['action_type']}"
            )
        except Exception as e:
            logger.error(f"[Manager] predict 失败: {e}", exc_info=True)
            info = {"plan": "", "error": str(e)}
            action = {
                "action_type": "wait",
                "args": {"time": 1.0},
                "thought": f"Manager 调用失败: {e}",
                "action_desc": "wait()",
                "raw_response": "",
            }
            # 即使 predict 失败，也尝试记录 model_id
            try:
                info["model_id"] = display_model_id
            except Exception:
                info["model_id"] = "unknown"

        # 3. Safety Gate
        gate_result: Optional[SafetyCheckResult] = None
        local_uog_events = {"uog_subgoal_complete", "uog_subgoal_failed"}
        if self.safety_gate and action["action_type"] not in (
            "wait",
            "replan",
            *local_uog_events,
        ):
            with timer.measure("safety_gate_check_ms"):
                gate_result = self.safety_gate.check(action, self.step_number)
            if gate_result.blocked:
                logger.warning(
                    f"[SafetyGate] 拦截: layer={gate_result.layer}, "
                    f"reason={gate_result.reason}"
                )
                await manager.report_action_result(success=False)
                if self.uog_controller is not None and uog_decision is not None:
                    await self.uog_controller.report_action_result(
                        False,
                        uog_decision,
                    )
                timing = timer.finish()
                return {
                    "step": self.step_number,
                    "action": action,
                    "manager_info": info,
                    "safety_gate": {
                        "blocked": True,
                        "layer": gate_result.layer,
                        "reason": gate_result.reason,
                    },
                    "success": False,
                    "session_id": self.session_id,
                    "blocked_by_safety": True,
                    "model_id": display_model_id,
                    "raw_response": action.get("raw_response", ""),
                    "timing": timing.to_dict(),
                    "uog_state": self.uog_controller.state_summary()
                    if self.uog_controller
                    else None,
                }
            else:
                logger.info("[SafetyGate] 通过")

        # 4. Oracle 执行
        if action["action_type"] in local_uog_events:
            success = action["action_type"] == "uog_subgoal_complete"
            error = None if success else "页内模型报告当前子任务失败"
            logger.info(
                "[UOGController] 局部控制事件: %s（不执行Oracle）",
                action["action_type"],
            )
        else:
            try:
                with timer.measure("oracle_execute_ms"):
                    success, error = await self.oracle_backend.execute(
                        action=action,
                        step_number=self.step_number,
                        session_id=self.session_id,
                        connection_manager=None,
                        operation_manager=None,
                    )
                if error:
                    logger.warning(f"[Oracle] 执行警告: {error}")
            except Exception as e:
                logger.error(f"[OracleBackend] 执行异常: {e}")
                success = False

        # 5. 向 Manager 报告执行结果
        with timer.measure("report_result_ms"):
            try:
                await manager.report_action_result(success=success)
            except Exception as e:
                logger.warning(f"[Manager] report_action_result 失败: {e}")
            if self.uog_controller is not None and uog_decision is not None:
                # locate找不到元素会把UOG要求的click变成wait，不能把Oracle
                # 对wait的成功误认为路径动作成功。
                if uog_decision.action_type == "delegate":
                    controller_success = (
                        action.get("action_type") in local_uog_events
                        or (success and action.get("action_type") == "click")
                    )
                else:
                    controller_success = (
                        success and action.get("action_type") == uog_decision.action_type
                    )
                await self.uog_controller.report_action_result(
                    controller_success,
                    uog_decision,
                    executed_action_type=action.get("action_type"),
                )

        # 6. 更新历史与 _last_action
        self._last_action = (
            {"action_type": "wait", "args": {}}
            if action["action_type"] in local_uog_events
            else {
                "action_type": action["action_type"],
                "args": action.get("args", {}),
            }
        )
        step_record = {
            "step": self.step_number,
            "action_type": action["action_type"],
            "args": action.get("args", {}),
            "thought": action.get("thought", ""),
            "action_desc": action.get("action_desc", ""),
            # 与真实系统对齐：Worker._build_messages 的历史行读取 h["description"]，
            # 缺失会导致 simulate 侧 prompt 历史描述丢失。
            "description": action.get("action_desc", ""),
            "success": success,
        }
        self.history.append(step_record)

        timing = timer.finish()
        result = {
            "step": self.step_number,
            "action": action,
            "manager_info": info,
            "safety_gate": {
                "blocked": gate_result.blocked if gate_result else False,
                "layer": gate_result.layer if gate_result else None,
                "reason": gate_result.reason if gate_result else None,
            } if gate_result else None,
            "success": success,
            "session_id": self.session_id,
            "blocked_by_safety": False,
            "model_id": display_model_id,
            "raw_response": action.get("raw_response", ""),
            "timing": timing.to_dict(),
            "uog_state": self.uog_controller.state_summary()
            if self.uog_controller
            else None,
        }

        logger.info(
            f"[SimulateSession] Step {self.step_number} 完成 "
            f"(total={timing.total_step_ms:.1f}ms, "
            f"model={display_model_id}, "
            f"model_overhead={timing.model_overhead_ms:.1f}ms, "
            f"api={timing.worker_api_call_ms:.1f}ms)"
        )
        return result

    def reset(self):
        """重置会话状态"""
        self.step_number = 0
        self.history.clear()
        self.current_page_id = None
        self._last_action = {"action_type": "click"}

        if self.safety_gate:
            self.safety_gate.reset()
        if self.page_state_estimator:
            self.page_state_estimator.reset()
        if self.manager_factory:
            manager = self.manager_factory.get_manager(self.session_id)
            manager.reset()
        if self.uog_controller:
            self.uog_controller.reset()
        logger.info(f"[SimulateSession] 已重置: session={self.session_id}")

    def get_state_summary(self) -> dict:
        """获取会话状态摘要"""
        sg_stats = {}
        if self.safety_gate:
            sg_stats = self.safety_gate.stats()
        return {
            "session_id": self.session_id,
            "instruction": self.instruction,
            "step_number": self.step_number,
            "history_length": len(self.history),
            "safety_gate_stats": sg_stats,
            "uog_state": self.uog_controller.state_summary()
            if self.uog_controller
            else None,
        }


class SimulatorEngine:
    """模拟引擎（管理多个会话）"""

    def __init__(self):
        self.sessions: dict[str, SimulateSession] = {}

    async def create_session(
        self,
        instruction: str,
        device_id: str = "default",
        enable_safety: bool = True,
        task_type: str = "atomic",
        direct_mode: bool = False,
        model_size: str = "7B",
        enable_context: bool = False,
        enable_pse: bool = False,
        enable_local_context: bool = False,
        enable_uog_controller: bool = False,
        resize_ratio: float = 0.5,
    ) -> str:
        """创建新会话（连续模式）"""
        session_id = str(uuid.uuid4())[:8]
        session = SimulateSession(
            session_id,
            instruction,
            device_id=device_id,
            enable_safety=enable_safety,
            task_type=task_type,
            direct_mode=direct_mode or EXPERIMENTAL_DIRECT_WORKER,
            model_size=model_size,
            enable_context=enable_context,
            enable_pse=enable_pse,
            enable_local_context=enable_local_context,
            enable_uog_controller=enable_uog_controller,
            resize_ratio=resize_ratio,
        )
        await session.init_components()
        self.sessions[session_id] = session

        logger.info(
            f"[SimulatorEngine] 会话创建: session_id={session_id}, "
            f"instruction={instruction}, direct={direct_mode or EXPERIMENTAL_DIRECT_WORKER}, "
            f"model_size={model_size}, context={enable_context}, "
            f"pse={enable_pse}, local_context={enable_local_context}, "
            f"uog_controller={enable_uog_controller}"
        )
        return session_id

    async def run_single_step(
        self,
        roi_frame: bytes,
        instruction: str,
        device_id: str = "default",
        enable_safety: bool = True,
        task_type: str = "atomic",
        direct_mode: bool = False,
        model_size: str = "7B",
        enable_context: bool = False,
        enable_pse: bool = False,
        enable_local_context: bool = False,
        enable_uog_controller: bool = False,
        resize_ratio: float = 0.5,
    ) -> dict:
        """单步模式（无状态保留，每次独立）"""
        session = SimulateSession(
            "single",
            instruction,
            device_id=device_id,
            enable_safety=enable_safety,
            task_type=task_type,
            direct_mode=direct_mode or EXPERIMENTAL_DIRECT_WORKER,
            model_size=model_size,
            enable_context=enable_context,
            enable_pse=enable_pse,
            enable_local_context=enable_local_context,
            enable_uog_controller=enable_uog_controller,
            resize_ratio=resize_ratio,
        )
        await session.init_components()
        return await session.run_step(roi_frame)

    async def run_continuous_step(self, session_id: str, roi_frame: bytes) -> Optional[dict]:
        """连续模式下一步"""
        session = self.sessions.get(session_id)
        if not session:
            logger.warning(f"[SimulatorEngine] 会话不存在: {session_id}")
            return None
        return await session.run_step(roi_frame)

    def get_session(self, session_id: str) -> Optional[SimulateSession]:
        return self.sessions.get(session_id)

    def release_session(self, session_id: str):
        session = self.sessions.pop(session_id, None)
        if session and session.manager_factory:
            session.manager_factory.release_manager(session_id)
        logger.info(f"[SimulatorEngine] 会话释放: {session_id}")

    def list_sessions(self) -> list[dict]:
        return [
            {
                "session_id": sid,
                "instruction": s.instruction,
                "step_number": s.step_number,
            }
            for sid, s in self.sessions.items()
        ]


# 向后兼容别名
Simulator = SimulatorEngine
