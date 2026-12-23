"""目标解析器 —— 车载IVI测试领域语义解析（v2：本地匹配为主，LLM兜底）

核心创新：
1. 四级本地快速匹配（零延迟）：精确id → 页面名子串 → 元素名子串 → 同义词词典
2. LLM语义消歧兜底：仅当本地不确定时触发，prompt极简（仅页面名称列表）
3. 同名消歧：UOG图结构（BFS距离）辅助判断
4. 规则驱动分解：基于连接词切分，零LLM调用

架构：
    resolve(instruction)
        → _decompose_goals()      [规则驱动，零LLM]
        → _load_pages()            [缓存页面+元素]
        → _local_match()           [四级本地匹配，主路径]
        → _semantic_fallback()     [LLM兜底，条件触发]
        → _disambiguate()          [图距离加权]
        → 排序输出

集成点：
- UITARSTestManager.execute_test() 入口调用
- Navigator.find_paths() 接收精确 page_id
"""

import json
import logging
import re
from collections import deque
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import select

from database.models.knowledge import KnowledgePage, KnowledgeTransition

logger = logging.getLogger("target_resolver")


# ===== 配置：连接词列表（多目标分解） =====

_ACTION_START_BODY = (
    r"请|点击|点开|打开|进入|前往|去到|去|启动|选择|查看|访问|"
    r"开启|关闭|返回|在\s*页内"
)
_ACTION_START = rf"(?:{_ACTION_START_BODY})"
_GOAL_SPLIT_PATTERN = re.compile(
    rf"\s*(?:，|,|；|;|然后|接着|之后|"
    rf"再(?=\s*{_ACTION_START})|并(?=\s*{_ACTION_START})|\band\b|\bthen\b)\s*",
    flags=re.IGNORECASE,
)
_PARKING_ACTION_START = (
    rf"(?:{_ACTION_START_BODY}|泊入|自动\s*泊入|"
    r"向\s*(?:左|前|右)\s*(?:自动\s*)?泊出)"
)
_PARKING_GOAL_SPLIT_PATTERN = re.compile(
    rf"\s*(?:，|,|；|;|然后|接着|之后|"
    rf"再(?=\s*{_PARKING_ACTION_START})|并(?=\s*{_PARKING_ACTION_START})|\band\b|\bthen\b)\s*",
    flags=re.IGNORECASE,
)
_IN_PAGE_PREFIX = re.compile(r"^\s*在\s*页内\s*")

# ===== 配置：车载IVI页面同义词词典 =====

_PAGE_SYNONYMS: dict[str, list[str]] = {
    "uog_bluetooth": ["蓝牙", "耳机", "配对", "Bluetooth", "连耳机", "连设备"],
    "uog_settings": ["设置", "系统", "配置", "preference", "system"],
    "uog_music": ["音乐", "歌曲", "播放器", "music", "audio"],
    "uog_navigation": ["导航", "地图", "路线", "navigation", "map", "去哪"],
    "uog_avm": ["全景", "影像", "倒车", "周围", "AVM", "camera"],
    "uog_energy": ["能源", "电量", "续航", "能耗", "energy", "battery"],
    "uog_applist": ["应用", "app", "程序", "软件", "applist"],
    "uog_display": ["显示", "亮度", "屏幕", "display", "brightness"],
    "uog_sound": ["声音", "音量", "音效", "audio", "sound", "speaker"],
    "uog_weather": ["天气", "forecast", "weather"],
    "uog_manual": ["手册", "说明书", "指南", "manual", "guide"],
}


# ===== Pydantic 输出模型 =====


class TargetCandidate(BaseModel):
    """目标候选"""

    page_id: str = Field(..., description="页面ID")
    page_name: str = Field(..., description="页面名称")
    confidence: float = Field(..., description="最终加权置信度 (0.0~1.0)", ge=0.0, le=1.0)
    llm_confidence: float = Field(0.0, description="LLM原始置信度（本地匹配为0）", ge=0.0, le=1.0)
    graph_distance: int = Field(-1, description="从当前页面到该候选的BFS距离 (-1=不可达)")
    reasoning: str = Field("", description="匹配理由")
    target_element: Optional[str] = Field(None, description="目标元素名称（如果目标是页面内元素）")
    match_source: str = Field("unknown", description="匹配来源: exact_id/page_name/element_name/synonym/llm")
    matched_source_page: Optional[str] = Field(None, description="命中元素所在的源页面ID")
    matched_element_id: Optional[str] = Field(None, description="命中的元素ID")
    transition_action: Optional[str] = Field(None, description="命中元素对应的跳转动作")


class GoalType(str, Enum):
    """Execution owner for one resolved sub-goal."""

    NAVIGATE = "navigate"
    IN_PAGE_ACTION = "in_page_action"
    ASSISTED_PARKING = "assisted_parking"


class ResolvedGoal(BaseModel):
    """解析后的子目标"""

    goal: str = Field(..., description="子目标描述")
    order: int = Field(..., description="执行顺序")
    goal_type: GoalType = Field(GoalType.NAVIGATE, description="子目标执行类型")
    delegated_instruction: Optional[str] = Field(
        None, description="交给页内模型的指令（已去掉类型标记）"
    )
    anchor_goal_order: Optional[int] = Field(
        None, description="页内任务绑定的最近导航或泊车子目标序号"
    )
    parking_operation: Optional[Literal["park_in", "park_out"]] = Field(
        None, description="专用泊车操作"
    )
    parking_direction: Optional[Literal["left", "forward", "right"]] = Field(
        None, description="泊出方向；泊入任务为空"
    )
    parking_entry_page_id: Optional[str] = Field(
        None, description="进入专用泊车页面前的稳定入口页"
    )
    candidates: list[TargetCandidate] = Field(default_factory=list, description="Top-K候选（已消歧排序）")


class TargetResolutionResult(BaseModel):
    """目标解析结果"""

    original_instruction: str = Field(..., description="原始指令")
    sub_goals: list[ResolvedGoal] = Field(default_factory=list, description="子目标列表")
    used_llm: bool = Field(False, description="本次解析是否触发了LLM兜底")
    validation_error: Optional[str] = Field(None, description="执行前任务校验失败原因")


# ===== Prompt 模板（LLM兜底，极简） =====

SEMANTIC_FALLBACK_PROMPT = """你是车载IVI系统的语义匹配助手。

可用页面列表：
{pages_json}

用户意图："{goal}"
当前页面："{current_page_id}"

请从可用页面中选择最匹配的Top-{top_k}个候选。
注意：理解用户的真实意图，不要字面匹配。

输出JSON格式：
{{
  "candidates": [
    {{
      "page_id": "页面ID",
      "page_name": "页面名称",
      "confidence": 0.92,
      "reasoning": "为什么匹配"
    }}
  ]
}}
"""


class TargetResolver:
    """车载IVI测试目标解析器（v2：本地匹配为主，LLM兜底）

    用法:
        resolver = TargetResolver(db_session_factory, device_id="default")
        result = await resolver.resolve(
            instruction="打开蓝牙并调高音量",
            current_page_id="uog_main_day",
            top_k=3,
        )
        # result.sub_goals[0].candidates[0].page_id == "uog_bluetooth"
    """

    def __init__(
        self,
        db_session_factory,
        device_id: str = "default",
        model_base_url: Optional[str] = None,
        model_id: Optional[str] = None,
        model_api_key: Optional[str] = None,
        allow_llm_fallback: bool = True,
        enable_assisted_parking: bool = False,
        parking_entry_page_id: Optional[str] = None,
    ):
        self.db_session_factory = db_session_factory
        self.device_id = device_id
        self.allow_llm_fallback = allow_llm_fallback
        self.enable_assisted_parking = enable_assisted_parking
        self.parking_entry_page_id = parking_entry_page_id

        # 模型配置（支持外部注入，默认从settings读取）
        if model_base_url and model_id and model_api_key:
            self._model_base_url = model_base_url
            self._model_id = model_id
            self._model_api_key = model_api_key
        else:
            from config.settings import MODEL_BASE_URL, MODEL_ID, MODEL_API_KEY

            self._model_base_url = MODEL_BASE_URL
            self._model_id = MODEL_ID
            self._model_api_key = MODEL_API_KEY

        # 延迟初始化客户端
        self._client = None

        # 统计
        self._call_count = 0
        self._total_latency_ms = 0.0
        self._llm_call_count = 0

    # ===== 公开 API =====

    async def resolve(
        self,
        instruction: str,
        current_page_id: Optional[str] = None,
        top_k: int = 3,
        parking_operation: Optional[str] = None,
        parking_direction: Optional[str] = None,
    ) -> TargetResolutionResult:
        """解析用户指令为目标页面候选

        流程：规则分解 → 本地匹配 → LLM兜底(条件) → 消歧 → 排序

        Args:
            instruction: 用户自然语言指令
            current_page_id: 当前页面ID（用于消歧，可选）
            top_k: 每个子目标返回的候选数

        Returns:
            TargetResolutionResult: 包含子目标列表及每个子目标的Top-K候选
        """
        if not instruction or not instruction.strip():
            logger.warning("[TargetResolver] 空指令，返回空结果")
            return TargetResolutionResult(original_instruction="", sub_goals=[], used_llm=False)

        logger.info(
            f"[TargetResolver] 开始解析: '{instruction}' (current={current_page_id}, top_k={top_k})"
        )

        # 步骤1: 规则分解（零LLM）
        sub_goals_raw = self._decompose_goals(instruction)
        logger.info(f"[TargetResolver] 分解为 {len(sub_goals_raw)} 个子目标")

        # 步骤2: 加载可用页面列表（只需加载一次）
        pages = await self._load_pages()
        if not pages:
            logger.warning("[TargetResolver] 知识库无可用页面，导航子目标将没有候选")

        # 步骤3: 对每个子目标进行本地匹配 + 条件LLM兜底 + 消歧
        resolved_goals: list[ResolvedGoal] = []
        used_llm = False

        for goal_info in sub_goals_raw:
            goal_text = goal_info.get("goal", "")
            order = goal_info.get("order", 1)
            goal_type = GoalType(goal_info.get("goal_type", GoalType.NAVIGATE))
            delegated_instruction = goal_info.get("delegated_instruction")
            anchor_goal_order = goal_info.get("anchor_goal_order")

            if not goal_text:
                continue

            if goal_type == GoalType.ASSISTED_PARKING:
                operation = goal_info["parking_operation"]
                direction_value = goal_info.get("parking_direction")
                entry_page_id = self.parking_entry_page_id
                candidates = []
                if entry_page_id:
                    candidates.append(
                        TargetCandidate(
                            page_id=entry_page_id,
                            page_name=entry_page_id,
                            confidence=1.0,
                            reasoning="专用泊车入口页",
                            match_source="parking_entry",
                        )
                    )
                resolved_goals.append(
                    ResolvedGoal(
                        goal=goal_text,
                        order=order,
                        goal_type=goal_type,
                        anchor_goal_order=anchor_goal_order,
                        parking_operation=operation,
                        parking_direction=direction_value,
                        parking_entry_page_id=entry_page_id,
                        candidates=candidates,
                    )
                )
                continue

            if goal_type == GoalType.IN_PAGE_ACTION:
                resolved_goals.append(
                    ResolvedGoal(
                        goal=goal_text,
                        order=order,
                        goal_type=goal_type,
                        delegated_instruction=delegated_instruction,
                        anchor_goal_order=anchor_goal_order,
                        candidates=[],
                    )
                )
                logger.info(
                    "[TargetResolver] 页内子目标 '%s': anchor_goal_order=%s",
                    goal_text,
                    anchor_goal_order,
                )
                continue

            # 3a. 本地匹配（主路径，零延迟）
            local_candidates = self._local_match(goal_text, pages)
            # 没有 KnowledgeTransition 的 element_name 只能说明组件位于某页，
            # 不能证明该页就是导航目标。页内操作必须由“在页内”显式声明。
            candidates = [
                candidate
                for candidate in local_candidates
                if candidate.match_source != "element_name"
            ]
            logger.info(
                f"[TargetResolver] 本地匹配 '{goal_text}': {len(candidates)} 个候选"
            )

            # 3b. 判断是否需要LLM兜底
            has_only_unlinked_elements = bool(local_candidates) and not candidates
            need_llm = (
                bool(pages)
                and not has_only_unlinked_elements
                and self._need_llm_fallback(candidates)
            )
            if need_llm and self.allow_llm_fallback:
                logger.info(f"[TargetResolver] 触发LLM兜底: '{goal_text}'")
                llm_candidates = await self._semantic_fallback(
                    goal=goal_text,
                    pages=pages,
                    current_page_id=current_page_id,
                    top_k=top_k,
                )
                candidates = self._merge_candidates(candidates, llm_candidates)
                used_llm = True
            elif need_llm:
                logger.info(
                    "[TargetResolver] 本地匹配不足，但UOG快速模式已禁用LLM兜底: '%s'",
                    goal_text,
                )

            # 3c. 消歧（图距离加权）
            if current_page_id and candidates:
                candidates = await self._disambiguate(candidates, current_page_id)
            elif candidates:
                for c in candidates:
                    if c.confidence == 0.0:
                        c.confidence = c.llm_confidence or 0.5

            # 3d. 按置信度降序排序，取Top-K
            candidates.sort(key=lambda c: c.confidence, reverse=True)
            candidates = candidates[:top_k]

            resolved_goals.append(ResolvedGoal(
                goal=goal_text,
                order=order,
                goal_type=goal_type,
                delegated_instruction=delegated_instruction,
                anchor_goal_order=anchor_goal_order,
                candidates=candidates,
            ))

            if candidates:
                logger.info(
                    f"[TargetResolver] 子目标 '{goal_text}': "
                    f"top={candidates[0].page_id} conf={candidates[0].confidence:.2f} "
                    f"src={candidates[0].match_source}"
                )

        # 按order排序
        resolved_goals.sort(key=lambda g: g.order)

        validation_error = None
        if self.enable_assisted_parking:
            validation_error = self._validate_parking_goals(
                resolved_goals,
                parking_operation=parking_operation,
                parking_direction=parking_direction,
            )

        result = TargetResolutionResult(
            original_instruction=instruction,
            sub_goals=resolved_goals,
            used_llm=used_llm,
            validation_error=validation_error,
        )

        logger.info(
            f"[TargetResolver] 解析完成: {len(result.sub_goals)} 个子目标, "
            f"used_llm={used_llm}, avg_latency={self.avg_latency_ms:.0f}ms"
        )
        return result

    @property
    def avg_latency_ms(self) -> float:
        """平均LLM调用延迟"""
        if self._llm_call_count == 0:
            return 0.0
        return self._total_latency_ms / self._llm_call_count

    # ===== 步骤1: 多目标分解（规则驱动，零LLM） =====

    def _decompose_goals(self, instruction: str) -> list[dict]:
        """基于连接词和显式页内标记的规则分解（零LLM）。

        所有连接词通过同一正则一次切分，避免逗号和“然后”等混用时
        只拆出部分目标。以“在页内”开头的子句明确归类为页内操作；
        其余子句一律按页面导航处理。

        Returns:
            [{"goal": str, "order": int, "goal_type": str, ...}, ...]
        """
        instruction = instruction.strip()
        if not instruction:
            return []

        split_pattern = (
            _PARKING_GOAL_SPLIT_PATTERN
            if self.enable_assisted_parking
            else _GOAL_SPLIT_PATTERN
        )
        parts = [part.strip() for part in split_pattern.split(instruction)]
        parts = [part for part in parts if part]
        if not parts:
            return []

        goals: list[dict] = []
        latest_anchor_order: Optional[int] = None
        for index, part in enumerate(parts, start=1):
            parking_intent = None
            if self.enable_assisted_parking:
                from parking_assist.intent import infer_direct_parking_intent

                parking_intent = infer_direct_parking_intent(part)
            if parking_intent is not None:
                goals.append(
                    {
                        "goal": part,
                        "order": index,
                        "goal_type": GoalType.ASSISTED_PARKING.value,
                        "delegated_instruction": None,
                        "anchor_goal_order": None,
                        "parking_operation": parking_intent.operation.value,
                        "parking_direction": (
                            parking_intent.direction.value
                            if parking_intent.direction is not None
                            else None
                        ),
                    }
                )
                latest_anchor_order = index
                continue

            if _IN_PAGE_PREFIX.match(part):
                delegated = _IN_PAGE_PREFIX.sub("", part, count=1).strip()
                goals.append(
                    {
                        "goal": part,
                        "order": index,
                        "goal_type": GoalType.IN_PAGE_ACTION.value,
                        "delegated_instruction": delegated or part,
                        "anchor_goal_order": latest_anchor_order,
                    }
                )
                continue

            latest_anchor_order = index
            goals.append(
                {
                    "goal": part,
                    "order": index,
                    "goal_type": GoalType.NAVIGATE.value,
                    "delegated_instruction": None,
                    "anchor_goal_order": None,
                }
            )
        return goals

    def _validate_parking_goals(
        self,
        goals: list[ResolvedGoal],
        *,
        parking_operation: Optional[str],
        parking_direction: Optional[str],
    ) -> Optional[str]:
        """Validate the single typed parking goal before any physical action."""
        parking_goals = [
            goal
            for goal in goals
            if goal.goal_type == GoalType.ASSISTED_PARKING
        ]
        if len(parking_goals) > 1:
            return "一个任务最多只能包含一个辅助泊车子目标"
        if not parking_goals:
            if parking_operation is not None or parking_direction is not None:
                return "请求包含泊车参数，但任务文本中没有明确的泊车动作子句"
            return None

        goal = parking_goals[0]
        if not goal.parking_entry_page_id:
            return "辅助泊车入口页面未配置"
        if (
            goal.parking_operation == "park_out"
            and goal.parking_direction is None
        ):
            return "自动泊出任务必须明确指定左、前或右方向"
        if (
            goal.parking_operation == "park_in"
            and goal.parking_direction is not None
        ):
            return "自动泊入任务不能携带泊出方向"

        if parking_operation is not None:
            if parking_operation not in {"park_in", "park_out"}:
                return f"不支持的泊车操作参数: {parking_operation}"
            if parking_operation != goal.parking_operation:
                return "任务文本与 parking_operation 参数冲突"

        if parking_direction is not None:
            if goal.parking_operation != "park_out":
                return "parking_direction 只能用于自动泊出任务"
            if parking_direction not in {"left", "forward", "right"}:
                return f"不支持的泊出方向参数: {parking_direction}"
            if parking_direction != goal.parking_direction:
                return "任务文本与 parking_direction 参数冲突"

        return None

    # ===== 步骤2: 四级本地匹配（主路径，零延迟） =====

    def _local_match(self, goal: str, pages: list[dict]) -> list[TargetCandidate]:
        """四级本地匹配

        优先级（从高到低）：
        L1. 精确page_id匹配（confidence=1.0）
        L2. 页面名称子串匹配（confidence=0.85~0.95）
        L3. 元素名称子串匹配（有跳转时优先返回target_page，confidence=0.90~0.96；否则返回元素所在页）
        L4. 同义词词典匹配（confidence=0.82）

        Args:
            goal: 子目标文本
            pages: 可用页面列表（含元素）

        Returns:
            TargetCandidate列表（已去重，同一page_id保留最高置信度）
        """
        goal_lower = self._normalize_goal_for_matching(goal)
        candidates: list[TargetCandidate] = []

        # L1: 精确page_id匹配
        for p in pages:
            if goal_lower == p["page_id"].lower():
                candidates.append(TargetCandidate(
                    page_id=p["page_id"],
                    page_name=p["page_name"] or p["page_id"],
                    confidence=1.0,
                    llm_confidence=0.0,
                    graph_distance=-1,
                    reasoning=f"精确page_id匹配: {p['page_id']}",
                    target_element=None,
                    match_source="exact_id",
                ))

        # L2: 页面名称子串匹配
        for p in pages:
            pname = (p["page_name"] or "").lower().strip()
            if not pname:
                continue
            if goal_lower in pname or pname in goal_lower:
                is_exact = goal_lower == pname
                score = 0.95 if is_exact else 0.85
                candidates.append(TargetCandidate(
                    page_id=p["page_id"],
                    page_name=p["page_name"] or p["page_id"],
                    confidence=score,
                    llm_confidence=0.0,
                    graph_distance=-1,
                    reasoning=f"页面名称{'精确' if is_exact else '子串'}匹配: '{pname}'",
                    target_element=None,
                    match_source="page_name",
                ))

        pages_by_id = {p["page_id"]: p for p in pages}

        # L3: 元素名称子串匹配
        for p in pages:
            for elem in p.get("elements", []):
                if not elem:
                    continue
                elem_name = elem.get("display_text") if isinstance(elem, dict) else elem
                if not elem_name:
                    continue
                elem_lower = elem_name.lower().strip()
                if goal_lower in elem_lower or elem_lower in goal_lower:
                    is_exact = goal_lower == elem_lower
                    transition = elem.get("transition") if isinstance(elem, dict) else None
                    if transition and transition.get("target_page_id"):
                        target_page_id = transition["target_page_id"]
                        target_page = pages_by_id.get(target_page_id, {})
                        score = 0.96 if is_exact else 0.90
                        candidates.append(TargetCandidate(
                            page_id=target_page_id,
                            page_name=target_page.get("page_name") or target_page_id,
                            confidence=score,
                            llm_confidence=0.0,
                            graph_distance=-1,
                            reasoning=(
                                f"元素{'精确' if is_exact else '子串'}匹配: '{elem_name}' "
                                f"在页面 '{p['page_name']}' 内，点击后跳转至 {target_page_id}"
                            ),
                            target_element=elem_name,
                            match_source="element_transition",
                            matched_source_page=p["page_id"],
                            matched_element_id=elem.get("element_id"),
                            transition_action=transition.get("action"),
                        ))
                        continue

                    score = 0.88 if is_exact else 0.78
                    candidates.append(TargetCandidate(
                        page_id=p["page_id"],
                        page_name=p["page_name"] or p["page_id"],
                        confidence=score,
                        llm_confidence=0.0,
                        graph_distance=-1,
                        reasoning=f"元素{'精确' if is_exact else '子串'}匹配: '{elem_name}' 在页面 '{p['page_name']}' 内",
                        target_element=elem_name,
                        match_source="element_name",
                        matched_source_page=p["page_id"],
                        matched_element_id=elem.get("element_id") if isinstance(elem, dict) else None,
                    ))

        # L4: 同义词词典匹配
        for p in pages:
            page_id = p["page_id"]
            synonyms = _PAGE_SYNONYMS.get(page_id, [])
            for syn in synonyms:
                syn_lower = syn.lower().strip()
                if syn_lower in goal_lower or goal_lower in syn_lower:
                    candidates.append(TargetCandidate(
                        page_id=page_id,
                        page_name=p["page_name"] or page_id,
                        confidence=0.82,
                        llm_confidence=0.0,
                        graph_distance=-1,
                        reasoning=f"同义词匹配: '{syn}' → {page_id}",
                        target_element=None,
                        match_source="synonym",
                    ))

        # 去重：同一page_id保留最高置信度
        best_by_page: dict[str, TargetCandidate] = {}
        for c in candidates:
            existing = best_by_page.get(c.page_id)
            if existing is None or c.confidence > existing.confidence:
                best_by_page[c.page_id] = c

        return list(best_by_page.values())

    @staticmethod
    def _normalize_goal_for_matching(goal: str) -> str:
        """Remove operation verbs before matching UOG page/element names.

        Without this normalization, ``点击设置`` only matches an element whose
        complete name is literally ``设置`` and misses ``车辆设置``.  The
        operation itself is represented by KnowledgeTransition; target
        matching should focus on the object phrase.
        """
        normalized = goal.lower().strip()
        normalized = re.sub(
            r"^(?:请(?:帮我)?|帮我)?\s*"
            r"(?:点击|点开|打开|进入|前往|去到|去|启动|选择|查看|访问|开启)\s*",
            "",
            normalized,
        ).strip()
        normalized = re.sub(
            r"^(?:click|open|enter|launch|select|visit|go\s+to)\s+",
            "",
            normalized,
            flags=re.IGNORECASE,
        ).strip()
        return normalized or goal.lower().strip()

    def _need_llm_fallback(self, candidates: list[TargetCandidate]) -> bool:
        """判断是否需要LLM语义兜底

        触发条件（任一）：
        1. 本地匹配无结果
        2. 有≥2个候选且最高置信度 < 0.9
        """
        if not candidates:
            return True
        if len(candidates) >= 2:
            max_conf = max(c.confidence for c in candidates)
            if max_conf < 0.9:
                return True
        return False

    def _merge_candidates(
        self,
        local: list[TargetCandidate],
        llm: list[TargetCandidate],
    ) -> list[TargetCandidate]:
        """合并本地和LLM候选列表（去重，保留更高置信度）"""
        merged: dict[str, TargetCandidate] = {}
        for c in local:
            merged[c.page_id] = c
        for c in llm:
            existing = merged.get(c.page_id)
            if existing is None or c.confidence > existing.confidence:
                merged[c.page_id] = c
        return list(merged.values())

    # ===== 步骤3: LLM语义兜底（条件触发） =====

    async def _semantic_fallback(
        self,
        goal: str,
        pages: list[dict],
        current_page_id: Optional[str],
        top_k: int,
    ) -> list[TargetCandidate]:
        """LLM语义消歧兜底

        Prompt极简：仅页面名称列表（不含元素详情），减少token。
        """
        # 构建极简页面列表（仅id+name，~50 token）
        pages_minimal = [
            {"page_id": p["page_id"], "page_name": p["page_name"] or p["page_id"]}
            for p in pages
        ]
        pages_json = json.dumps(pages_minimal, ensure_ascii=False)

        prompt = SEMANTIC_FALLBACK_PROMPT.format(
            pages_json=pages_json,
            goal=goal,
            current_page_id=current_page_id or "未知",
            top_k=top_k,
        )

        try:
            response = await self._call_llm(
                prompt=prompt,
                max_tokens=300,
                temperature=0.1,
            )

            data = json.loads(response)
            raw_candidates = data.get("candidates", [])

            candidates: list[TargetCandidate] = []
            for rc in raw_candidates:
                page_id = rc.get("page_id", "")
                page_info = next((p for p in pages if p["page_id"] == page_id), None)
                if not page_info:
                    logger.warning(f"[TargetResolver] LLM返回未知page_id: {page_id}，跳过")
                    continue

                llm_conf = min(max(float(rc.get("confidence", 0.5)), 0.0), 1.0)
                candidates.append(TargetCandidate(
                    page_id=page_id,
                    page_name=page_info.get("page_name", page_id),
                    confidence=llm_conf,
                    llm_confidence=llm_conf,
                    graph_distance=-1,
                    reasoning=rc.get("reasoning", "LLM语义匹配"),
                    target_element=None,
                    match_source="llm",
                ))

            # 过滤低置信度
            candidates = [c for c in candidates if c.llm_confidence >= 0.5]
            return candidates

        except json.JSONDecodeError as e:
            logger.warning(f"[TargetResolver] LLM兜底JSON解析失败: {e}")
            return []
        except Exception as e:
            logger.warning(f"[TargetResolver] LLM兜底失败: {e}")
            return []

    # ===== 步骤4: 同名消歧（UOG图距离加权） =====

    async def _disambiguate(
        self,
        candidates: list[TargetCandidate],
        current_page_id: str,
    ) -> list[TargetCandidate]:
        """同名候选消歧：结合UOG图距离重新计算置信度

        策略：
        - 计算从当前页面到每个候选的BFS最短路径
        - 路径越短 → 优先级越高（就近原则）
        - 最终分数 = confidence × (1 + α/(距离+1))
        """
        ALPHA = 0.3  # 图距离权重系数

        distances = await self._batch_bfs_distances(
            current_page_id, [c.page_id for c in candidates]
        )

        for cand in candidates:
            dist = distances.get(cand.page_id, -1)
            cand.graph_distance = dist

            base_conf = cand.confidence if cand.confidence > 0 else cand.llm_confidence

            if dist >= 0:
                weight = 1.0 + ALPHA / (dist + 1)
                cand.confidence = min(base_conf * weight, 1.0)
            else:
                cand.confidence = base_conf * 0.5

            logger.debug(
                f"[TargetResolver] 消歧: {cand.page_id} "
                f"base_conf={base_conf:.2f} dist={dist} final_conf={cand.confidence:.2f}"
            )

        return candidates

    async def _batch_bfs_distances(
        self,
        start_page_id: str,
        target_page_ids: list[str],
    ) -> dict[str, int]:
        """批量计算从start到多个target的BFS最短距离

        Returns:
            {page_id: distance, ...} (-1表示不可达)
        """
        if start_page_id in target_page_ids:
            return {start_page_id: 0}

        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgeTransition.source_page_id, KnowledgeTransition.target_page_id)
                .where(KnowledgeTransition.device_id == self.device_id)
            )
            edges = [(row[0], row[1]) for row in result.all()]

        if not edges:
            return {t: -1 for t in target_page_ids}

        adj: dict[str, list[str]] = {}
        for src, dst in edges:
            adj.setdefault(src, []).append(dst)

        queue = deque([(start_page_id, 0)])
        visited = {start_page_id}
        distances: dict[str, int] = {}
        targets_remaining = set(target_page_ids)

        while queue and targets_remaining:
            current, dist = queue.popleft()

            for neighbor in adj.get(current, []):
                if neighbor in targets_remaining:
                    distances[neighbor] = dist + 1
                    targets_remaining.discard(neighbor)

                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, dist + 1))

        for t in targets_remaining:
            distances[t] = -1

        return distances

    # ===== 辅助方法 =====

    async def _load_pages(self) -> list[dict]:
        """从数据库加载可用页面列表（含元素）"""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_id, KnowledgePage.page_name, KnowledgePage.description)
                .where(KnowledgePage.device_id == self.device_id)
                .order_by(KnowledgePage.page_id)
            )
            pages = []
            for pid, pname, desc in result.all():
                pages.append({
                    "page_id": pid,
                    "page_name": pname or pid,
                    "description": desc or "",
                    "elements": [],
                })

            page_index = {page["page_id"]: page for page in pages}

            # 加载元素列表
            from database.models.knowledge import KnowledgeElement
            result = await db.execute(
                select(
                    KnowledgeElement.page_id,
                    KnowledgeElement.element_id,
                    KnowledgeElement.display_text,
                )
                .where(KnowledgeElement.device_id == self.device_id)
            )
            elements_by_id: dict[tuple[str, str], dict] = {}
            for pid, eid, ename in result.all():
                if ename:
                    elem = {
                        "element_id": eid,
                        "display_text": ename,
                        "transition": None,
                    }
                    elements_by_id[(pid, eid)] = elem
                    page = page_index.get(pid)
                    if page:
                        page["elements"].append(elem)

            # 加载元素触发的跳转关系。元素命中时，TargetResolver 应返回最终目标页而不是入口页。
            result = await db.execute(
                select(
                    KnowledgeTransition.source_page_id,
                    KnowledgeTransition.trigger_element_id,
                    KnowledgeTransition.action,
                    KnowledgeTransition.target_page_id,
                )
                .where(KnowledgeTransition.device_id == self.device_id)
            )
            for source_page_id, trigger_element_id, action, target_page_id in result.all():
                elem = elements_by_id.get((source_page_id, trigger_element_id))
                if elem:
                    elem["transition"] = {
                        "action": action,
                        "target_page_id": target_page_id,
                    }
            return pages

    async def _call_llm(self, prompt: str, max_tokens: int = 300, temperature: float = 0.1) -> str:
        """调用LLM（统一入口）"""
        import time as time_module

        if self._client is None:
            import openai

            self._client = openai.AsyncOpenAI(
                api_key=self._model_api_key,
                base_url=self._model_base_url,
            )

        start_time = time_module.time()

        try:
            response = await self._client.chat.completions.create(
                model=self._model_id,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
            )

            content = response.choices[0].message.content or ""

            latency_ms = (time_module.time() - start_time) * 1000
            self._llm_call_count += 1
            self._total_latency_ms += latency_ms

            usage = response.usage
            if usage:
                logger.info(
                    f"[TargetResolver] LLM兜底: latency={latency_ms:.0f}ms, "
                    f"tokens={usage.total_tokens} (in={usage.prompt_tokens}, out={usage.completion_tokens})"
                )
            else:
                logger.info(f"[TargetResolver] LLM兜底: latency={latency_ms:.0f}ms")

            return content.strip()

        except Exception as e:
            latency_ms = (time_module.time() - start_time) * 1000
            logger.error(f"[TargetResolver] LLM兜底失败 ({latency_ms:.0f}ms): {e}")
            raise
