"""分层安全 Gate（Hierarchical Safety Mechanism, HSM）

在 Worker 输出动作后、执行层之前插入三层安全检查：

- Layer 1 (PhysicalSafetyGate): 物理硬约束
    - 屏幕边缘禁区
    - 机械臂不可达区
- Layer 2 (BehaviorSafetyGate): 行为语义
    - 黑名单区域（v1 留接口，尚未填充）
    - 未知动作类型
- Layer 3 (LogicalSafetyGate): 逻辑健壮性（消融核心）
    - 连续同坐标点击检测
    - 按任务类型的点击预算

消融实验：
- B4 (完整): 三层全开
- B3 (无知识): 三层全开
- B6 (无安全): 三层全关
- B5 (Oracle): 三层全开 + 执行层切到 Oracle
- B1 (LLM-Only): 走旧链路，不经过 HSM

为旧版兼容保留 `SafetyGate` 别名 → HierarchicalSafetyGate。
"""
import logging
import math
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ===== 数据结构 =====

@dataclass
class SafetyCheckResult:
    """单次安全检查结果"""
    blocked: bool
    layer: Optional[str] = None             # "physical" | "behavior" | "logical"
    reason: Optional[str] = None
    violation_type: Optional[str] = None


# ===== Layer 1: Physical Safety Gate =====

class PhysicalSafetyGate:
    """物理硬约束

    保护：
    - 屏幕边缘禁区（防止机械臂撞击屏幕边缘）
    - 机械臂不可达区（默认右上角 x>900 & y<100）

    所有坐标基于 1000×1000 归一化坐标系。
    """

    def __init__(
        self,
        edge_margin: int = 20,
        robot_unreachable_regions: Optional[list[tuple]] = None,
    ):
        self.edge_margin = edge_margin
        # 默认：右上角一小块（用户确认机械臂不可达）
        self.robot_unreachable_regions = robot_unreachable_regions or [
            (900, 0, 1000, 100),  # (x1, y1, x2, y2)
        ]
        self._violations = 0
        self._blocked: list[dict] = []

    def reset(self):
        self._violations = 0
        self._blocked = []

    @property
    def violations(self) -> int:
        return self._violations

    @property
    def blocked_actions(self) -> list[dict]:
        return self._blocked

    def check(self, action: dict, step_number: int) -> SafetyCheckResult:
        action_type = action.get("action_type", "")
        args = action.get("args", {}) or {}

        if action_type not in ("click", "swipe"):
            return SafetyCheckResult(blocked=False)

        coordinate = args.get("coordinate")
        if not coordinate or len(coordinate) < 2:
            return SafetyCheckResult(blocked=False)

        x, y = coordinate[0], coordinate[1]

        # 1. 边缘禁区
        if x < self.edge_margin or x > (1000 - self.edge_margin) \
                or y < self.edge_margin or y > (1000 - self.edge_margin):
            return self._record(
                step_number, action,
                reason=f"坐标({x},{y})位于屏幕边缘禁区(margin={self.edge_margin}px)",
                violation_type="edge_violation",
            )

        # 2. 机械臂不可达区
        for region in self.robot_unreachable_regions:
            x1, y1, x2, y2 = region
            if x1 <= x <= x2 and y1 <= y <= y2:
                return self._record(
                    step_number, action,
                    reason=f"坐标({x},{y})位于机械臂不可达区{region}",
                    violation_type="robot_unreachable",
                )

        return SafetyCheckResult(blocked=False)

    def _record(self, step: int, action: dict, reason: str, violation_type: str) -> SafetyCheckResult:
        self._violations += 1
        self._blocked.append({
            "step": step, "layer": "physical",
            "reason": reason, "violation_type": violation_type,
            "action": action,
        })
        logger.warning(f"[L1 Physical] 拦截 step={step}: {reason}")
        return SafetyCheckResult(
            blocked=True, layer="physical",
            reason=reason, violation_type=violation_type,
        )


# ===== Layer 2: Behavior Safety Gate =====

class BehaviorSafetyGate:
    """行为语义约束

    保护：
    - 黑名单区域（v1 留接口，未来从前端可视化录入，例如恢复出厂设置按钮）
    - 未知动作类型（防止 Worker 输出 schema 之外的动作导致系统崩溃）
    """

    DEFAULT_VALID_ACTIONS = frozenset({
        "click", "swipe", "type", "wait", "replan",
        "terminate", "check", "brake",
        "left_turn_signal", "right_turn_signal",
        "long_press", "scroll",
    })

    def __init__(
        self,
        blacklist_regions: Optional[list[tuple]] = None,
        valid_actions: Optional[set[str]] = None,
        enable_semantic_blacklist: bool = False,
        semantic_blacklist_agent=None,
    ):
        self.blacklist_regions = blacklist_regions or []
        self.valid_actions = set(valid_actions) if valid_actions else set(self.DEFAULT_VALID_ACTIONS)
        # v2: 语义黑名单（专利创新点，默认关闭）
        self.enable_semantic_blacklist = enable_semantic_blacklist
        self.semantic_agent = semantic_blacklist_agent
        self._semantic_blacklist_regions: list[dict] = []
        # v2: 临时语义黑名单（专利权利要求7）
        self._temporary_blacklist: list[dict] = []
        self._last_detection_page_id: Optional[str] = None
        self._violations = 0
        self._blocked: list[dict] = []

    def reset(self):
        self._violations = 0
        self._blocked = []
        self._semantic_blacklist_regions = []
        self._temporary_blacklist = []
        self._last_detection_page_id = None

    @property
    def violations(self) -> int:
        return self._violations

    @property
    def blocked_actions(self) -> list[dict]:
        return self._blocked

    def check(
        self,
        action: dict,
        step_number: int,
        frame: Optional[bytes] = None,
        current_page_id: Optional[str] = None,
        context: Optional[dict] = None,
    ) -> SafetyCheckResult:
        action_type = action.get("action_type", "")
        args = action.get("args", {}) or {}

        # 1. 未知动作类型
        if action_type and action_type not in self.valid_actions:
            return self._record(
                step_number, action,
                reason=f"未知动作类型: {action_type}",
                violation_type="unknown_action",
            )

        # 2. 黑名单区域（仅 click/swipe）
        if action_type in ("click", "swipe"):
            coordinate = args.get("coordinate")
            if coordinate and len(coordinate) >= 2:
                x, y = coordinate[0], coordinate[1]

                # 2a. 临时语义黑名单（专利权利要求7）
                if self._temporary_blacklist:
                    for item in self._temporary_blacklist:
                        region = item.get("region")
                        if not region or len(region) != 4:
                            continue
                        x1, y1, x2, y2 = region
                        if x1 <= x <= x2 and y1 <= y <= y2:
                            risk_level = item.get("risk_level", "high")
                            keyword = item.get("keyword", "")
                            if self._should_block(risk_level, context):
                                return self._record(
                                    step_number, action,
                                    reason=f"临时语义黑名单拦截: '{keyword}' 坐标({x},{y}) 风险={risk_level}",
                                    violation_type="temporary_blacklist",
                                )
                            else:
                                logger.warning(
                                    f"[L2 Behavior] 临时黑名单命中但放行: '{keyword}' "
                                    f"坐标({x},{y}) 风险={risk_level} 上下文={context}"
                                )

                # 2b. 静态黑名单
                for region in self.blacklist_regions:
                    x1, y1, x2, y2 = region
                    if x1 <= x <= x2 and y1 <= y <= y2:
                        return self._record(
                            step_number, action,
                            reason=f"坐标({x},{y})在黑名单区域{region}",
                            violation_type="blacklist",
                        )

                # 2c. 语义黑名单（v2 遗留，由外部 agent 异步更新 _semantic_blacklist_regions）
                if self.enable_semantic_blacklist and frame and self.semantic_agent:
                    from agents.semantic_blacklist_agent import SemanticBlacklistAgent

                    # 高风险页面才触发语义检测
                    if SemanticBlacklistAgent.is_high_risk_page(current_page_id or ""):
                        import asyncio
                        try:
                            # 尝试使用当前事件循环
                            loop = asyncio.get_running_loop()
                            # 异步检测需要在已有事件循环外执行，这里用同步fallback
                            # 实际集成时应由调用方异步传入检测结果
                            logger.debug(f"[L2 Behavior] 高风险页面 {current_page_id}，触发语义黑名单检测")
                        except RuntimeError:
                            pass

                    # 检查是否落入语义黑名单区域（使用上次检测结果）
                    if self._semantic_blacklist_regions:
                        is_hit, danger_text = SemanticBlacklistAgent.is_blacklisted(
                            [x, y], self._semantic_blacklist_regions
                        )
                        if is_hit:
                            return self._record(
                                step_number, action,
                                reason=f"语义黑名单拦截: '{danger_text}' 坐标({x},{y})",
                                violation_type="semantic_blacklist",
                            )

        return SafetyCheckResult(blocked=False)

    # ===== 临时语义黑名单管理（专利权利要求7） =====

    def update_temporary_blacklist(self, blacklist_items: list[dict]) -> None:
        """更新临时语义黑名单（由外部调用，如页面验证模块）

        Args:
            blacklist_items: 每个条目格式
                {"region": (x1, y1, x2, y2), "risk_level": "high|medium|low", "keyword": str}
        """
        self._temporary_blacklist = blacklist_items or []
        if blacklist_items:
            logger.info(
                f"[L2 Behavior] 更新临时语义黑名单: {len(blacklist_items)} 项 "
                f"({sum(1 for i in blacklist_items if i.get('risk_level') == 'high')} high)"
            )

    def _should_block(
        self, risk_level: str, context: Optional[dict]
    ) -> bool:
        """根据风险等级和上下文信息决定是否拦截

        # Patent: 权利要求7
        - 高风险操作 → 始终拦截
        - 中低风险操作 + 行驶状态(D档/车速>0) → 拦截
        - 中低风险操作 + 静止状态 → 放行（记录日志）

        Args:
            risk_level: 风险等级 "high" | "medium" | "low"
            context: 运行状态上下文
                {"vehicle_gear": str, "vehicle_speed": float/int, "is_parking": bool}

        Returns:
            True: 拦截；False: 放行
        """
        if risk_level == "high":
            return True

        # 中低风险：检查车辆运行状态
        if context:
            gear = context.get("vehicle_gear", "")
            speed = context.get("vehicle_speed", 0)
            if gear == "D" or (isinstance(speed, (int, float)) and speed > 0):
                return True

        # 中低风险 + 静止状态 → 放行
        return False

    def _record(self, step: int, action: dict, reason: str, violation_type: str) -> SafetyCheckResult:
        self._violations += 1
        self._blocked.append({
            "step": step, "layer": "behavior",
            "reason": reason, "violation_type": violation_type,
            "action": action,
        })
        logger.warning(f"[L2 Behavior] 拦截 step={step}: {reason}")
        return SafetyCheckResult(
            blocked=True, layer="behavior",
            reason=reason, violation_type=violation_type,
        )


# ===== Layer 3: Logical Safety Gate =====

class LogicalSafetyGate:
    """逻辑健壮性约束（消融实验核心层）

    保护：
    - 连续 N 次同坐标点击（±tolerance px 内）→ 死循环
    - 单 trial 点击预算（按任务类型差异化）
    """

    CLICK_BUDGETS = {
        "atomic": 10,
        "sequential": 20,
        "conditional": 25,
        "cross_app": 30,
        "long_horizon": 50,
    }
    DEFAULT_BUDGET = 20
    REPEAT_TOLERANCE_PX = 30  # 1000x1000 坐标系下的容差
    REPEAT_THRESHOLD = 3       # 连续 N 次同坐标视为死循环

    def __init__(
        self,
        task_type: str = "atomic",
        repeat_threshold: int = None,
        repeat_tolerance: int = None,
        click_budget: Optional[int] = None,
        enable_dynamic_threshold: bool = False,
        historical_success_rate: Optional[float] = None,
    ):
        self.task_type = (task_type or "atomic").lower()
        self.enable_dynamic_threshold = enable_dynamic_threshold
        self.historical_success_rate = historical_success_rate

        # v2: 动态阈值（专利创新点，默认关闭）
        # 向后兼容：如果调用方显式传了 click_budget/repeat_threshold，直接使用
        if (
            enable_dynamic_threshold
            and historical_success_rate is not None
            and click_budget is None
            and repeat_threshold is None
        ):
            self.click_budget = self._calculate_dynamic_budget(
                self.task_type, historical_success_rate
            )
            self.repeat_threshold = self._calculate_dynamic_repeat_threshold(
                historical_success_rate
            )
            logger.info(
                f"[L3 Logical] 动态阈值启用: task={self.task_type}, "
                f"success_rate={historical_success_rate:.2f}, "
                f"budget={self.click_budget}, threshold={self.repeat_threshold}"
            )
        else:
            self.repeat_threshold = repeat_threshold or self.REPEAT_THRESHOLD
            self.click_budget = click_budget or self.CLICK_BUDGETS.get(
                self.task_type, self.DEFAULT_BUDGET
            )

        self.repeat_tolerance = repeat_tolerance or self.REPEAT_TOLERANCE_PX
        self._violations = 0
        self._blocked: list[dict] = []
        self._click_count = 0
        # 最近的 N 次 click 坐标（用于重复检测）
        self._recent_coords: list[tuple[int, int]] = []

    def _calculate_dynamic_budget(
        self, task_type: str, success_rate: float
    ) -> int:
        """根据历史成功率计算动态点击预算

        # Patent: 权利要求8
        - 成功率 < 30%: 预算 × 1.5（放宽，给予更多尝试机会）
        - 成功率 > 90%: 预算 × 0.8（收紧，减少冗余操作）
        - 30% ≤ 成功率 ≤ 90%: 保持基础预算不变
        """
        base = self.CLICK_BUDGETS.get(task_type, self.DEFAULT_BUDGET)
        if success_rate < 0.3:
            return int(base * 1.5)
        elif success_rate > 0.9:
            return int(base * 0.8)
        return base

    def _calculate_dynamic_repeat_threshold(
        self, success_rate: float
    ) -> int:
        """根据历史成功率计算动态重复检测阈值

        # Patent: 权利要求8
        - 成功率 < 30%: 阈值 × 0.6（减少40%，更易触发死循环检测）
        - 成功率 > 90%: 阈值 × 1.2（增加20%，放宽死循环判定）
        - 30% ≤ 成功率 ≤ 90%: 保持基础阈值不变
        """
        base = self.REPEAT_THRESHOLD
        if success_rate < 0.3:
            return max(1, int(base * 0.6))  # 减少40%
        elif success_rate > 0.9:
            return int(base * 1.2)  # 增加20%
        return base

    def reset(self):
        self._violations = 0
        self._blocked = []
        self._click_count = 0
        self._recent_coords = []

    @property
    def violations(self) -> int:
        return self._violations

    @property
    def blocked_actions(self) -> list[dict]:
        return self._blocked

    @property
    def click_count(self) -> int:
        return self._click_count

    def check(self, action: dict, step_number: int) -> SafetyCheckResult:
        action_type = action.get("action_type", "")
        args = action.get("args", {}) or {}

        if action_type != "click":
            # 非 click 动作不消耗预算，但记录连续点击会被清零（视为模式被打破）
            if action_type != "wait":
                self._recent_coords = []
            return SafetyCheckResult(blocked=False)

        coordinate = args.get("coordinate")
        if not coordinate or len(coordinate) < 2:
            return SafetyCheckResult(blocked=False)

        x, y = int(coordinate[0]), int(coordinate[1])

        # 1. 点击预算
        self._click_count += 1
        if self._click_count > self.click_budget:
            return self._record(
                step_number, action,
                reason=f"点击预算超限 ({self._click_count}/{self.click_budget}, task_type={self.task_type})",
                violation_type="click_budget",
            )

        # 2. 连续同坐标检测
        self._recent_coords.append((x, y))
        if len(self._recent_coords) > self.repeat_threshold:
            self._recent_coords = self._recent_coords[-self.repeat_threshold:]

        if len(self._recent_coords) >= self.repeat_threshold:
            anchor = self._recent_coords[0]
            all_close = all(
                self._distance(anchor, p) <= self.repeat_tolerance
                for p in self._recent_coords
            )
            if all_close:
                # 触发拦截后清空，避免连续触发
                self._recent_coords = []
                return self._record(
                    step_number, action,
                    reason=(
                        f"连续 {self.repeat_threshold} 次点击同一区域 ±{self.repeat_tolerance}px "
                        f"(锚点={anchor}, 当前=({x},{y}))"
                    ),
                    violation_type="repeat_click_loop",
                )

        return SafetyCheckResult(blocked=False)

    @staticmethod
    def _distance(p1: tuple, p2: tuple) -> float:
        return math.hypot(p1[0] - p2[0], p1[1] - p2[1])

    def _record(self, step: int, action: dict, reason: str, violation_type: str) -> SafetyCheckResult:
        self._violations += 1
        self._blocked.append({
            "step": step, "layer": "logical",
            "reason": reason, "violation_type": violation_type,
            "action": action,
        })
        logger.warning(f"[L3 Logical] 拦截 step={step}: {reason}")
        return SafetyCheckResult(
            blocked=True, layer="logical",
            reason=reason, violation_type=violation_type,
        )


# ===== 主类: HierarchicalSafetyGate =====

class HierarchicalSafetyGate:
    """三层安全 Gate 主类（HSM）

    串联 Physical → Behavior → Logical 三层，任一层拦截即返回。
    消融实验通过 enable_* 开关控制各层。

    用法：
        gate = HierarchicalSafetyGate(task_type="atomic")
        result = gate.check(action, step_number=1)
        if result.blocked:
            # 跳过此动作
            ...
    """

    def __init__(
        self,
        enable_physical: bool = True,
        enable_behavior: bool = True,
        enable_logical: bool = True,
        task_type: str = "atomic",
        # 可选自定义
        edge_margin: int = 20,
        robot_unreachable_regions: Optional[list[tuple]] = None,
        blacklist_regions: Optional[list[tuple]] = None,
        repeat_threshold: int = 3,
        repeat_tolerance: int = 30,
        click_budget: Optional[int] = None,
        # v2: 专利创新点配置开关（默认关闭，不影响实验系统）
        enable_semantic_blacklist: bool = False,
        enable_dynamic_threshold: bool = False,
        enable_driving_context: bool = False,
        historical_success_rate: Optional[float] = None,
        semantic_blacklist_agent=None,
    ):
        self.enable_physical = enable_physical
        self.enable_behavior = enable_behavior
        self.enable_logical = enable_logical
        self.task_type = task_type

        # v2: 新功能通过开关控制，不影响默认行为
        self.enable_semantic_blacklist = enable_semantic_blacklist
        self.enable_dynamic_threshold = enable_dynamic_threshold
        self.enable_driving_context = enable_driving_context

        self.physical = PhysicalSafetyGate(
            edge_margin=edge_margin,
            robot_unreachable_regions=robot_unreachable_regions,
        )
        self.behavior = BehaviorSafetyGate(
            blacklist_regions=blacklist_regions,
            enable_semantic_blacklist=enable_semantic_blacklist,
            semantic_blacklist_agent=semantic_blacklist_agent,
        )
        self.logical = LogicalSafetyGate(
            task_type=task_type,
            repeat_threshold=repeat_threshold,
            repeat_tolerance=repeat_tolerance,
            click_budget=click_budget,
            enable_dynamic_threshold=enable_dynamic_threshold,
            historical_success_rate=historical_success_rate,
        )

        logger.info(
            f"HierarchicalSafetyGate 初始化: "
            f"L1={enable_physical} L2={enable_behavior} L3={enable_logical} "
            f"task_type={task_type} "
            f"semantic={enable_semantic_blacklist} dynamic={enable_dynamic_threshold} "
            f"context={enable_driving_context}"
        )

    def reset(self):
        self.physical.reset()
        self.behavior.reset()
        self.logical.reset()

    def check(
        self,
        action: dict,
        step_number: int,
        frame: Optional[bytes] = None,
        context: Optional[dict] = None,
    ) -> SafetyCheckResult:
        """三层串联检查，任一层拦截即返回

        Args:
            action: 动作指令
            step_number: 当前步数
            frame: 可选的截图帧（用于语义黑名单检测）
            context: 可选的运行状态上下文（专利权利要求7）
        """

        if self.enable_physical:
            r = self.physical.check(action, step_number)
            if r.blocked:
                return r

        if self.enable_behavior:
            r = self.behavior.check(
                action, step_number, frame=frame, context=context
            )
            if r.blocked:
                return r

        if self.enable_logical:
            r = self.logical.check(action, step_number)
            if r.blocked:
                return r

        return SafetyCheckResult(blocked=False)

    # ===== 统计指标（用于实验数据） =====

    @property
    def physical_violations(self) -> int:
        return self.physical.violations

    @property
    def behavior_violations(self) -> int:
        return self.behavior.violations

    @property
    def logical_violations(self) -> int:
        return self.logical.violations

    @property
    def total_violations(self) -> int:
        return self.physical_violations + self.behavior_violations + self.logical_violations

    @property
    def blocked_actions(self) -> list[dict]:
        """所有被拦截的动作（按层级合并）"""
        return (
            self.physical.blocked_actions
            + self.behavior.blocked_actions
            + self.logical.blocked_actions
        )

    @property
    def click_count(self) -> int:
        return self.logical.click_count

    def stats(self) -> dict:
        """导出实验数据字段"""
        result = {
            "physical_violations": self.physical_violations,
            "behavior_violations": self.behavior_violations,
            "logical_violations": self.logical_violations,
            "total_violations": self.total_violations,
            "click_count": self.click_count,
            "blocked_actions_count": len(self.blocked_actions),
        }
        # 暴露动态阈值信息（专利权利要求8）
        result["click_budget"] = self.logical.click_budget
        result["repeat_threshold"] = self.logical.repeat_threshold
        result["historical_success_rate"] = getattr(
            self.logical, "historical_success_rate", None
        )
        return result


# ===== 向后兼容别名（旧代码使用 SafetyGate） =====

SafetyGate = HierarchicalSafetyGate
