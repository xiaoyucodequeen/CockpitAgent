"""独立导航模块

负责将系统恢复到已知起始状态（通常是 Home 页面）。
导航步数**不计入**主任务 max_steps 和 click_budget。

v3 策略：
- 首选 press_home() 直接回主页（最可靠）
- 目标解析委托 TargetResolver（领域语义匹配 + 歧义消解）
- 保留 BFS 最短路径规划（接收精确 page_id）
- 支持手势转移（swipe_left/right/up/down）
- 导航失败时尝试多次 press_home() fallback

集成点：
    UITARSTestManager.execute_test 开头调用 navigator.navigate_to("home")
"""
import asyncio
import json
import logging
from typing import Optional

from sqlalchemy import select

from database.models.knowledge import KnowledgePage, KnowledgeTransition, KnowledgeElement

logger = logging.getLogger("navigator")


def _bbox_to_action_coordinate(bbox: list) -> tuple[int, int] | None:
    """把库存的 0-1 或 0-1000 bbox 转为 1000×1000 动作坐标系中心点。

    历史数据可能是 0-1000；新数据统一为 0-1。这里自动识别并兼容两者。
    """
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


class Navigator:
    """独立导航模块 (v3)

    用法:
        navigator = Navigator(db_session_factory, execution_backend)
        # 精确 page_id 导航
        success = await navigator.navigate_to("uog_main_day", max_attempts=3)
        # 自然语言导航（委托 TargetResolver 语义解析）
        success = await navigator.navigate_to("电子手册", max_attempts=3)
        # BFS 最短路径查询（接收精确 page_id）
        paths = await navigator.find_paths("uog_main_day", "uog_bluetooth", top_k=1)
    """

    def __init__(
        self,
        db_session_factory,
        execution_backend=None,
        device_id: str = "default",
        remap_coordinate_fn=None,
        connection_manager=None,
        operation_manager=None,
    ):
        self.db_session_factory = db_session_factory
        self.execution_backend = execution_backend
        self.device_id = device_id
        self.remap_coordinate_fn = remap_coordinate_fn
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager

    # ===== 公开 API =====

    async def find_paths(
        self,
        start_page_id: str,
        target_page_id: str,
        top_k: int = 1,
    ) -> list[dict]:
        """从 start_page_id 到 target_page_id 的 Top-k 最短路径 (v3)

        v3 变更：target 必须是精确的 page_id（由 TargetResolver 解析得到）。
        不再进行模糊搜索，仅执行纯 BFS 路径规划。

        Args:
            start_page_id: 起始页面 ID
            target_page_id: 目标页面 ID（精确值）
            top_k: 返回最多几条路径（目前仅支持1条最短路径）

        Returns:
            [{
                "target_page_id": "...",
                "target_page_name": "...",
                "path": ["start", "...", "target"],
                "length": N,
                "actions": [{"action": "click", "coordinate": [x, y]}, ...]
            }]
            按 path 长度升序排列。未找到则返回空列表。
        """
        # 获取目标页面名称
        target_name = target_page_id
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_name)
                .where(
                    KnowledgePage.device_id == self.device_id,
                    KnowledgePage.page_id == target_page_id,
                )
            )
            row = result.first()
            if row and row[0]:
                target_name = row[0]

        # BFS 最短路径
        path = await self._find_path(start_page_id, target_page_id)
        if path:
            actions = await self._build_path_actions(path)
            return [{
                "target_page_id": target_page_id,
                "target_page_name": target_name,
                "path": path,
                "length": len(path),
                "actions": actions,
            }]

        logger.warning(f"[Navigator] 未找到从 '{start_page_id}' 到 '{target_page_id}' 的路径")
        return []

    async def navigate_to(
        self,
        target: str,
        max_attempts: int = 3,
        get_frame_fn=None,
        classify_page_fn=None,
        current_page_id: Optional[str] = None,
    ) -> bool:
        """导航到目标页面

        v3: 目标解析委托 TargetResolver（领域语义匹配），
        不再使用LCS字符串匹配。

        Args:
            target: 目标页面 ID（如 "uog_main_day"）或自然语言（如 "电子手册"）
            max_attempts: 最大尝试次数
            get_frame_fn: 获取当前帧的异步函数 () -> bytes（可选，用于验证）
            classify_page_fn: 页面分类函数 (frame) -> page_id（可选，用于验证）
            current_page_id: 当前页面ID（用于目标解析时的消歧，可选）

        Returns:
            True if 导航成功或已在目标页面
        """
        if not self.execution_backend:
            logger.warning("Navigator 未配置 execution_backend，跳过导航")
            return False

        # 判断 target 是否是已知 page_id
        target_page_id = target
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePage.page_id)
                .where(
                    KnowledgePage.device_id == self.device_id,
                    KnowledgePage.page_id == target,
                )
            )
            is_known_page = result.first() is not None

        if not is_known_page:
            # v3: 自然语言目标，委托 TargetResolver 解析
            from agents.target_resolver import TargetResolver

            resolver = TargetResolver(
                db_session_factory=self.db_session_factory,
                device_id=self.device_id,
            )
            result = await resolver.resolve(
                instruction=target,
                current_page_id=current_page_id,
                top_k=1,
            )
            if not result.sub_goals or not result.sub_goals[0].candidates:
                logger.error(f"[Navigator] TargetResolver 无法解析目标: '{target}'")
                return False
            target_page_id = result.sub_goals[0].candidates[0].page_id
            logger.info(
                f"[Navigator] TargetResolver 解析 '{target}' → {target_page_id} "
                f"(conf={result.sub_goals[0].candidates[0].confidence:.2f})"
            )

        # v2：所有导航都先按 Home，再尝试路径
        for attempt in range(1, max_attempts + 1):
            logger.info(f"[Navigator] 导航到 {target_page_id}，尝试 {attempt}/{max_attempts}")

            # 1. 先按 Home（最可靠的起点）
            await self._press_home()
            await asyncio.sleep(1.5)

            # 2. 如果目标就是 home 类的页面，直接验证
            if target_page_id in ("uog_main_day", "uog_main_night1", "uog_main_night2", "home"):
                if await self._verify_page(target_page_id, get_frame_fn, classify_page_fn):
                    logger.info(f"[Navigator] 成功到达 {target_page_id}")
                    return True
                continue

            # 3. 尝试按 UOG 路径导航（如果有转移信息）
            path = await self._find_path("uog_main_day", target_page_id)
            if path:
                logger.info(f"[Navigator] 找到路径: {' -> '.join(path)}")
                success = await self._follow_path(path, get_frame_fn, classify_page_fn)
                if success:
                    return True
            else:
                logger.warning(f"[Navigator] 未找到从 home 到 {target_page_id} 的路径")

        logger.error(f"[Navigator] 导航到 {target_page_id} 失败（{max_attempts} 次尝试）")
        return False

    async def reset_to_home(self, max_attempts: int = 2) -> bool:
        """重置到主页（不验证，快速恢复）"""
        if not self.execution_backend:
            return False
        for i in range(max_attempts):
            await self._press_home()
            await asyncio.sleep(1.0)
        return True

    async def navigate_with_coverage(
        self,
        target_pages: set[str],
        max_steps: int = 50,
        current_page_id: Optional[str] = None,
        get_frame_fn=None,
        classify_page_fn=None,
    ) -> dict:
        """覆盖率导向导航 — 在固定步数内覆盖尽可能多的目标页面

        区别于 navigate_to（单目标最短路径），此方法使用 CoveragePlanner
        生成贪心覆盖序列，适合 exploration 场景。

        Args:
            target_pages: 需要覆盖的目标页面 ID 集合
            max_steps: 最大步数限制
            current_page_id: 当前页面ID（可选，默认从 classify_page_fn 获取）
            get_frame_fn: 获取当前帧的异步函数 () -> bytes（可选，用于验证）
            classify_page_fn: 页面分类函数 (frame) -> page_id（可选，用于验证）

        Returns:
            {
                "success": bool,
                "visited_pages": list[str],
                "sequence": list[dict],
                "steps_executed": int,
                "targets_covered": int,
                "targets_total": int,
            }
        """
        if not self.execution_backend:
            logger.warning("Navigator 未配置 execution_backend，跳过覆盖率导航")
            return {
                "success": False,
                "visited_pages": [],
                "sequence": [],
                "steps_executed": 0,
                "targets_covered": 0,
                "targets_total": len(target_pages),
            }

        # 获取当前页面
        if not current_page_id and get_frame_fn and classify_page_fn:
            frame = await get_frame_fn()
            current_page_id = await classify_page_fn(frame) if frame else "uog_main_day"
        current_page_id = current_page_id or "uog_main_day"

        # 创建 CoveragePlanner 并生成序列
        from agents.coverage_planner import CoveragePlanner

        planner = CoveragePlanner(self.db_session_factory, device_id=self.device_id)
        sequence = await planner.generate_sequence(
            target_pages=target_pages,
            max_steps=max_steps,
            current_page=current_page_id,
        )

        if not sequence:
            logger.info("[Navigator] CoveragePlanner 返回空序列")
            return {
                "success": True,
                "visited_pages": [current_page_id],
                "sequence": [],
                "steps_executed": 0,
                "targets_covered": 0,
                "targets_total": len(target_pages),
            }

        # 执行序列
        visited: set[str] = {current_page_id}
        executed = 0

        for i, action in enumerate(sequence):
            action_type = action.get("action_type", "click")
            args = action.get("args", {})

            try:
                if action_type == "click":
                    coord = args.get("coordinate", [500, 500])
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "click", "args": {"coordinate": coord}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )
                else:
                    logger.warning(
                        f"[Navigator] CoveragePlanner 返回未知动作类型: {action_type}，跳过"
                    )
                    continue

                await asyncio.sleep(1.5)
                executed += 1

            except Exception as e:
                logger.warning(f"[Navigator] 覆盖率导航动作执行失败: {e}")
                break

            # 验证当前页面
            if get_frame_fn and classify_page_fn:
                try:
                    frame = await get_frame_fn()
                    actual_page = await classify_page_fn(frame) if frame else None
                    if actual_page:
                        visited.add(actual_page)
                        logger.debug(
                            f"[Navigator] 覆盖率导航 step={i}: 到达 {actual_page}"
                        )
                except Exception as e:
                    logger.warning(f"[Navigator] 页面验证失败: {e}")

        targets_covered = len(visited & target_pages)
        logger.info(
            f"[Navigator] 覆盖率导航完成: {executed}/{len(sequence)} 步执行, "
            f"覆盖 {targets_covered}/{len(target_pages)} 个目标"
        )

        return {
            "success": targets_covered > 0,
            "visited_pages": list(visited),
            "sequence": sequence,
            "steps_executed": executed,
            "targets_covered": targets_covered,
            "targets_total": len(target_pages),
        }

    # ===== 内部方法 =====

    async def _press_home(self):
        """按主页按钮"""
        try:
            coord = [500, 950]
            if self.remap_coordinate_fn:
                coord = self.remap_coordinate_fn(coord)
            await self.execution_backend.execute(
                action={"action_type": "click", "args": {"coordinate": coord}},
                connection_manager=self.connection_manager,
                operation_manager=self.operation_manager,
            )
        except Exception as e:
            logger.warning(f"press_home 失败: {e}")

    async def _verify_page(
        self,
        target_page_id: str,
        get_frame_fn=None,
        classify_page_fn=None,
    ) -> bool:
        """验证当前页面是否为目标页面"""
        if not get_frame_fn or not classify_page_fn:
            # 无验证手段，假设成功
            return True
        frame = await get_frame_fn()
        if frame is None:
            return False
        current_page = await classify_page_fn(frame)
        return current_page == target_page_id

    async def _find_path(self, start_page_id: str, target_page_id: str) -> Optional[list[str]]:
        """在 UOG 中查找最短路径（BFS）"""
        if start_page_id == target_page_id:
            return [start_page_id]

        async with self.db_session_factory() as db:
            # 加载当前 device 的所有转移
            result = await db.execute(
                select(KnowledgeTransition.source_page_id, KnowledgeTransition.target_page_id)
                .where(KnowledgeTransition.device_id == self.device_id)
            )
            edges = [(row[0], row[1]) for row in result.all()]

        if not edges:
            return None

        # BFS
        from collections import deque
        adj = {}
        for src, dst in edges:
            adj.setdefault(src, []).append(dst)

        queue = deque([(start_page_id, [start_page_id])])
        visited = {start_page_id}

        while queue:
            current, path = queue.popleft()
            for neighbor in adj.get(current, []):
                if neighbor == target_page_id:
                    return path + [neighbor]
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, path + [neighbor]))

        return None

    async def _build_path_actions(self, path: list[str]) -> list[dict]:
        """为路径中的每一步构建动作描述"""
        actions = []
        for i in range(len(path) - 1):
            trigger = await self._find_trigger_element(path[i], path[i + 1])
            if trigger:
                actions.append(trigger)
            else:
                actions.append({"action": "unknown", "coordinate": None})
        return actions

    async def _follow_path(
        self,
        path: list[str],
        get_frame_fn=None,
        classify_page_fn=None,
    ) -> bool:
        """按路径逐步执行动作（支持 click 和 swipe/scroll）"""
        for i in range(len(path) - 1):
            current = path[i]
            target = path[i + 1]
            # 查找触发转移的元素或手势
            trigger = await self._find_trigger_element(current, target)
            if not trigger:
                logger.warning(f"[Navigator] 未找到 {current} -> {target} 的触发方式")
                return False

            action_type = trigger.get("action", "click")
            try:
                if action_type == "click":
                    coord = trigger.get("coordinate", [500, 500])
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "click", "args": {"coordinate": coord}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )

                elif action_type in ("swipe_right", "scroll_right"):
                    # 从屏幕中央偏左滑到右侧
                    coord = [400, 500]
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "swipe", "args": {"coordinate": coord, "direction": "right"}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )

                elif action_type in ("swipe_left", "scroll_left"):
                    coord = [600, 500]
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "swipe", "args": {"coordinate": coord, "direction": "left"}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )

                elif action_type in ("swipe_up", "scroll_up"):
                    coord = [500, 600]
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "swipe", "args": {"coordinate": coord, "direction": "up"}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )

                elif action_type in ("swipe_down", "scroll_down"):
                    coord = [500, 400]
                    if self.remap_coordinate_fn:
                        coord = self.remap_coordinate_fn(coord)
                    await self.execution_backend.execute(
                        action={"action_type": "swipe", "args": {"coordinate": coord, "direction": "down"}},
                        connection_manager=self.connection_manager,
                        operation_manager=self.operation_manager,
                    )

                else:
                    logger.warning(f"[Navigator] 未知动作类型: {action_type}，跳过")
                    return False

                await asyncio.sleep(1.5)

            except Exception as e:
                logger.warning(f"[Navigator] 动作执行失败: {e}")
                return False

            # 验证是否到达目标页面
            if get_frame_fn and classify_page_fn:
                frame = await get_frame_fn()
                actual = await classify_page_fn(frame) if frame else None
                if actual != target:
                    logger.warning(f"[Navigator] 页面验证失败: 期望 {target}, 实际 {actual}")
                    return False

        return True

    async def _find_trigger_element(self, source_page_id: str, target_page_id: str) -> Optional[dict]:
        """查找触发页面转移的元素坐标或手势信息

        Returns:
            click 转移: {"action": "click", "coordinate": [cx, cy]}
            手势转移: {"action": "swipe_right", "coordinate": None}
            未找到: None
        """
        async with self.db_session_factory() as db:
            # 查找 transition（包括 trigger_element_id 为空的手势转移）
            result = await db.execute(
                select(KnowledgeTransition.trigger_element_id, KnowledgeTransition.action)
                .where(
                    KnowledgeTransition.device_id == self.device_id,
                    KnowledgeTransition.source_page_id == source_page_id,
                    KnowledgeTransition.target_page_id == target_page_id,
                )
            )
            row = result.first()
            if not row:
                return None

            trigger_element_id, action = row[0], row[1]

            # 手势转移：trigger_element_id 为空或 null
            if not trigger_element_id:
                return {"action": action or "swipe_right", "coordinate": None}

            # 查找元素坐标和名称
            result = await db.execute(
                select(KnowledgeElement.position, KnowledgeElement.display_text)
                .where(
                    KnowledgeElement.device_id == self.device_id,
                    KnowledgeElement.element_id == trigger_element_id,
                )
            )
            elem_row = result.first()
            if not elem_row:
                return {"action": action or "click", "coordinate": None, "element_id": trigger_element_id, "element_name": trigger_element_id}

            position, display_text = elem_row[0], elem_row[1]
            element_name = display_text or trigger_element_id

            if not position:
                return {
                    "action": action or "click",
                    "coordinate": None,
                    "element_id": trigger_element_id,
                    "element_name": element_name,
                }

            try:
                pos_data = json.loads(position)
                bbox = pos_data.get("bbox", [])
                coord_pair = _bbox_to_action_coordinate(bbox)
                if coord_pair:
                    cx, cy = coord_pair
                    return {
                        "action": action or "click",
                        "coordinate": [cx, cy],
                        "element_id": trigger_element_id,
                        "element_name": element_name,
                    }
            except Exception:
                pass

            return {
                "action": action or "click",
                "coordinate": None,
                "element_id": trigger_element_id,
                "element_name": element_name,
            }
