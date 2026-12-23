"""UOG-led task controller.

The controller owns global task progress and navigation.  During an explicit
page-local goal, the selected model makes one decision: ``done`` completes an
already-satisfied goal, while one successfully executed click completes the
local goal before control returns to UOG.

The class is transport agnostic.  Both the physical test manager and the
simulator feed page observations and action results into the same state
machine.
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


class UOGControllerPhase(str, Enum):
    IDLE = "idle"
    WAITING_FOR_PAGE = "waiting_for_page"
    READY = "ready"
    VERIFYING = "verifying"
    MODEL_DELEGATED = "model_delegated"
    MODEL_DELEGATE_RECOVERING = "model_delegate_recovering"
    NAVIGATING_TO_PARKING_ENTRY = "navigating_to_parking_entry"
    OPENING_PARKING_PAGE = "opening_parking_page"
    WAITING_FOR_PARKING_PAGE = "waiting_for_parking_page"
    PARKING_EXECUTING = "parking_executing"
    POST_PARKING_SETTLE = "post_parking_settle"
    WAITING_FOR_POST_PARKING_PSE = "waiting_for_post_parking_pse"
    NO_PLAN = "no_plan"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class UOGAtomicAction:
    """One atomic action selected by the UOG controller."""

    action_type: str
    action_description: str
    args: dict
    source_page_id: Optional[str] = None
    expected_page_id: Optional[str] = None
    goal_index: int = 0
    path_step: int = 0
    requires_worker: bool = False
    final_same_page_action: bool = False
    delegated_instruction: Optional[str] = None
    target_page_id: Optional[str] = None
    goal_type: Optional[str] = None
    goal_count: int = 0
    delegate_anchor_page_id: Optional[str] = None
    control_reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class UOGTaskController:
    """Own the complete task lifecycle using TargetResolver + Navigator.

    Important invariants:

    * A successful navigation click never advances the path by itself.
    * A transition step advances only after PSE observes ``expected_page_id``.
    * A successful click for an explicit page-local goal completes that goal.
    * An unexpected known page triggers replanning from that real page.
    * An unknown page never gets coerced into a known state.
    """

    def __init__(
        self,
        resolver,
        navigator,
        *,
        max_action_retries: int = 2,
        max_unknown_observations: int = 2,
        target_top_k: int = 3,
    ):
        self.resolver = resolver
        self.navigator = navigator
        self.max_action_retries = max_action_retries
        self.max_unknown_observations = max_unknown_observations
        self.target_top_k = target_top_k
        self.reset()

    def reset(self) -> None:
        self.started = False
        self.instruction = ""
        self.phase = UOGControllerPhase.IDLE
        self.failure_reason: Optional[str] = None
        self.no_plan_reason: Optional[str] = None
        self.current_page_id: Optional[str] = None
        self.initial_page_id: Optional[str] = None
        self.resolution = None
        self.goals: list[Any] = []
        self.goal_index = 0
        self.candidate_index = 0
        self.active_candidate = None
        self.target_page_id: Optional[str] = None
        self.target_page_name: Optional[str] = None
        self.planned_path: list[str] = []
        self.path_actions: list[dict] = []
        self.path_step = 0
        self.pending_action: Optional[UOGAtomicAction] = None
        self.last_action: Optional[UOGAtomicAction] = None
        self.action_retry_count = 0
        self.unknown_observation_count = 0
        self.replan_count = 0
        self.delegate_anchor_page_id: Optional[str] = None
        self.completed_goals: list[str] = []
        self.completed_goal_pages: dict[int, str] = {}
        self.visited_pages: list[str] = []
        self.parking_page_observation_count = 0
        self.parking_execution_started = False
        self.parking_result_summary: Optional[dict] = None
        self.post_parking_ready_at: Optional[float] = None
        self.post_parking_goal_order: Optional[int] = None
        self.parking_operation_annotation: Optional[str] = None
        self.parking_direction_annotation: Optional[str] = None

    @property
    def is_complete(self) -> bool:
        return self.phase == UOGControllerPhase.COMPLETED

    @property
    def is_failed(self) -> bool:
        return self.phase == UOGControllerPhase.FAILED

    @property
    def has_no_plan(self) -> bool:
        """Whether UOG has handed the task back to the normal model pipeline."""
        return self.phase == UOGControllerPhase.NO_PLAN

    @property
    def should_run_pse_before_next_action(self) -> bool:
        """Whether the execution loop should estimate the page this turn.

        The page-local model receives the first screenshot without an
        intermediate PSE pass.  After ``done`` or a successful click, UOG owns
        control again.  A completed controller needs no final PSE pass.
        """
        if not self.started:
            return True
        return self.phase not in {
            UOGControllerPhase.MODEL_DELEGATED,
            UOGControllerPhase.OPENING_PARKING_PAGE,
            UOGControllerPhase.WAITING_FOR_PARKING_PAGE,
            UOGControllerPhase.PARKING_EXECUTING,
            UOGControllerPhase.POST_PARKING_SETTLE,
            UOGControllerPhase.COMPLETED,
            UOGControllerPhase.FAILED,
        }

    async def start(
        self,
        instruction: str,
        current_page_id: Optional[str],
        parking_operation: Optional[str] = None,
        parking_direction: Optional[str] = None,
    ) -> None:
        """Resolve goals after the initial PSE observation and plan a path."""
        self.reset()
        self.started = True
        self.instruction = instruction.strip()
        self.parking_operation_annotation = parking_operation
        self.parking_direction_annotation = parking_direction
        self.current_page_id = current_page_id
        self.initial_page_id = current_page_id
        self._record_page(current_page_id)

        if not self.instruction:
            self._fail("任务指令为空")
            return
        if not current_page_id:
            self.phase = UOGControllerPhase.WAITING_FOR_PAGE
            return

        resolve_kwargs = dict(
            instruction=self.instruction,
            current_page_id=current_page_id,
            top_k=self.target_top_k,
        )
        if parking_operation is not None:
            resolve_kwargs["parking_operation"] = parking_operation
        if parking_direction is not None:
            resolve_kwargs["parking_direction"] = parking_direction
        self.resolution = await self.resolver.resolve(**resolve_kwargs)
        validation_error = getattr(self.resolution, "validation_error", None)
        if validation_error:
            self._fail(str(validation_error))
            return
        self.goals = list(getattr(self.resolution, "sub_goals", []) or [])
        if not self.goals:
            self._no_plan("TargetResolver未解析出任何子目标")
            return

        await self._plan_current_goal()

    async def observe_page(self, page_id: Optional[str]) -> None:
        """Consume a PSE observation and update/replan the task state."""
        if self.is_complete or self.is_failed or self.has_no_plan:
            return

        if self.phase in {
            UOGControllerPhase.OPENING_PARKING_PAGE,
            UOGControllerPhase.WAITING_FOR_PARKING_PAGE,
            UOGControllerPhase.PARKING_EXECUTING,
            UOGControllerPhase.POST_PARKING_SETTLE,
        }:
            return

        # Page-local click/done is a continuous model-owned loop.  A caller
        # must not interrupt it with PSE observations between model clicks.
        # Once the model returns done, _complete_current_goal() moves the
        # controller to WAITING_FOR_PAGE when another goal remains.
        if self.phase == UOGControllerPhase.MODEL_DELEGATED:
            return

        if not page_id:
            self.unknown_observation_count += 1
            if self.phase == UOGControllerPhase.WAITING_FOR_POST_PARKING_PSE:
                if self.unknown_observation_count > self.max_unknown_observations:
                    self._fail("泊车完成后PSE连续返回UNKNOWN，无法恢复普通任务流程")
                return
            if self.pending_action is not None:
                self.phase = UOGControllerPhase.VERIFYING
                if self.unknown_observation_count > self.max_unknown_observations:
                    self._fail(
                        "PSE连续返回UNKNOWN，无法确认动作后的页面状态"
                    )
            else:
                self.phase = UOGControllerPhase.WAITING_FOR_PAGE
            return

        self.unknown_observation_count = 0
        previous_page = self.current_page_id
        self.current_page_id = page_id
        self._record_page(page_id)

        if self.phase == UOGControllerPhase.WAITING_FOR_POST_PARKING_PSE:
            if self.post_parking_goal_order is not None:
                self.completed_goal_pages[self.post_parking_goal_order] = page_id
            self.post_parking_goal_order = None
            self.post_parking_ready_at = None
            self.phase = UOGControllerPhase.READY
            await self._plan_current_goal()
            return

        if self.phase == UOGControllerPhase.WAITING_FOR_PAGE and self.resolution is None:
            await self.start(
                self.instruction,
                page_id,
                parking_operation=self.parking_operation_annotation,
                parking_direction=self.parking_direction_annotation,
            )
            return

        pending = self.pending_action
        if pending is not None:
            expected = pending.expected_page_id
            if expected and page_id == expected:
                logger.info(
                    "[UOGController] 转移验证成功: %s -> %s",
                    pending.source_page_id,
                    expected,
                )
                self.pending_action = None
                self.action_retry_count = 0
                self.path_step += 1
                if self.path_step >= len(self.path_actions):
                    await self._finish_planned_path()
                else:
                    self.phase = UOGControllerPhase.READY
                return

            if page_id == pending.source_page_id:
                logger.warning(
                    "[UOGController] 动作已执行但页面未变化: page=%s expected=%s",
                    page_id,
                    expected,
                )
                self.pending_action = None
                await self._handle_action_failure("页面未发生预期跳转")
                return

            logger.warning(
                "[UOGController] 偏离计划: actual=%s expected=%s; 从真实页面重规划",
                page_id,
                expected,
            )
            self.pending_action = None
            self.action_retry_count = 0
            self.replan_count += 1
            await self._plan_current_goal(preserve_candidate=True)
            return

        if (
            self.phase == UOGControllerPhase.MODEL_DELEGATED
            and self.delegate_anchor_page_id
            and page_id != self.delegate_anchor_page_id
        ):
            logger.warning(
                "[UOGController] 模型接管阶段偏离锚点页: actual=%s anchor=%s; UOG恢复页面",
                page_id,
                self.delegate_anchor_page_id,
            )
            self.replan_count += 1
            await self._plan_current_goal()
            return

        if (
            self.planned_path
            and previous_page
            and page_id != previous_page
            and page_id not in self.planned_path[self.path_step :]
        ):
            self.replan_count += 1
            await self._plan_current_goal(preserve_candidate=True)
            return

        if self.phase == UOGControllerPhase.WAITING_FOR_PAGE:
            await self._plan_current_goal(preserve_candidate=True)

    def next_action(self) -> UOGAtomicAction:
        """Return the next UOG-owned atomic action."""
        if self.is_complete:
            return UOGAtomicAction(
                action_type="terminate",
                action_description="UOG确认全部子目标完成",
                args={"status": "success"},
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                path_step=self.path_step,
                control_reason="all_goals_completed",
            )
        if self.is_failed:
            return UOGAtomicAction(
                action_type="terminate",
                action_description=self.failure_reason or "UOG任务失败",
                args={"status": "failure"},
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                path_step=self.path_step,
                control_reason="controller_failed",
            )
        if self.phase == UOGControllerPhase.OPENING_PARKING_PAGE:
            goal = self.goals[self.goal_index]
            decision = UOGAtomicAction(
                action_type="open_parking_page",
                action_description="点击泊车辅助入口",
                args=self._parking_action_args(goal),
                source_page_id=self.current_page_id,
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                control_reason="open_parking_page",
            )
            self.last_action = decision
            return decision
        if self.phase == UOGControllerPhase.WAITING_FOR_PARKING_PAGE:
            return UOGAtomicAction(
                action_type="wait",
                action_description="等待专用视觉确认泊车页面",
                args={"time": 0.5},
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                control_reason="waiting_for_parking_page",
            )
        if self.phase == UOGControllerPhase.PARKING_EXECUTING:
            if self.parking_execution_started:
                return UOGAtomicAction(
                    action_type="wait",
                    action_description="等待专用泊车流程返回结果",
                    args={"time": 0.5},
                    goal_index=self.goal_index,
                    goal_type=self._current_goal_type(),
                    goal_count=len(self.goals),
                    control_reason="parking_execution_in_progress",
                )
            goal = self.goals[self.goal_index]
            self.parking_execution_started = True
            decision = UOGAtomicAction(
                action_type="run_assisted_parking",
                action_description="执行专用辅助泊车流程",
                args=self._parking_action_args(goal),
                source_page_id=self.current_page_id,
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                control_reason="run_assisted_parking",
            )
            self.last_action = decision
            return decision
        if self.phase == UOGControllerPhase.POST_PARKING_SETTLE:
            remaining = max(0.0, (self.post_parking_ready_at or 0.0) - time.monotonic())
            if remaining <= 0:
                self.phase = UOGControllerPhase.WAITING_FOR_POST_PARKING_PSE
                self.unknown_observation_count = 0
                remaining = 0.0
            return UOGAtomicAction(
                action_type="wait",
                action_description="等待泊车完成页面自动退出",
                args={"time": remaining},
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                control_reason="post_parking_settle",
            )
        if self.phase == UOGControllerPhase.WAITING_FOR_POST_PARKING_PSE:
            return UOGAtomicAction(
                action_type="wait",
                action_description="等待PSE重新识别泊车后的页面",
                args={"time": 0.5},
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                control_reason="waiting_for_post_parking_pse",
            )
        if self.pending_action is not None or self.phase in (
            UOGControllerPhase.VERIFYING,
            UOGControllerPhase.WAITING_FOR_PAGE,
        ):
            return UOGAtomicAction(
                action_type="wait",
                action_description="等待PSE确认页面状态",
                args={"time": 0.5},
                source_page_id=self.current_page_id,
                expected_page_id=(
                    self.pending_action.expected_page_id
                    if self.pending_action
                    else None
                ),
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                path_step=self.path_step,
                control_reason="awaiting_page_observation",
            )

        if self._current_goal_type() == "in_page_action":
            if self.phase == UOGControllerPhase.MODEL_DELEGATED:
                decision = self._delegate_action()
                self.last_action = decision
                return decision
            if self.phase != UOGControllerPhase.MODEL_DELEGATE_RECOVERING:
                self._fail("页内子任务尚未到达绑定页面")
                return self.next_action()

        candidate = self.active_candidate
        if self._current_goal_type() == "navigate" and candidate is None:
            self._fail("缺少当前目标候选")
            return self.next_action()

        if self.phase == UOGControllerPhase.MODEL_DELEGATED:
            decision = self._delegate_action()
            self.last_action = decision
            return decision

        if self.path_step >= len(self.path_actions):
            self._fail("UOG路径动作已经耗尽，但目标尚未完成")
            return self.next_action()

        raw_action = self.path_actions[self.path_step]
        source_page = self.planned_path[self.path_step]
        expected_page = self.planned_path[self.path_step + 1]
        action_name = str(raw_action.get("action") or "click").lower()

        if action_name == "click":
            element_name = raw_action.get("element_name")
            coordinate = raw_action.get("coordinate")
            description = (
                f"点击{element_name}"
                if element_name
                else f"点击进入{expected_page}的入口"
            )
            # Prefer visual grounding when the UOG has a semantic target.  A
            # stored coordinate is only a deterministic fallback for legacy
            # edges that have no usable element name.
            requires_worker = bool(element_name)
            args: dict = {
                "element_name": element_name,
                "uog_coordinate": coordinate,
            }
            if not requires_worker and coordinate:
                args["coordinate"] = coordinate
            decision = UOGAtomicAction(
                action_type="click",
                action_description=description,
                args=args,
                source_page_id=source_page,
                expected_page_id=expected_page,
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                path_step=self.path_step,
                requires_worker=requires_worker,
                control_reason="path_transition",
            )
        elif action_name in {
            "swipe_right",
            "scroll_right",
            "swipe_left",
            "scroll_left",
            "swipe_up",
            "scroll_up",
            "swipe_down",
            "scroll_down",
        }:
            direction = action_name.rsplit("_", 1)[-1]
            start, end = self._swipe_coordinates(direction)
            decision = UOGAtomicAction(
                action_type="swipe",
                action_description=f"向{self._direction_cn(direction)}滑动屏幕",
                args={
                    "coordinate": start,
                    "end_coordinate": end,
                    "direction": direction,
                },
                source_page_id=source_page,
                expected_page_id=expected_page,
                goal_index=self.goal_index,
                goal_type=self._current_goal_type(),
                goal_count=len(self.goals),
                path_step=self.path_step,
                requires_worker=False,
                control_reason="path_transition",
            )
        else:
            self._fail(f"UOG路径包含不支持的动作: {action_name}")
            return self.next_action()

        self.last_action = decision
        return decision

    async def report_action_result(
        self,
        success: bool,
        action: Optional[UOGAtomicAction] = None,
        executed_action_type: Optional[str] = None,
    ) -> None:
        """Consume executor success without prematurely advancing the path."""
        if self.is_complete or self.is_failed or self.has_no_plan:
            return
        decision = action or self.last_action
        if decision is None or decision.action_type in {"wait", "terminate"}:
            return

        if not success:
            await self._handle_action_failure("动作执行后端返回失败")
            return

        if decision.action_type == "open_parking_page":
            self.action_retry_count = 0
            self.parking_page_observation_count = 0
            self.phase = UOGControllerPhase.WAITING_FOR_PARKING_PAGE
            return

        if decision.action_type == "delegate":
            if executed_action_type == "uog_subgoal_complete":
                await self._complete_current_goal(
                    refresh_page_before_next_goal=True,
                )
                return
            if executed_action_type == "uog_subgoal_failed":
                self._fail("页内模型报告当前子任务失败")
                return
            if executed_action_type == "click":
                logger.info(
                    "[UOGController] 页内点击执行成功，按单步策略完成当前子目标"
                )
                await self._complete_current_goal(
                    refresh_page_before_next_goal=True,
                )
                return
            await self._handle_action_failure(
                "模型接管阶段返回非click/done动作: "
                f"{executed_action_type or 'unknown'}"
            )
            return

        if decision.final_same_page_action:
            await self._complete_current_goal()
            return

        if decision.expected_page_id:
            self.pending_action = decision
            self.phase = UOGControllerPhase.VERIFYING
            return

        await self._handle_action_failure("动作缺少预期目标页面")

    def observe_parking_page(
        self,
        detected: bool,
        evidence: Optional[dict] = None,
    ) -> None:
        """Consume the dedicated parking-page detector while normal PSE is paused."""
        if self.phase != UOGControllerPhase.WAITING_FOR_PARKING_PAGE:
            return
        self.parking_page_observation_count += 1
        if detected:
            self.parking_page_observation_count = 0
            self.parking_execution_started = False
            self.phase = UOGControllerPhase.PARKING_EXECUTING
            return
        if self.parking_page_observation_count >= 3:
            self._fail("点击泊车辅助后连续3帧未识别到泊车页面")

    def report_parking_result(self, result: Any) -> None:
        """Complete the active parking goal and optionally resync for later goals."""
        if self.phase != UOGControllerPhase.PARKING_EXECUTING:
            return
        self.parking_result_summary = {
            "success": bool(getattr(result, "success", False)),
            "reason": str(getattr(result, "reason", "") or ""),
            "selected_space": getattr(result, "selected_space", None),
            "actions": list(getattr(result, "actions", []) or []),
            "evidence": dict(getattr(result, "evidence", {}) or {}),
        }
        if not self.parking_result_summary["success"]:
            self._fail(self.parking_result_summary["reason"] or "辅助泊车执行失败")
            return

        goal = self.goals[self.goal_index]
        self.completed_goals.append(str(getattr(goal, "goal", self.goal_index)))
        self.post_parking_goal_order = int(
            getattr(goal, "order", self.goal_index + 1)
        )
        self.goal_index += 1
        self.candidate_index = 0
        self.active_candidate = None
        self.target_page_id = None
        self.target_page_name = None
        self.planned_path = []
        self.path_actions = []
        self.path_step = 0
        self.pending_action = None
        self.last_action = None
        self.action_retry_count = 0
        self.delegate_anchor_page_id = None

        if self.goal_index >= len(self.goals):
            self.post_parking_goal_order = None
            self.phase = UOGControllerPhase.COMPLETED
            return

        self.post_parking_ready_at = time.monotonic() + 3.0
        self.phase = UOGControllerPhase.POST_PARKING_SETTLE

    def state_summary(self) -> dict:
        return {
            "phase": self.phase.value,
            "started": self.started,
            "instruction": self.instruction,
            "current_page_id": self.current_page_id,
            "initial_page_id": self.initial_page_id,
            "goal_index": self.goal_index,
            "goal_count": len(self.goals),
            "goal_type": self._current_goal_type(),
            "candidate_index": self.candidate_index,
            "target_page_id": self.target_page_id,
            "target_page_name": self.target_page_name,
            "planned_path": list(self.planned_path),
            "path_step": self.path_step,
            "path_action_count": len(self.path_actions),
            "pending_expected_page_id": (
                self.pending_action.expected_page_id
                if self.pending_action
                else None
            ),
            "completed_goals": list(self.completed_goals),
            "visited_pages": list(self.visited_pages),
            "action_retry_count": self.action_retry_count,
            "delegate_anchor_page_id": self.delegate_anchor_page_id,
            "remaining_goals": max(0, len(self.goals) - self.goal_index),
            "replan_count": self.replan_count,
            "parking_page_observation_count": self.parking_page_observation_count,
            "parking_execution_started": self.parking_execution_started,
            "parking_result": self.parking_result_summary,
            "post_parking_goal_order": self.post_parking_goal_order,
            "no_plan_reason": self.no_plan_reason,
            "failure_reason": self.failure_reason,
        }

    async def _plan_current_goal(self, preserve_candidate: bool = False) -> None:
        if not self.current_page_id:
            self.phase = UOGControllerPhase.WAITING_FOR_PAGE
            return

        while self.goal_index < len(self.goals):
            goal = self.goals[self.goal_index]
            if self._goal_type(goal) == "in_page_action":
                anchor_page_id = self._resolve_delegate_anchor(goal)
                if not anchor_page_id:
                    self._fail(
                        f"页内子目标“{getattr(goal, 'goal', self.goal_index)}”缺少绑定页面"
                    )
                    return

                self.active_candidate = None
                self.target_page_id = anchor_page_id
                self.target_page_name = anchor_page_id
                self.delegate_anchor_page_id = anchor_page_id
                if self.current_page_id == anchor_page_id:
                    self.planned_path = [anchor_page_id]
                    self.path_actions = []
                    self.path_step = 0
                    self._enter_model_delegation()
                    return

                paths = await self.navigator.find_paths(
                    start_page_id=self.current_page_id,
                    target_page_id=anchor_page_id,
                    top_k=1,
                )
                if paths:
                    best = paths[0]
                    path = list(best.get("path") or [])
                    actions = list(best.get("actions") or [])
                    if len(path) >= 2 and len(actions) == len(path) - 1:
                        self.planned_path = path
                        self.path_actions = actions
                        self.path_step = 0
                        self.pending_action = None
                        self.phase = UOGControllerPhase.MODEL_DELEGATE_RECOVERING
                        logger.info(
                            "[UOGController] 恢复页内任务锚点 goal=%s path=%s",
                            self.goal_index,
                            " -> ".join(path),
                        )
                        return
                self._fail(
                    f"无法返回页内子目标绑定页面 {anchor_page_id}"
                )
                return

            goal_type = self._goal_type(goal)
            candidates = list(getattr(goal, "candidates", []) or [])
            if not candidates:
                if goal_type == "assisted_parking":
                    self._fail("辅助泊车子目标缺少入口页面")
                    return
                self._no_plan(
                    f"子目标“{getattr(goal, 'goal', self.goal_index)}”没有候选页面"
                )
                return

            if not preserve_candidate:
                self.candidate_index = 0
            preserve_candidate = False

            while self.candidate_index < len(candidates):
                candidate = candidates[self.candidate_index]
                self.active_candidate = candidate
                self.target_page_id = getattr(candidate, "page_id", None)
                self.target_page_name = getattr(
                    candidate, "page_name", self.target_page_id
                )

                if not self.target_page_id:
                    self.candidate_index += 1
                    continue

                if self.current_page_id == self.target_page_id:
                    self.planned_path = [self.current_page_id]
                    self.path_actions = []
                    self.path_step = 0
                    if goal_type == "assisted_parking":
                        self.phase = UOGControllerPhase.OPENING_PARKING_PAGE
                    else:
                        await self._complete_current_goal()
                    return

                paths = await self.navigator.find_paths(
                    start_page_id=self.current_page_id,
                    target_page_id=self.target_page_id,
                    top_k=1,
                )
                if paths:
                    best = paths[0]
                    path = list(best.get("path") or [])
                    actions = list(best.get("actions") or [])
                    if len(path) >= 2 and len(actions) == len(path) - 1:
                        self.planned_path = path
                        self.path_actions = actions
                        self.path_step = 0
                        self.phase = (
                            UOGControllerPhase.NAVIGATING_TO_PARKING_ENTRY
                            if goal_type == "assisted_parking"
                            else UOGControllerPhase.READY
                        )
                        logger.info(
                            "[UOGController] 规划完成 goal=%s path=%s",
                            self.goal_index,
                            " -> ".join(path),
                        )
                        return

                logger.warning(
                    "[UOGController] 候选不可达: current=%s target=%s",
                    self.current_page_id,
                    self.target_page_id,
                )
                self.candidate_index += 1

            if goal_type == "assisted_parking":
                self._fail("无法规划到辅助泊车入口页面")
            else:
                self._no_plan(
                    f"子目标“{getattr(goal, 'goal', self.goal_index)}”的候选页面均不可达"
                )
            return

        self.phase = UOGControllerPhase.COMPLETED

    async def _complete_current_goal(
        self,
        *,
        refresh_page_before_next_goal: bool = False,
    ) -> None:
        if self.goal_index < len(self.goals):
            goal = self.goals[self.goal_index]
            self.completed_goals.append(
                str(getattr(goal, "goal", self.target_page_id or self.goal_index))
            )
            if self._goal_type(goal) == "navigate" and self.current_page_id:
                self.completed_goal_pages[int(getattr(goal, "order", self.goal_index + 1))] = (
                    self.current_page_id
                )
        self.goal_index += 1
        self.candidate_index = 0
        self.active_candidate = None
        self.target_page_id = None
        self.target_page_name = None
        self.planned_path = []
        self.path_actions = []
        self.path_step = 0
        self.pending_action = None
        self.last_action = None
        self.action_retry_count = 0
        self.delegate_anchor_page_id = None
        self.phase = UOGControllerPhase.READY

        if self.goal_index >= len(self.goals):
            self.phase = UOGControllerPhase.COMPLETED
            logger.info("[UOGController] 全部子目标完成")
            return

        if refresh_page_before_next_goal:
            self.phase = UOGControllerPhase.WAITING_FOR_PAGE
            self.unknown_observation_count = 0
            logger.info(
                "[UOGController] 页内子目标完成，等待PSE重新定位后继续后续子目标"
            )
            return
        await self._plan_current_goal()

    async def _handle_action_failure(self, reason: str) -> None:
        self.action_retry_count += 1
        self.pending_action = None
        if self.action_retry_count <= self.max_action_retries:
            if self._current_goal_type() == "assisted_parking":
                self.phase = (
                    UOGControllerPhase.OPENING_PARKING_PAGE
                    if self.last_action is not None
                    and self.last_action.action_type == "open_parking_page"
                    else UOGControllerPhase.NAVIGATING_TO_PARKING_ENTRY
                )
            elif self._current_goal_type() == "in_page_action":
                self.phase = (
                    UOGControllerPhase.MODEL_DELEGATED
                    if self.current_page_id == self.delegate_anchor_page_id
                    else UOGControllerPhase.MODEL_DELEGATE_RECOVERING
                )
            else:
                self.phase = UOGControllerPhase.READY
            logger.warning(
                "[UOGController] 当前路径步骤重试 %s/%s: %s",
                self.action_retry_count,
                self.max_action_retries,
                reason,
            )
            return

        self.action_retry_count = 0
        if self._current_goal_type() == "assisted_parking":
            self._fail(f"辅助泊车入口动作重试耗尽: {reason}")
            return
        if self._current_goal_type() == "in_page_action":
            self._fail(f"页内子任务重试耗尽: {reason}")
            return
        self.candidate_index += 1
        self.replan_count += 1
        await self._plan_current_goal(preserve_candidate=True)

    async def _finish_planned_path(self) -> None:
        if self._current_goal_type() == "assisted_parking":
            self.planned_path = [self.current_page_id] if self.current_page_id else []
            self.path_actions = []
            self.path_step = 0
            self.pending_action = None
            self.phase = UOGControllerPhase.OPENING_PARKING_PAGE
            return
        if self._current_goal_type() == "in_page_action":
            self.planned_path = [self.current_page_id] if self.current_page_id else []
            self.path_actions = []
            self.path_step = 0
            self.pending_action = None
            self._enter_model_delegation()
            return
        await self._complete_current_goal()

    def _enter_model_delegation(self) -> None:
        self.phase = UOGControllerPhase.MODEL_DELEGATED
        logger.info(
            "[UOGController] 到达目标页%s，页内任务交给模型: %s",
            self.target_page_id,
            self._current_goal_instruction(),
        )

    def _delegate_action(self) -> UOGAtomicAction:
        delegated_instruction = self._current_goal_instruction()
        return UOGAtomicAction(
            action_type="delegate",
            action_description=delegated_instruction,
            args={
                "delegated_instruction": delegated_instruction,
                "target_page_id": self.target_page_id,
            },
            source_page_id=self.current_page_id,
            expected_page_id=None,
            goal_index=self.goal_index,
            goal_type=self._current_goal_type(),
            goal_count=len(self.goals),
            path_step=self.path_step,
            requires_worker=True,
            delegated_instruction=delegated_instruction,
            target_page_id=self.target_page_id,
            delegate_anchor_page_id=self.delegate_anchor_page_id,
            control_reason="target_page_model_handoff",
        )

    def _current_goal_instruction(self) -> str:
        if self.goal_index < len(self.goals):
            goal = self.goals[self.goal_index]
            delegated = str(
                getattr(goal, "delegated_instruction", "") or ""
            ).strip()
            if delegated:
                return delegated
            text = str(getattr(goal, "goal", "") or "").strip()
            if text:
                return text
        return self.instruction

    @staticmethod
    def _parking_action_args(goal: Any) -> dict:
        operation = getattr(goal, "parking_operation", None)
        direction = getattr(goal, "parking_direction", None)
        return {
            "operation": getattr(operation, "value", operation),
            "direction": getattr(direction, "value", direction),
            "entry_page_id": getattr(goal, "parking_entry_page_id", None),
        }

    @staticmethod
    def _goal_type(goal: Any) -> str:
        value = getattr(goal, "goal_type", "navigate")
        return str(getattr(value, "value", value) or "navigate")

    def _current_goal_type(self) -> Optional[str]:
        if self.goal_index >= len(self.goals):
            return None
        return self._goal_type(self.goals[self.goal_index])

    def _resolve_delegate_anchor(self, goal: Any) -> Optional[str]:
        anchor_order = getattr(goal, "anchor_goal_order", None)
        if anchor_order is None:
            return self.initial_page_id
        return self.completed_goal_pages.get(int(anchor_order))

    def _record_page(self, page_id: Optional[str]) -> None:
        if page_id and page_id not in self.visited_pages:
            self.visited_pages.append(page_id)

    def _fail(self, reason: str) -> None:
        self.phase = UOGControllerPhase.FAILED
        self.failure_reason = reason
        logger.error("[UOGController] %s", reason)

    def _no_plan(self, reason: str) -> None:
        """Stop UOG control without treating an unavailable plan as task failure."""
        self.phase = UOGControllerPhase.NO_PLAN
        self.failure_reason = None
        self.no_plan_reason = reason
        self.active_candidate = None
        self.target_page_id = None
        self.target_page_name = None
        self.planned_path = []
        self.path_actions = []
        self.path_step = 0
        self.pending_action = None
        self.delegate_anchor_page_id = None
        logger.info(
            "[UOGController] NO_PLAN: %s；交给正常模型链路",
            reason,
        )

    @staticmethod
    def _swipe_coordinates(direction: str) -> tuple[list[int], list[int]]:
        coordinates = {
            "right": ([200, 500], [800, 500]),
            "left": ([800, 500], [200, 500]),
            "up": ([500, 800], [500, 200]),
            "down": ([500, 200], [500, 800]),
        }
        return coordinates.get(direction, ([300, 500], [700, 500]))

    @staticmethod
    def _direction_cn(direction: str) -> str:
        return {
            "right": "右",
            "left": "左",
            "up": "上",
            "down": "下",
        }.get(direction, "")
