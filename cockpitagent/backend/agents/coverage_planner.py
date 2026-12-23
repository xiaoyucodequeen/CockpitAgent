"""覆盖率目标测试用例生成算法（CoveragePlanner）

区别于 BFS 的单源单目标最短路径，CoveragePlanner 解决"单源多目标覆盖序列生成"问题：
给定一组目标页面和步数预算，贪心选择每步能覆盖最多未访问目标页面的动作。

集成点：
    - Navigator.navigate_with_coverage(): 调用 CoveragePlanner 生成序列并执行
    - UITARSTestManager (exploration 模式): 注入覆盖率计划指导 Worker 探索
    - SelfLearningExplorer: 以未知区域为目标，指导自动探索

设计约束（来自 coverage_planner_spec.md）：
    1. 不引入复杂算法（UOG < 50 页，贪心足够）
    2. 不引入权重调参（无 α,β,γ,δ）
    3. reachable_pages 深度限制为 3
    4. 和 HSM 职责分离（只规划，不执行/不拦截）
"""

import json
import logging
import random
from collections import deque
from typing import Optional

from sqlalchemy import select

from database.models.knowledge import KnowledgeElement, KnowledgePage, KnowledgeTransition

logger = logging.getLogger("coverage_planner")

# ===== 坐标兼容：库存 bbox 可能是 0-1000（旧）或 0-1（新）=====

def _bbox_to_action_coordinate(bbox: list) -> tuple[int, int] | None:
    """把 0-1 或 0-1000 bbox 转成 1000×1000 动作坐标系中心点"""
    if not bbox or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    scale = 1000.0 if max(x1, y1, x2, y2) > 1.0 else 1.0
    cx = int((x1 + x2) / 2 / scale * 1000)
    cy = int((y1 + y2) / 2 / scale * 1000)
    return cx, cy


# ===== 场景硬编码映射（概念名 → 候选 page_id 集合）=====
# 实际运行时通过 _filter_existing_pages() 过滤为数据库中存在的子集
SCENARIO_MAP: dict[str, set[str]] = {
    "S1": {"uog_settings"},                       # 系统设置
    "S2": {"uog_music", "uog_bluetooth"},        # 娱乐通讯
    "S3": {"uog_panorama"},                      # 驾驶辅助（AVM 等探索后补充）
}

# 场景关键词映射（用于从 instruction 文本解析场景 ID）
SCENARIO_KEYWORDS: dict[str, list[str]] = {
    "S1": ["设置", "系统设置", "车辆设置", "settings"],
    "S2": ["娱乐", "通讯", "音乐", "蓝牙", "电话", "entertainment", "communication"],
    "S3": ["驾驶", "辅助", "全景", "影像", "AVM", "APA", "driving", "assist"],
}

# Home 键坐标（与 Navigator._press_home 一致）
_HOME_COORDINATE = [500, 950]


class CoveragePlanner:
    """覆盖率目标测试用例生成器

    用法：
        planner = CoveragePlanner(db_session_factory, device_id="default")
        # 基于场景生成序列
        seq = await planner.generate_for_scenario("S3", max_steps=50)
        # 基于自定义目标生成序列
        seq = await planner.generate_sequence({"uog_settings", "uog_music"}, max_steps=30)
    """

    def __init__(self, db_session_factory, device_id: str = "default"):
        self.db_session_factory = db_session_factory
        self.device_id = device_id

    # ===== 公开 API =====

    async def generate_sequence(
        self,
        target_pages: set[str],
        max_steps: int = 50,
        current_page: str = "uog_main_day",
    ) -> list[dict]:
        """贪心覆盖算法 — 生成动作序列以最大化目标页面覆盖

        Args:
            target_pages: 需要覆盖的目标页面 ID 集合
            max_steps: 最大步数限制
            current_page: 起始页面 ID

        Returns:
            Action 列表，每个 action 格式：{"action_type": "click", "args": {...}}
            空 target_pages 或 max_steps=0 时返回空列表
        """
        if not target_pages or max_steps <= 0:
            return []

        visited: set[str] = {current_page}
        sequence: list[dict] = []

        # 预加载当前 device 的全部转移关系到内存（UOG < 50 页，内存占用极小）
        transitions_map = await self._load_all_transitions()
        adjacency = self._build_adjacency(transitions_map)

        for step in range(max_steps):
            # 已全覆盖，提前终止
            if target_pages.issubset(visited):
                logger.info(
                    f"[CoveragePlanner] 步数 {step}: 目标已全部覆盖 "
                    f"({len(visited & target_pages)}/{len(target_pages)})"
                )
                break

            # 检查当前页面是否在 UOG 中
            if current_page not in adjacency and current_page not in {
                t[0] for t in transitions_map.keys()
            }:
                logger.warning(
                    f"[CoveragePlanner] 当前页面 '{current_page}' 不在 UOG 中，"
                    f"fallback 到 Home 键"
                )
                sequence.append(self._home_action())
                current_page = "uog_main_day"
                visited.add(current_page)
                continue

            # 获取当前页面的所有可点击元素
            elements = await self._get_elements_for_page(current_page)
            if not elements:
                logger.warning(
                    f"[CoveragePlanner] 页面 '{current_page}' 无元素数据，"
                    f"fallback 到 Home 键"
                )
                sequence.append(self._home_action())
                current_page = "uog_main_day"
                visited.add(current_page)
                continue

            # 对每个候选元素打分
            def score_element(element: KnowledgeElement) -> int:
                next_page = self._get_transition_target_from_map(
                    transitions_map, current_page, element.element_id
                )
                if next_page is None:
                    return 0

                # 从 next_page 可达的所有页面（depth=3，包含自身）
                reachable = self._bfs_reachable(adjacency, next_page, depth=3)
                # 新覆盖的目标页面数
                newly_covered = len((reachable | {next_page}) & target_pages - visited)
                # 附加奖励：next_page 本身在目标中但未访问
                if next_page in target_pages and next_page not in visited:
                    newly_covered += 1
                return newly_covered

            # 计算每个元素的分数
            scored = [(elem, score_element(elem)) for elem in elements]

            # 过滤掉 dock 栏元素（主页/电话/地图/导航/音乐/应用抽屉等通用图标）
            scored_non_dock = [
                (elem, sc)
                for elem, sc in scored
                if not self._is_dock_element(elem)
            ]

            best_element: Optional[KnowledgeElement] = None
            best_score = -1

            if scored_non_dock:
                # 优先选非 dock 栏元素
                best_element, best_score = max(scored_non_dock, key=lambda x: x[1])

            # 如果非 dock 栏全部评分为 0，且 dock 栏有更高分，也考虑 dock
            if best_score <= 0:
                scored_dock = [(elem, sc) for elem, sc in scored if self._is_dock_element(elem)]
                if scored_dock:
                    dock_best, dock_score = max(scored_dock, key=lambda x: x[1])
                    if dock_score > best_score:
                        best_element, best_score = dock_best, dock_score

            if best_element is None:
                # 没有任何可用元素，fallback 到 Home
                logger.warning(
                    f"[CoveragePlanner] 页面 '{current_page}' 无可用元素，"
                    f"fallback 到 Home 键"
                )
                sequence.append(self._home_action())
                current_page = "uog_main_day"
                visited.add(current_page)
                continue

            # 所有候选评分为 0 时，选择第一个非 dock 元素（避免完全卡住）
            if best_score == 0 and scored_non_dock:
                # 优先选未访问过目标页面相关的元素
                unvisited_targets = target_pages - visited
                if unvisited_targets:
                    # 尝试找一个能到达任何页面的元素（而非 None）
                    for elem, sc in scored_non_dock:
                        next_p = self._get_transition_target_from_map(
                            transitions_map, current_page, elem.element_id
                        )
                        if next_p is not None:
                            best_element = elem
                            break
                    else:
                        best_element = scored_non_dock[0][0]
                else:
                    best_element = scored_non_dock[0][0]

            # 生成 action
            action = self._element_to_action(best_element)
            sequence.append(action)

            # 状态更新
            next_page = self._get_transition_target_from_map(
                transitions_map, current_page, best_element.element_id
            )
            if next_page:
                visited.add(next_page)
                current_page = next_page
            else:
                # 无转移信息（理论上不应走到这里，因为打分已过滤），保守处理
                logger.warning(
                    f"[CoveragePlanner] 元素 '{best_element.element_id}' 无转移目标，"
                    f"保持当前页面"
                )

            logger.debug(
                f"[CoveragePlanner] step={step}: 选择 {best_element.element_id} "
                f"(score={best_score}) -> {next_page or 'unknown'}, "
                f"已覆盖 {len(visited & target_pages)}/{len(target_pages)}"
            )

        logger.info(
            f"[CoveragePlanner] 序列生成完成: {len(sequence)} 步, "
            f"覆盖 {len(visited & target_pages)}/{len(target_pages)} 个目标页面"
        )
        return sequence

    async def generate_for_scenario(
        self,
        scenario_id: str,
        max_steps: int = 50,
        current_page: str = "uog_main_day",
    ) -> list[dict]:
        """基于场景 ID 自动生成目标页面集合并生成覆盖序列

        Args:
            scenario_id: 场景 ID，如 "S1" / "S2" / "S3"
            max_steps: 最大步数限制
            current_page: 起始页面 ID

        Returns:
            Action 列表
        """
        scenario_id = scenario_id.upper()
        if scenario_id not in SCENARIO_MAP:
            raise ValueError(
                f"未知场景 ID: '{scenario_id}'. 可用场景: {list(SCENARIO_MAP.keys())}"
            )

        candidate_targets = SCENARIO_MAP[scenario_id]
        # 过滤为数据库中实际存在的页面
        existing_targets = await self._filter_existing_pages(candidate_targets)

        if not existing_targets:
            logger.warning(
                f"[CoveragePlanner] 场景 {scenario_id} 的目标页面 "
                f"{candidate_targets} 均不在 UOG 中，返回空序列"
            )
            return []

        logger.info(
            f"[CoveragePlanner] 场景 {scenario_id}: "
            f"候选目标 {len(candidate_targets)} 个，"
            f"UOG 中存在 {len(existing_targets)} 个: {existing_targets}"
        )
        return await self.generate_sequence(
            existing_targets, max_steps=max_steps, current_page=current_page
        )

    @staticmethod
    def parse_scenario_from_instruction(instruction: str) -> Optional[str]:
        """从自然语言指令中解析场景 ID

        示例：
            "探索系统设置功能" -> "S1"
            "看看驾驶辅助"     -> "S3"
            "打开音乐"         -> "S2"
        """
        if not instruction:
            return None

        instruction_lower = instruction.lower()
        for scenario_id, keywords in SCENARIO_KEYWORDS.items():
            for kw in keywords:
                if kw.lower() in instruction_lower:
                    return scenario_id
        return None

    # ===== 内部方法：UOG 查询 =====

    async def _get_elements_for_page(self, page_id: str) -> list[KnowledgeElement]:
        """获取某页面的所有可交互元素"""
        try:
            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(KnowledgeElement)
                    .where(
                        KnowledgeElement.page_id == page_id,
                        KnowledgeElement.device_id == self.device_id,
                    )
                    .order_by(KnowledgeElement.id)
                )
                return list(result.scalars().all())
        except Exception as e:
            logger.error(f"[CoveragePlanner] 查询元素失败 ({page_id}): {e}")
            return []

    async def _load_all_transitions(self) -> dict[tuple[str, str], str]:
        """预加载当前 device 的所有转移关系到内存

        Returns:
            {(source_page_id, trigger_element_id): target_page_id, ...}
            注意：trigger_element_id 为空字符串时表示手势转移，此处忽略
        """
        try:
            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(
                        KnowledgeTransition.source_page_id,
                        KnowledgeTransition.trigger_element_id,
                        KnowledgeTransition.target_page_id,
                    )
                    .where(KnowledgeTransition.device_id == self.device_id)
                )
                transitions = {}
                for src, trigger_id, tgt in result.all():
                    if trigger_id:  # 只保留有 trigger_element_id 的 click 转移
                        transitions[(src, trigger_id)] = tgt
                return transitions
        except Exception as e:
            logger.error(f"[CoveragePlanner] 加载转移关系失败: {e}")
            return {}

    async def _filter_existing_pages(self, candidate_pages: set[str]) -> set[str]:
        """过滤候选页面，只保留数据库中实际存在的"""
        try:
            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(KnowledgePage.page_id)
                    .where(
                        KnowledgePage.page_id.in_(list(candidate_pages)),
                        KnowledgePage.device_id == self.device_id,
                    )
                )
                existing = {row[0] for row in result.all()}
                return candidate_pages & existing
        except Exception as e:
            logger.error(f"[CoveragePlanner] 过滤页面存在性失败: {e}")
            return set()

    # ===== 内部方法：内存计算（无需 DB）=====

    @staticmethod
    def _build_adjacency(
        transitions_map: dict[tuple[str, str], str]
    ) -> dict[str, list[str]]:
        """从转移映射构建邻接表（用于 BFS 可达集）"""
        adj: dict[str, list[str]] = {}
        for (src, _), tgt in transitions_map.items():
            adj.setdefault(src, []).append(tgt)
        return adj

    @staticmethod
    def _get_transition_target_from_map(
        transitions_map: dict[tuple[str, str], str],
        from_page: str,
        element_id: str,
    ) -> Optional[str]:
        """从内存转移映射中查找目标页面"""
        return transitions_map.get((from_page, element_id))

    @staticmethod
    def _bfs_reachable(
        adjacency: dict[str, list[str]], page_id: str, depth: int = 3
    ) -> set[str]:
        """从某页面出发 BFS 可达的所有页面（限制深度，包含自身）"""
        reachable: set[str] = {page_id}
        if depth <= 0:
            return reachable

        queue = deque([(page_id, 0)])
        visited = {page_id}

        while queue:
            current, dist = queue.popleft()
            if dist >= depth:
                continue
            for neighbor in adjacency.get(current, []):
                reachable.add(neighbor)
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, dist + 1))

        return reachable

    # ===== 内部方法：元素 → Action 转换 =====

    @staticmethod
    def _element_to_action(element: KnowledgeElement) -> dict:
        """将 KnowledgeElement 转换为可执行 action dict"""
        action = {
            "action_type": "click",
            "args": {"element_id": element.element_id},
        }

        if element.display_text:
            action["args"]["element_name"] = element.display_text

        # 解析 position JSON 中的 bbox
        if element.position:
            try:
                pos_data = json.loads(element.position)
                bbox = pos_data.get("bbox", [])
                coord_pair = _bbox_to_action_coordinate(bbox)
                if coord_pair:
                    action["args"]["coordinate"] = [coord_pair[0], coord_pair[1]]
            except (json.JSONDecodeError, TypeError):
                pass

        return action

    @staticmethod
    def _home_action() -> dict:
        """生成 Home 键 action"""
        return {
            "action_type": "click",
            "args": {"coordinate": _HOME_COORDINATE, "element_name": "Home"},
        }

    # ===== 内部方法：工具函数 =====

    _DOCK_KEYWORDS = ("主页", "电话", "地图", "导航", "音乐", "应用抽屉", "应用列表")

    @classmethod
    def _is_dock_element(cls, element: KnowledgeElement) -> bool:
        """判断元素是否为底部 Dock 栏通用图标"""
        text = element.display_text or ""
        return any(text.startswith(kw) for kw in cls._DOCK_KEYWORDS)
