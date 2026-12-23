"""Agent S 风格的 Thin Manager

Phase 0 重构后职责：
- 作为 UITARSWorker 的轻量 wrapper，不引入额外 LLM 调用。
- 维护历史记录和失败计数（用于状态跟踪，不做循环检测）。
- 通过 EXPERIMENTAL_DIRECT_WORKER 开关支持直接 Worker 模式。

循环检测已统一下沉到 LogicalSafetyGate（30px 阈值）。
"""
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from agents.uitars_worker import UITARSActionOutput
from utils.timing_collector import timed

logger = logging.getLogger(__name__)

HYBRID_MODEL_STRATEGIES = {
    "doubao_distilled_2b": "doubao",
    "quantized_distilled_2b": "quantized",
}


@dataclass
class SubTask:
    """子任务（保留以兼容旧 import，当前不再使用）"""

    id: int
    description: str
    expected_state: Optional[str] = None
    completed: bool = False
    success: Optional[bool] = None


@dataclass
class ManagerState:
    """Manager 运行时状态（精简版）"""

    visited_states: list[str] = field(default_factory=list)
    action_history: list[dict] = field(default_factory=list)
    consecutive_failures: int = 0
    total_steps: int = 0

    def record_action(self, action_type: str, coordinate: Optional[list]):
        """记录动作，用于历史追踪"""
        self.total_steps += 1

    def record_state(self, state: str):
        """记录访问过的页面状态"""
        if state and state not in self.visited_states:
            self.visited_states.append(state)


class AgentSManager:
    """精简版 Agent S Manager。

    - thin 模式：透传 instruction + history 给 Worker，由 Worker 统一注入 context.md。
    - direct 模式：直接传递 instruction + 最近 3-5 步 history，不维护 Manager 状态，
      用于消融实验 B6 / B2B。
    """

    def __init__(
        self,
        worker,  # UITARSWorker 实例
        delegate_worker=None,
        fallback_worker=None,
        model_strategy: Optional[str] = None,
        direct_mode: bool = False,
        max_consecutive_failures: int = 3,
    ):
        # ``worker`` remains the navigation worker for backward compatibility.
        # Hybrid mode uses a dedicated worker for explicit page-local
        # delegation and for the normal pipeline after UOG returns NO_PLAN.
        self.worker = worker
        self.delegate_worker = delegate_worker or worker
        self.fallback_worker = fallback_worker or worker
        self.model_strategy = model_strategy or getattr(worker, "model_size", "default")
        self.direct_mode = direct_mode
        self.max_consecutive_failures = max_consecutive_failures

        self.state: Optional[ManagerState] = None

    def reset(self):
        """重置 Manager 状态"""
        self.state = ManagerState()

    # ===== 主入口 =====

    async def predict(
        self,
        instruction: str,
        observation: dict,
        timing: Optional[dict] = None,
    ) -> tuple[dict, dict]:
        """预测下一步动作。

        Args:
            instruction: 用户原始指令
            observation: 当前观察，包含 {
                "screenshot": bytes,
                "context_text": str | None,
                "local_context": str | None,  # 局部 UOG 上下文（优先）
                "history": list[dict],
                "system_prompt": str | None,
            }
            timing: 可选的计时字典，透传给 Worker

        Returns:
            (info, action)
        """
        uog_action = observation.get("uog_action")
        if uog_action:
            return await self._predict_uog_action(
                instruction,
                observation,
                uog_action,
                timing=timing,
            )
        if self.direct_mode:
            return await self._predict_direct(instruction, observation, timing=timing)
        return await self._predict_thin(instruction, observation, timing=timing)

    async def _predict_uog_action(
        self,
        instruction: str,
        observation: dict,
        uog_action: dict,
        timing: Optional[dict] = None,
    ) -> tuple[dict, dict]:
        """执行 UOG 指定的原子动作。

        UOG 负责目标、路径、进度和终止；Worker 仅在 ``requires_worker`` 为
        True 时做视觉定位。这里故意不向 Worker 注入任务历史、PSE 结果或
        页面地图，保证 distilled-c 使用与训练一致的极简点击输入。
        """
        if self.state is None:
            self.state = ManagerState()

        action_type = uog_action.get("action_type", "wait")
        action_desc = uog_action.get("action_description") or action_type
        args = dict(uog_action.get("args") or {})
        requires_worker = bool(uog_action.get("requires_worker"))

        info = {
            "plan": action_desc,
            "subtask_id": uog_action.get("goal_index"),
            "subtask": action_desc,
            "uog_goal_type": uog_action.get("goal_type"),
            "uog_goal_index": uog_action.get("goal_index"),
            "uog_goal_count": uog_action.get("goal_count"),
            "uog_delegate_anchor_page_id": uog_action.get(
                "delegate_anchor_page_id"
            ),
            "reflection": None,
            "uog_controlled": True,
            "uog_source_page_id": uog_action.get("source_page_id"),
            "uog_expected_page_id": uog_action.get("expected_page_id"),
            "uog_path_step": uog_action.get("path_step"),
            "uog_control_reason": uog_action.get("control_reason"),
            "visited_states": self.state.visited_states.copy(),
            "visited_transitions": [],
        }

        if action_type == "delegate":
            delegated_instruction = (
                args.get("delegated_instruction")
                or uog_action.get("delegated_instruction")
                or action_desc
            )
            info.update(
                {
                    "plan": delegated_instruction,
                    "subtask": delegated_instruction,
                    "uog_model_delegated": True,
                    "uog_delegated_instruction": delegated_instruction,
                    "uog_target_page_id": args.get("target_page_id")
                    or uog_action.get("target_page_id"),
                    "uog_control_reason": "target_page_model_handoff",
                    "model_strategy": self.model_strategy,
                    "active_model_role": "in_page",
                    "active_model_size": getattr(
                        self.delegate_worker, "model_size", "unknown"
                    ),
                }
            )
            try:
                logger.info(
                    "[ModelRouting] strategy=%s role=in_page model=%s",
                    self.model_strategy,
                    getattr(self.delegate_worker, "model_size", "unknown"),
                )
                worker_output = await self.delegate_worker.decide_next_action(
                    frame=observation.get("screenshot"),
                    history=[],
                    instruction=delegated_instruction,
                    knowledge_context=None,
                    context_text=None,
                    local_context=None,
                    system_prompt=None,
                    preserve_instruction=True,
                    timing=timing,
                )
            except Exception as exc:
                logger.error(
                    "[UOG][ModelRouting] role=in_page model=%s 调用失败: %s",
                    getattr(self.delegate_worker, "model_size", "unknown"),
                    exc,
                )
                return info, {
                    "action_type": "wait",
                    "args": {"time": 0.5},
                    "thought": f"页内模型调用失败: {exc}",
                    "action_desc": "wait()",
                    "raw_response": "",
                }

            if worker_output.action_type == "terminate":
                status = str(worker_output.args.get("status") or "failure")
                if status == "success":
                    info["uog_control_reason"] = "uog_model_delegate_done"
                    local_action_type = "uog_subgoal_complete"
                else:
                    info["uog_control_reason"] = "uog_model_delegate_failed"
                    local_action_type = "uog_subgoal_failed"
                self._record_action(worker_output)
                return info, {
                    "action_type": local_action_type,
                    "args": {
                        "status": status,
                        "goal_index": uog_action.get("goal_index"),
                    },
                    "thought": worker_output.thought,
                    "action_desc": worker_output.action_desc,
                    "raw_response": worker_output.raw_response,
                }
            elif worker_output.action_type != "click":
                logger.warning(
                    "[UOG] 模型接管阶段输出%s，强制转为wait",
                    worker_output.action_type,
                )
                return info, {
                    "action_type": "wait",
                    "args": {"time": 0.5},
                    "thought": f"模型接管阶段不接受该动作: {worker_output.action_type}",
                    "action_desc": "wait()",
                    "raw_response": worker_output.raw_response,
                }

            info["uog_control_reason"] = "in_page_click_complete_on_success"
            result = self._worker_output_to_action(worker_output)
            self._record_action(worker_output)
            return info, result

        if action_type == "terminate":
            return info, {
                "action_type": "terminate",
                "args": args,
                "thought": action_desc,
                "action_desc": "uog.done()"
                if args.get("status") == "success"
                else "uog.fail()",
                "raw_response": "",
            }

        if action_type == "wait":
            return info, {
                "action_type": "wait",
                "args": args or {"time": 0.5},
                "thought": action_desc,
                "action_desc": "wait()",
                "raw_response": "",
            }

        if action_type == "swipe":
            result = {
                "action_type": "swipe",
                "args": args,
                "thought": action_desc,
                "action_desc": (
                    f"swipe(start={args.get('coordinate')}, "
                    f"end={args.get('end_coordinate')}, "
                    f"dir={args.get('direction')})"
                ),
                "raw_response": "",
            }
            self._record_action_dict(result)
            return info, result

        if action_type != "click":
            return info, {
                "action_type": "wait",
                "args": {"time": 0.5},
                "thought": f"UOG动作类型不支持: {action_type}",
                "action_desc": "wait()",
                "raw_response": "",
            }

        if not requires_worker:
            coordinate = args.get("coordinate") or args.get("uog_coordinate")
            if coordinate:
                result = {
                    "action_type": "click",
                    "args": {"coordinate": coordinate},
                    "thought": f"UOG使用库存坐标执行：{action_desc}",
                    "action_desc": f"click({coordinate})",
                    "raw_response": "",
                }
                self._record_action_dict(result)
                return info, result
            return info, {
                "action_type": "wait",
                "args": {"time": 0.5},
                "thought": f"UOG缺少可定位元素和库存坐标：{action_desc}",
                "action_desc": "wait()",
                "raw_response": "",
            }

        try:
            info.update(
                {
                    "model_strategy": self.model_strategy,
                    "active_model_role": "navigation",
                    "active_model_size": getattr(self.worker, "model_size", "unknown"),
                }
            )
            logger.info(
                "[ModelRouting] strategy=%s role=navigation model=%s",
                self.model_strategy,
                getattr(self.worker, "model_size", "unknown"),
            )
            worker_output = await self.worker.locate(
                frame=observation.get("screenshot"),
                action_description=action_desc,
                history=[],
                knowledge_context=None,
                context_text=None,
                local_context=None,
                timing=timing,
            )
        except Exception as exc:
            logger.error(
                "[UOG][ModelRouting] role=navigation model=%s 调用失败: %s",
                getattr(self.worker, "model_size", "unknown"),
                exc,
            )
            return info, {
                "action_type": "wait",
                "args": {"time": 0.5},
                "thought": f"导航模型定位失败: {exc}",
                "action_desc": "wait()",
                "raw_response": "",
            }

        if worker_output.action_type not in ("click", "wait"):
            logger.warning(
                "[UOG] Worker越权输出%s，强制转为wait",
                worker_output.action_type,
            )
            return info, {
                "action_type": "wait",
                "args": {"time": 0.5},
                "thought": f"Worker未按UOG要求执行：{action_desc}",
                "action_desc": "wait()",
                "raw_response": worker_output.raw_response,
            }

        result = self._worker_output_to_action(worker_output)
        self._record_action(worker_output)
        return info, result

    async def _predict_thin(
        self,
        instruction: str,
        observation: dict,
        timing: Optional[dict] = None,
    ) -> tuple[dict, dict]:
        """Thin Manager：透传 instruction + history 给 Worker，由 Worker 统一注入 context。"""
        if self.state is None:
            self.state = ManagerState()

        screenshot = observation.get("screenshot")
        context_text = observation.get("context_text")
        local_context = observation.get("local_context")
        history = observation.get("history", [])
        system_prompt = observation.get("system_prompt")

        worker_instruction = self._build_worker_instruction(instruction, context_text)

        try:
            logger.info(
                "[ModelRouting] strategy=%s role=fallback model=%s",
                self.model_strategy,
                getattr(self.fallback_worker, "model_size", "unknown"),
            )
            worker_output = await self.fallback_worker.decide_next_action(
                frame=screenshot,
                history=history[-5:],
                instruction=worker_instruction,
                context_text=context_text,
                local_context=local_context,
                system_prompt=system_prompt,
                timing=timing,
            )
        except Exception as e:
            logger.error(
                "[ModelRouting] role=fallback model=%s 调用失败: %s",
                getattr(self.fallback_worker, "model_size", "unknown"),
                e,
            )
            return (
                {
                    "plan": "",
                    "error": str(e),
                    "model_strategy": self.model_strategy,
                    "active_model_role": "fallback",
                    "active_model_size": getattr(
                        self.fallback_worker, "model_size", "unknown"
                    ),
                },
                {
                    "action_type": "replan",
                    "args": {"text": f"Worker 调用失败: {e}"},
                    "thought": "Worker 调用失败",
                    "action_desc": "replan",
                },
            )

        action = self._worker_output_to_action(worker_output)
        self._record_action(worker_output)

        info = {
            "plan": instruction,
            "subtask_id": None,
            "subtask": None,
            "reflection": None,
            "total_subtasks": 0,
            "completed_subtasks": 0,
            "visited_states": self.state.visited_states.copy() if self.state else [],
            "visited_transitions": [],
            "model_strategy": self.model_strategy,
            "active_model_role": "fallback",
            "active_model_size": getattr(
                self.fallback_worker, "model_size", "unknown"
            ),
        }
        return info, action

    async def _predict_direct(
        self,
        instruction: str,
        observation: dict,
        timing: Optional[dict] = None,
    ) -> tuple[dict, dict]:
        """Direct Worker 模式：无 Manager 状态跟踪，仅透传 instruction + context + history。"""
        screenshot = observation.get("screenshot")
        context_text = observation.get("context_text")
        local_context = observation.get("local_context")
        history = observation.get("history", [])
        system_prompt = observation.get("system_prompt")

        worker_instruction = self._build_worker_instruction(instruction, context_text)

        logger.info(
            "[ModelRouting] strategy=%s role=fallback model=%s",
            self.model_strategy,
            getattr(self.fallback_worker, "model_size", "unknown"),
        )
        worker_output = await self.fallback_worker.decide_next_action(
            frame=screenshot,
            history=history[-3:],
            instruction=worker_instruction,
            context_text=context_text,
            local_context=local_context,
            system_prompt=system_prompt,
            timing=timing,
        )

        action = self._worker_output_to_action(worker_output)
        return {
            "plan": instruction,
            "model_strategy": self.model_strategy,
            "active_model_role": "fallback",
            "active_model_size": getattr(
                self.fallback_worker, "model_size", "unknown"
            ),
        }, action

    # ===== 辅助方法 =====

    def _build_worker_instruction(
        self, instruction: str, context_text: Optional[str]
    ) -> str:
        """Manager 层不再拼接 context.md，只传递干净指令。

        context.md 由 Worker 在 _build_messages() 中统一注入，避免重复。
        """
        return instruction

    @staticmethod
    def _worker_output_to_action(worker_output: UITARSActionOutput) -> dict:
        return {
            "action_type": worker_output.action_type,
            "args": worker_output.args,
            "thought": worker_output.thought,
            "action_desc": worker_output.action_desc,
            "raw_response": worker_output.raw_response,
        }

    def _record_action(self, worker_output: UITARSActionOutput):
        """记录动作到 Manager 状态（thin 模式使用）。"""
        if self.state is None:
            return
        coord = worker_output.args.get("coordinate")
        self.state.record_action(worker_output.action_type, coord)
        self.state.action_history.append({
            "step": self.state.total_steps,
            "action_type": worker_output.action_type,
            "description": worker_output.action_desc,
            "success": True,
            "args": worker_output.args,
        })

    def _record_action_dict(self, action: dict):
        """记录由 UOG 直接生成、未经过 Worker 的动作。"""
        if self.state is None:
            return
        args = action.get("args") or {}
        self.state.record_action(action.get("action_type", "unknown"), args.get("coordinate"))
        self.state.action_history.append({
            "step": self.state.total_steps,
            "action_type": action.get("action_type", "unknown"),
            "description": action.get("action_desc", ""),
            "success": True,
            "args": args,
        })

    async def report_action_result(self, success: bool, current_state: str = ""):
        """报告动作执行结果。

        由 UITARSTestManager 在动作执行后调用。
        """
        if self.state is None:
            return

        if not success:
            self.state.consecutive_failures += 1
        else:
            self.state.consecutive_failures = 0

        if current_state:
            self.state.record_state(current_state)


class AgentSManagerFactory:
    """AgentSManager 工厂（每个 session 独立，支持 direct 模式 + 模型选择）"""

    def __init__(
        self,
        worker_factory=None,
        direct_mode: bool = False,
        use_distilled: bool = False,
        model_size: str = "7B",
    ):
        self.worker_factory = worker_factory
        self.direct_mode = direct_mode
        self.use_distilled = use_distilled
        self.model_size = model_size
        self._managers: dict[str, AgentSManager] = {}

    def get_manager(
        self,
        session_id: str,
        direct_mode: Optional[bool] = None,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ) -> AgentSManager:
        """获取或创建 Manager"""
        dm = direct_mode if direct_mode is not None else self.direct_mode
        distilled = use_distilled if use_distilled is not None else self.use_distilled
        size = (model_size or self.model_size).lower().replace("-", "_")
        if distilled and size == "7b":
            size = "distilled_c"
        key = f"{session_id}:{'direct' if dm else 'full'}:{size}"
        if key not in self._managers:
            if self.worker_factory is None:
                from agents.uitars_worker import get_uitars_worker_factory

                worker_factory = get_uitars_worker_factory()
            else:
                worker_factory = self.worker_factory

            delegate_model_size = HYBRID_MODEL_STRATEGIES.get(size)
            if delegate_model_size is not None:
                navigation_worker = worker_factory.get_worker(
                    session_id,
                    use_distilled=True,
                    model_size="distilled_c",
                )
                delegate_worker = worker_factory.get_worker(
                    session_id,
                    use_distilled=False,
                    model_size=delegate_model_size,
                )
                manager = AgentSManager(
                    worker=navigation_worker,
                    delegate_worker=delegate_worker,
                    fallback_worker=delegate_worker,
                    model_strategy=size.replace("_", "-"),
                    direct_mode=dm,
                )
            else:
                worker = worker_factory.get_worker(
                    session_id,
                    use_distilled=distilled,
                    model_size=size,
                )
                manager = AgentSManager(
                    worker=worker,
                    model_strategy=size.replace("_", "-"),
                    direct_mode=dm,
                )
            self._managers[key] = manager
            logger.info(
                "为 session %s 创建新的 AgentSManager "
                "(direct=%s, strategy=%s, navigation=%s, delegate=%s, fallback=%s)",
                session_id,
                dm,
                manager.model_strategy,
                getattr(manager.worker, "model_size", "unknown"),
                getattr(manager.delegate_worker, "model_size", "unknown"),
                getattr(manager.fallback_worker, "model_size", "unknown"),
            )
        return self._managers[key]

    def release_manager(
        self,
        session_id: str,
        direct_mode: Optional[bool] = None,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ):
        """释放 Manager"""
        dm = direct_mode if direct_mode is not None else self.direct_mode
        distilled = use_distilled if use_distilled is not None else self.use_distilled
        size = (model_size or self.model_size).lower().replace("-", "_")
        if distilled and size == "7b":
            size = "distilled_c"
        key = f"{session_id}:{'direct' if dm else 'full'}:{size}"
        manager = self._managers.pop(key, None)
        if manager is not None:
            if self.worker_factory is None:
                from agents.uitars_worker import get_uitars_worker_factory

                worker_factory = get_uitars_worker_factory()
            else:
                worker_factory = self.worker_factory

            released_sizes = {
                getattr(manager.worker, "model_size", None),
                getattr(manager.delegate_worker, "model_size", None),
                getattr(manager.fallback_worker, "model_size", None),
            }
            if hasattr(worker_factory, "release_worker"):
                for worker_size in released_sizes - {None}:
                    worker_factory.release_worker(
                        session_id,
                        use_distilled=(worker_size == "distilled_c"),
                        model_size=worker_size,
                    )
            logger.debug(
                "释放 session %s 的 AgentSManager (strategy=%s, workers=%s)",
                session_id,
                manager.model_strategy,
                sorted(released_sizes - {None}),
            )

    def reset_manager(
        self,
        session_id: str,
        direct_mode: Optional[bool] = None,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ) -> AgentSManager:
        """重置 Manager"""
        self.release_manager(
            session_id,
            direct_mode=direct_mode,
            use_distilled=use_distilled,
            model_size=model_size,
        )
        return self.get_manager(
            session_id,
            direct_mode=direct_mode,
            use_distilled=use_distilled,
            model_size=model_size,
        )


# 全局工厂
_agent_s_manager_factory: Optional[AgentSManagerFactory] = None


def get_agent_s_manager_factory() -> AgentSManagerFactory:
    """获取全局工厂"""
    global _agent_s_manager_factory
    if _agent_s_manager_factory is None:
        from config.settings import (
            EXPERIMENTAL_DIRECT_WORKER,
            USE_DISTILLED_MODEL,
        )

        _agent_s_manager_factory = AgentSManagerFactory(
            direct_mode=EXPERIMENTAL_DIRECT_WORKER,
            use_distilled=USE_DISTILLED_MODEL,
            model_size=os.getenv("UITARS_MODEL_SIZE", "7B"),
        )
    return _agent_s_manager_factory
