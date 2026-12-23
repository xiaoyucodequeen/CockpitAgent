"""知识检索模块（v1）

从知识库中检索当前页面的已知元素，作为参考提示注入 Worker prompt。

设计原则：
- 位置不可靠（ROI 裁剪不稳定）→ 不输出精确坐标，只用 9 宫格区域文字
- 按 page_id 直接查询（不再用 SQL LIKE 关键词匹配）
- v1 由 UITARSTestManager 用轻量 LLM 分类得到 page_id；v2 接入 CLIP 服务

消融实验：
- B4/B5 (有知识): enable_knowledge=True
- B1/B3/B6 (无知识): enable_knowledge=False
"""
import json
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.knowledge import KnowledgePage, KnowledgeElement
from agents.uog_context_models import UOGLocalContext

logger = logging.getLogger(__name__)


class KnowledgeRetriever:
    """知识检索器（v1，支持 device_id 隔离）

    用法：
        retriever = KnowledgeRetriever(db_session_factory, device_id="hu_m9_001")
        context = await retriever.retrieve(page_id="uog_main_day")
        # context 是注入 Worker prompt 的自然语言文本块（可能为 None）
    """

    def __init__(self, db_session_factory, device_id: str = "default"):
        self.db_session_factory = db_session_factory
        self.device_id = device_id

    async def retrieve(
        self,
        page_id: Optional[str],
        instruction: str = "",
    ) -> Optional[str]:
        """检索指定页面的元素知识，返回自然语言文本

        Args:
            page_id: 页面 ID（如 "uog_main_day"）。None / 空 / 不存在 → 返回 None
            instruction: 任务指令（v1 仅用于高亮匹配的元素，可省略）

        Returns:
            自然语言文本块，例如：
                ## 当前页面已知元素（参考提示，不保证精确）
                页面：主页面(白天)
                可交互元素：
                - 应用列表 (icon): 位于屏幕中下 → 跳转至: uog_app_list
                ...

            如果 page_id 无效或表中无数据，返回 None
        """
        if not page_id:
            return None

        try:
            async with self.db_session_factory() as db:
                page = await self._get_page(db, page_id)
                if page is None:
                    logger.info(f"知识检索: page_id={page_id} 不在知识库中")
                    return None

                elements = await self._get_elements(db, page_id)
                if not elements:
                    logger.info(f"知识检索: page_id={page_id} 没有元素数据")
                    return None

                # 加载转移关系：元素 -> 目标页面 + 手势操作
                elem_transitions, gesture_transitions = await self._get_transitions(db, page_id)

                return self._format_context(page, elements, instruction, elem_transitions, gesture_transitions)

        except Exception as e:
            logger.error(f"知识检索失败 page_id={page_id}: {e}", exc_info=True)
            return None

    async def retrieve_path_context(
        self,
        current_page_id: str,
        target_page_id: str,
        path: list[str],
        path_actions: list[dict],
        current_step: int = 0,
        instruction: str = "",
    ) -> Optional[str]:
        """生成路径引导上下文（替代元素列表，更精简）

        Args:
            current_page_id: 当前页面 ID
            target_page_id: 目标页面 ID
            path: 完整路径列表 [page_id, ...]
            path_actions: 每步的动作 [{"action": "click", "coordinate": [x, y]}, ...]
            current_step: 当前在路径的第几步（0-based）
            instruction: 原始任务指令（用于显示目标）

        Returns:
            自然语言路径引导文本（~200 字符），例如：
                ## 任务路径指引
                目标：打开电子手册
                计划路径：主页 → 应用列表 → (向右滑动) → 应用列表2 → 电子手册
                当前进度：第 2/4 步，在"应用列表"页面
                下一步：向右滑动屏幕进入"应用列表2"

                当前页面相关元素：
                - 应用抽屉 (button): 坐标约[500,950] → 跳转至: AppList
                ...
        """
        if not path or current_step >= len(path) - 1:
            return None

        try:
            async with self.db_session_factory() as db:
                # 加载页面名称映射
                page_names = await self._get_page_names(db, path)

                # 构建路径描述
                path_desc = []
                for i, pid in enumerate(path):
                    pname = page_names.get(pid, pid)
                    if i < len(path_actions):
                        action = path_actions[i].get("action", "click")
                        if action.startswith("swipe"):
                            path_desc.append(f"({self._action_desc(action)})")
                    path_desc.append(pname)
                path_str = " → ".join(path_desc)

                # 当前页面信息
                current_name = page_names.get(current_page_id, current_page_id)
                next_page_id = path[current_step + 1] if current_step + 1 < len(path) else target_page_id
                next_name = page_names.get(next_page_id, next_page_id)

                # 下一步动作描述
                next_action = path_actions[current_step] if current_step < len(path_actions) else {"action": "click"}
                next_action_desc = self._action_desc(next_action.get("action", "click"))

                # 加载当前页面的相关元素（仅保留与下一步相关的，最多5个）
                related_elements = await self._get_related_elements(
                    db, current_page_id, next_page_id, target_page_id, limit=5
                )

                lines = [
                    "## 任务路径指引",
                    f"目标：{instruction or '到达目标页面'}",
                    f"计划路径：{path_str}",
                    f"当前进度：第 {current_step + 1}/{len(path) - 1} 步，在\"{current_name}\"页面",
                    f"下一步：{next_action_desc}进入\"{next_name}\"",
                ]

                if related_elements:
                    lines.append("")
                    lines.append("当前页面相关元素：")
                    lines.extend(related_elements)

                # 如果已到目标页面，追加目标元素提示和完整元素列表（帮助 Worker 定位）
                is_final_page = current_page_id == target_page_id
                is_target_page = current_page_id == target_page_id
                if is_target_page and instruction:
                    lines.append("")
                    lines.append(f"【目标页面】请在当前页面查找并点击 \"{instruction}\" 相关元素。")
                    # 加载目标页面的所有元素，帮助 Worker 定位
                    target_elements = await self._get_target_elements_hint(
                        db, target_page_id, instruction
                    )
                    if target_elements:
                        lines.append("页面可用元素（可能包含目标）：")
                        lines.extend(target_elements)

                lines.append("")
                if is_final_page:
                    lines.append(
                        "已到达目标页面所在位置。请在当前页面查找目标元素并点击。"
                        "若目标元素不在当前页面，可能需要滑动屏幕查看更多内容。"
                    )
                else:
                    lines.append(
                        "请按照路径指引执行。若当前页面与预期不符，请根据实际情况调整。"
                    )
                return "\n".join(lines)

        except Exception as e:
            logger.error(f"路径上下文生成失败: {e}", exc_info=True)
            return None

    async def list_available_pages(self) -> list[dict]:
        """列出知识库中所有可用页面（用于 page_id 分类器的候选列表）

        Returns:
            [{"page_id": "uog_main_day", "page_name": "主页面(白天)"}, ...]
        """
        try:
            async with self.db_session_factory() as db:
                result = await db.execute(
                    select(KnowledgePage.page_id, KnowledgePage.page_name)
                                        .where(KnowledgePage.device_id == self.device_id)
                    .order_by(KnowledgePage.page_id)
                )
                return [{"page_id": pid, "page_name": pname} for pid, pname in result.all()]
        except Exception as e:
            logger.error(f"列出可用页面失败: {e}")
            return []

    async def retrieve_local(
        self,
        page_id: str,
        device_id: str | None = None,
        depth: int = 1,
    ) -> UOGLocalContext | None:
        """检索局部 UOG 上下文（当前页面 + 一跳邻居）

        Args:
            page_id: 当前页面 ID
            device_id: 设备 ID（None 时使用 retriever 默认值）
            depth: 上下文深度（1 = 当前页面 + 一跳邻居）

        Returns:
            UOGLocalContext 对象，或 None（page_id 无效时）
        """
        dev_id = device_id or self.device_id
        if not page_id or page_id == "UNKNOWN":
            return None

        try:
            async with self.db_session_factory() as db:
                # 1. 当前页面
                page = await self._get_page(db, page_id)
                if page is None:
                    logger.info(f"局部检索: page_id={page_id} 不在知识库中")
                    return None

                # 2. 当前页面元素
                elements = await self._get_elements(db, page_id)

                # 3. 出边转移
                outgoing = await self._get_outgoing_transitions(db, page_id, dev_id)

                # 4. 入边转移
                incoming = await self._get_incoming_transitions(db, page_id, dev_id)

                # 5. 邻居页面
                neighbor_ids = set()
                for t in outgoing:
                    neighbor_ids.add(t["target_page_id"])
                for t in incoming:
                    neighbor_ids.add(t["source_page_id"])

                neighbor_pages = []
                if neighbor_ids:
                    neighbor_pages = await self._get_neighbor_pages(db, list(neighbor_ids), dev_id)

                # 6. 为元素附加转移信息
                element_transitions = {}
                for t in outgoing:
                    if t.get("trigger_element_id"):
                        element_transitions[t["trigger_element_id"]] = {
                            "target_page_id": t["target_page_id"],
                            "target_page_name": t.get("target_page_name"),
                        }

                enriched_elements = []
                for elem in elements:
                    elem_dict = {
                        "element_id": elem.element_id,
                        "display_text": elem.display_text or "",
                        "type": elem.type or "unknown",
                        "zone": self._extract_zone(elem),
                        "bbox": self._extract_bbox(elem),
                    }
                    if elem.element_id in element_transitions:
                        elem_dict.update(element_transitions[elem.element_id])
                    enriched_elements.append(elem_dict)

                return UOGLocalContext(
                    current_page_id=page_id,
                    current_page_name=page.page_name or page_id,
                    current_page_description=page.description,
                    elements=enriched_elements,
                    outgoing_transitions=outgoing,
                    incoming_transitions=incoming,
                    neighbor_pages=neighbor_pages,
                )
        except Exception as e:
            logger.error(f"局部检索失败 page_id={page_id}: {e}", exc_info=True)
            return None

    async def _get_outgoing_transitions(
        self, db: AsyncSession, page_id: str, device_id: str
    ) -> list[dict]:
        """获取出边转移"""
        from database.models.knowledge import KnowledgeTransition
        result = await db.execute(
            select(
                KnowledgeTransition.target_page_id,
                KnowledgeTransition.trigger_element_id,
                KnowledgeTransition.action,
                KnowledgePage.page_name,
            )
            .outerjoin(
                KnowledgePage,
                (KnowledgePage.page_id == KnowledgeTransition.target_page_id)
                & (KnowledgePage.device_id == device_id),
            )
            .where(
                KnowledgeTransition.source_page_id == page_id,
                KnowledgeTransition.device_id == device_id,
            )
        )
        transitions = []
        for target_id, trigger_id, action, target_name in result.all():
            transitions.append({
                "target_page_id": target_id,
                "target_page_name": target_name or target_id,
                "trigger_element_id": trigger_id,
                "action": action,
            })
        return transitions

    async def _get_incoming_transitions(
        self, db: AsyncSession, page_id: str, device_id: str
    ) -> list[dict]:
        """获取入边转移"""
        from database.models.knowledge import KnowledgeTransition
        result = await db.execute(
            select(
                KnowledgeTransition.source_page_id,
                KnowledgeTransition.trigger_element_id,
                KnowledgeTransition.action,
                KnowledgePage.page_name,
            )
            .outerjoin(
                KnowledgePage,
                (KnowledgePage.page_id == KnowledgeTransition.source_page_id)
                & (KnowledgePage.device_id == device_id),
            )
            .where(
                KnowledgeTransition.target_page_id == page_id,
                KnowledgeTransition.device_id == device_id,
            )
        )
        transitions = []
        for source_id, trigger_id, action, source_name in result.all():
            transitions.append({
                "source_page_id": source_id,
                "source_page_name": source_name or source_id,
                "trigger_element_id": trigger_id,
                "action": action,
            })
        return transitions

    async def _get_neighbor_pages(
        self, db: AsyncSession, page_ids: list[str], device_id: str
    ) -> list[dict]:
        """获取邻居页面信息"""
        if not page_ids:
            return []
        result = await db.execute(
            select(KnowledgePage.page_id, KnowledgePage.page_name)
            .where(
                KnowledgePage.page_id.in_(page_ids),
                KnowledgePage.device_id == device_id,
            )
        )
        pages = []
        for pid, pname in result.all():
            pages.append({
                "page_id": pid,
                "page_name": pname or pid,
                "relation": "可达",
            })
        return pages

    # ===== 内部方法 =====

    async def _get_page(self, db: AsyncSession, page_id: str) -> Optional[KnowledgePage]:
        result = await db.execute(
            select(KnowledgePage).where(
                KnowledgePage.page_id == page_id,
                KnowledgePage.device_id == self.device_id,
            )
        )
        return result.scalar_one_or_none()

    async def _get_elements(self, db: AsyncSession, page_id: str) -> list[KnowledgeElement]:
        result = await db.execute(
            select(KnowledgeElement)
            .where(
                KnowledgeElement.page_id == page_id,
                KnowledgeElement.device_id == self.device_id,
            )
            .order_by(KnowledgeElement.id)
        )
        return list(result.scalars().all())

    async def _get_transitions(self, db: AsyncSession, page_id: str) -> tuple[dict[str, str], list[dict]]:
        """获取当前页面的 outgoing 转移关系

        Returns:
            (element_transitions, gesture_transitions)
            - element_transitions: {element_id: target_page_id, ...}
            - gesture_transitions: [{"action": "swipe_right", "target": "AppList2"}, ...]
              用于没有具体 trigger 元素的转移（如滑动）
        """
        from database.models.knowledge import KnowledgeTransition
        result = await db.execute(
            select(KnowledgeTransition.trigger_element_id, KnowledgeTransition.target_page_id, KnowledgeTransition.action)
            .where(
                KnowledgeTransition.source_page_id == page_id,
                KnowledgeTransition.device_id == self.device_id,
            )
        )
        element_transitions = {}
        gesture_transitions = []
        for trigger_id, target_id, action in result.all():
            if trigger_id:
                element_transitions[trigger_id] = target_id
            else:
                gesture_transitions.append({"action": action, "target": target_id})
        return element_transitions, gesture_transitions

    # 底部 Dock 栏通用图标名称（几乎每个页面都有，去重处理）
    # 使用 startswith 匹配，避免误伤"关闭音乐""蓝牙音乐"等
    _DOCK_KEYWORDS = ("主页", "电话", "地图", "导航", "音乐", "应用抽屉")

    def _format_context(
        self,
        page: KnowledgePage,
        elements: list[KnowledgeElement],
        instruction: str,
        transitions: dict[str, str] = None,
        gesture_transitions: list[dict] = None,
    ) -> str:
        """把元素列表格式化为自然语言文本块

        过滤策略：
        1. 去掉纯 icon 类型（状态栏 WiFi/信号/电池等装饰性图标）
        2. 底部 Dock 栏通用按钮去重，列表末尾一句话概括
        3. 增加醒目的当前页面状态声明，防止 Worker 重复点击导航按钮
        """
        # 用于高亮指令中提到的元素
        keywords = [w for w in instruction.split() if len(w) >= 2] if instruction else []
        page_name = page.page_name or page.page_id

        core_elements = []
        dock_elements = []

        for elem in elements:
            elem_type = elem.type or "unknown"
            name = elem.display_text or ""
            zone = self._extract_zone(elem)

            # 过滤掉纯 icon（装饰性状态栏图标）
            if elem_type == "icon":
                continue

            # 底部区域通用导航按钮归入 Dock 栏（startswith 避免误匹配"关闭音乐"等）
            is_bottom = zone.startswith("bottom") if zone else False
            is_dock = is_bottom and any(name.startswith(kw) for kw in self._DOCK_KEYWORDS)

            if is_dock:
                dock_elements.append(name)
            else:
                core_elements.append(elem)

        lines = [
            "## 当前页面已知元素（参考提示，不保证精确）",
            "",
            f"【当前页面】{page_name}",
        ]

        # 页面状态提示：防止 Worker 在 AppList 仍点击"应用抽屉"
        if "应用" in page_name or "App" in page_name:
            lines.append("提示：你当前已在应用列表/应用抽屉页面，请直接在当前页面查找目标应用，无需再次点击底部的应用抽屉图标。")
        elif "设置" in page_name or "Setting" in page_name:
            lines.append("提示：你当前已在设置页面。")

        # 手势操作放在元素列表之前（更醒目）
        if gesture_transitions:
            lines.append("")
            lines.append("【手势操作】（没有具体按钮，直接在屏幕上滑动）：")
            for gt in gesture_transitions:
                action = gt.get("action", "滑动")
                target = gt.get("target", "未知")
                if action == "swipe_right":
                    lines.append(f"- 向右滑动屏幕（scroll 从屏幕中央到右侧）→ 可进入: {target}")
                elif action == "swipe_left":
                    lines.append(f"- 向左滑动屏幕（scroll 从屏幕中央到左侧）→ 可进入: {target}")
                elif action == "swipe_up":
                    lines.append(f"- 向上滑动屏幕（scroll 从屏幕下方到上方）→ 可进入: {target}")
                elif action == "swipe_down":
                    lines.append(f"- 向下滑动屏幕（scroll 从屏幕上方到下方）→ 可进入: {target}")
                else:
                    lines.append(f"- {action} → 可进入: {target}")

        lines.append("")
        lines.append("【可交互元素】：")

        for elem in core_elements:
            name = elem.display_text or elem.element_id
            elem_type = elem.type or "unknown"
            zone = self._extract_zone(elem)
            bbox_str = self._extract_bbox(elem)

            # 关键词命中标记
            highlight = ""
            if any(kw in name for kw in keywords):
                highlight = " ← 与目标可能相关"

            # 转移信息：点击该元素会跳转到哪个页面
            transition_info = ""
            if transitions and elem.element_id in transitions:
                target = transitions[elem.element_id]
                transition_info = f" → 跳转至: {target}"

            lines.append(f"- {name} ({elem_type}): 位于屏幕{zone}，坐标约{bbox_str}{transition_info}{highlight}")

        # Dock 栏一句话概括
        if dock_elements:
            dock_text = "、".join(sorted(set(dock_elements)))
            lines.append(f"- 底部 Dock 栏: {dock_text}（每个页面通用）")

        lines.append("")
        lines.append(
            "目标元素若不在以上列表，请直接根据当前截图判断。"
            "位置描述仅供参考（来自离线视觉模型识别，可能与当前实际位置有偏差）。"
        )
        return "\n".join(lines)

    # ===== 路径上下文辅助方法 =====

    async def _get_target_elements_hint(
        self,
        db: AsyncSession,
        target_page_id: str,
        instruction: str,
        limit: int = 10,
    ) -> list[str]:
        """到达目标页面时，加载该页面的元素列表帮助 Worker 定位目标"""
        elements = await self._get_elements(db, target_page_id)
        query_lower = instruction.lower()

        lines = []
        # 优先：名称与 query 双向包含匹配的元素（处理中文无空格）
        for elem in elements:
            if elem.type == "icon":
                continue
            name = elem.display_text or elem.element_id
            name_lower = name.lower()
            if query_lower in name_lower or name_lower in query_lower:
                bbox_str = self._extract_bbox(elem)
                lines.append(f"- {name}: 坐标约{bbox_str} ← 与目标高度相关")

        # 补充：其他非 icon 元素（限制数量）
        for elem in elements:
            if elem.type == "icon":
                continue
            name = elem.display_text or elem.element_id
            name_lower = name.lower()
            if query_lower in name_lower or name_lower in query_lower:
                continue
            bbox_str = self._extract_bbox(elem)
            lines.append(f"- {name}: 坐标约{bbox_str}")
            if len(lines) >= limit:
                break

        return lines

    async def _get_page_names(self, db: AsyncSession, page_ids: list[str]) -> dict[str, str]:
        """批量获取页面名称"""
        result = await db.execute(
            select(KnowledgePage.page_id, KnowledgePage.page_name)
            .where(
                KnowledgePage.page_id.in_(page_ids),
                KnowledgePage.device_id == self.device_id,
            )
        )
        return {pid: (pname or pid) for pid, pname in result.all()}

    def _action_desc(self, action: str) -> str:
        """动作类型转自然语言描述"""
        mapping = {
            "click": "点击",
            "swipe_right": "向右滑动屏幕",
            "scroll_right": "向右滑动屏幕",
            "swipe_left": "向左滑动屏幕",
            "scroll_left": "向左滑动屏幕",
            "swipe_up": "向上滑动屏幕",
            "scroll_up": "向上滑动屏幕",
            "swipe_down": "向下滑动屏幕",
            "scroll_down": "向下滑动屏幕",
        }
        return mapping.get(action, action)

    async def _get_related_elements(
        self,
        db: AsyncSession,
        current_page_id: str,
        next_page_id: str,
        target_page_id: str,
        limit: int = 5,
    ) -> list[str]:
        """获取与下一步相关的元素（触发转移的元素 + 目标相关元素）"""
        from database.models.knowledge import KnowledgeTransition

        # 1. 找到触发下一步转移的元素
        result = await db.execute(
            select(KnowledgeTransition.trigger_element_id)
            .where(
                KnowledgeTransition.device_id == self.device_id,
                KnowledgeTransition.source_page_id == current_page_id,
                KnowledgeTransition.target_page_id == next_page_id,
            )
        )
        trigger_ids = {row[0] for row in result.all() if row[0]}

        # 2. 找到所有目标相关元素（点击后跳转向目标的元素）
        result = await db.execute(
            select(KnowledgeTransition.trigger_element_id)
            .where(
                KnowledgeTransition.device_id == self.device_id,
                KnowledgeTransition.source_page_id == current_page_id,
                KnowledgeTransition.target_page_id == target_page_id,
            )
        )
        target_trigger_ids = {row[0] for row in result.all() if row[0]}

        # 3. 加载当前页面元素
        elements = await self._get_elements(db, current_page_id)

        # 4. 筛选相关元素（触发下一步的优先 + 目标相关的）
        related = []
        # 优先：触发下一步的元素
        for elem in elements:
            if elem.element_id in trigger_ids:
                name = elem.display_text or elem.element_id
                bbox_str = self._extract_bbox(elem)
                related.append(f"- {name}: 坐标约{bbox_str} → 跳转至: {next_page_id}")

        # 次优先：目标相关的
        for elem in elements:
            if elem.element_id in target_trigger_ids and elem.element_id not in trigger_ids:
                name = elem.display_text or elem.element_id
                bbox_str = self._extract_bbox(elem)
                related.append(f"- {name}: 坐标约{bbox_str} → 跳转至: {target_page_id}")

        # 兜底：如果太少，补充一些非 icon 元素
        if len(related) < 2:
            for elem in elements:
                if elem.type == "icon":
                    continue
                if elem.element_id in trigger_ids or elem.element_id in target_trigger_ids:
                    continue
                name = elem.display_text or elem.element_id
                bbox_str = self._extract_bbox(elem)
                related.append(f"- {name}: 坐标约{bbox_str}")
                if len(related) >= limit:
                    break

        return related[:limit]

    def _extract_bbox(self, elem: KnowledgeElement) -> str:
        """从 position JSON 中提取 bbox 字段，返回归一化坐标字符串"""
        if elem.position:
            try:
                pos_data = json.loads(elem.position)
                if isinstance(pos_data, dict):
                    bbox = pos_data.get("bbox")
                    if bbox and len(bbox) == 4:
                        return f"[{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}]"
            except (json.JSONDecodeError, TypeError):
                pass
        return "[未知]"

    def _extract_zone(self, elem: KnowledgeElement) -> str:
        """从 position JSON 中提取 zone 字段（9 宫格区域文字）"""
        # 优先从 function 字段读取（populate_knowledge.py 写入了"位于屏幕{zone}"）
        if elem.function:
            # 形如 "位于屏幕中下" → 提取 "中下"
            if "位于屏幕" in elem.function:
                return elem.function.replace("位于屏幕", "").strip()
            return elem.function.strip()

        # 兜底：从 position JSON 中读 zone 字段
        if elem.position:
            try:
                pos_data = json.loads(elem.position)
                if isinstance(pos_data, dict):
                    zone = pos_data.get("zone")
                    if zone:
                        return zone
            except (json.JSONDecodeError, TypeError):
                pass

        return "未知位置"
