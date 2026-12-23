"""拓扑导向 Prompt 构建器

为 CVExplorer 构建拓扑感知的探索 prompt，引导 UI-TARS 优先点击未探索元素。
"""
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.knowledge import KnowledgeElement, KnowledgePage, KnowledgeTransition

logger = logging.getLogger(__name__)


class TopologyPromptBuilder:
    """拓扑导向 Prompt 构建器

    根据当前页面和未探索元素，构建引导 UI-TARS 探索新页面的 prompt。
    """

    def __init__(self, db_session_factory):
        self.db_session_factory = db_session_factory

    async def build(
        self,
        current_page_id: str,
        device_id: str = "default",
        unexplored_elements: Optional[list[dict]] = None,
    ) -> str:
        """构建拓扑导向的探索 prompt

        Args:
            current_page_id: 当前页面 ID
            device_id: 设备 ID
            unexplored_elements: 可选的未探索元素列表（由外部传入，优先使用）

        Returns:
            自然语言探索 prompt
        """
        if not current_page_id or current_page_id == "UNKNOWN":
            return self._build_generic_explore_prompt()

        try:
            async with self.db_session_factory() as db:
                # 1. 当前页面信息
                page = await self._get_page(db, current_page_id, device_id)
                page_name = page.page_name if page else current_page_id

                # 2. 已探索转移（从当前页面出发）
                explored_transitions = await self._get_explored_transitions(db, current_page_id, device_id)
                explored_targets = {t["target_page_id"] for t in explored_transitions}

                # 3. 所有元素
                elements = await self._get_elements(db, current_page_id, device_id)

                # 4. 未探索元素（优先传入的列表，否则从数据库推断）
                if unexplored_elements is not None:
                    unex_elems = unexplored_elements
                else:
                    unex_elems = self._infer_unexplored_elements(elements, explored_transitions, current_page_id)

                return self._format_prompt(
                    page_name=page_name,
                    page_id=current_page_id,
                    elements=elements,
                    unexplored_elements=unex_elems,
                    explored_targets=explored_targets,
                )
        except Exception as e:
            logger.error(f"[TopologyPromptBuilder] 构建失败: {e}", exc_info=True)
            return self._build_generic_explore_prompt()

    async def _get_page(self, db: AsyncSession, page_id: str, device_id: str):
        result = await db.execute(
            select(KnowledgePage).where(
                KnowledgePage.page_id == page_id,
                KnowledgePage.device_id == device_id,
            )
        )
        return result.scalar_one_or_none()

    async def _get_elements(self, db: AsyncSession, page_id: str, device_id: str) -> list[KnowledgeElement]:
        result = await db.execute(
            select(KnowledgeElement)
            .where(
                KnowledgeElement.page_id == page_id,
                KnowledgeElement.device_id == device_id,
            )
            .order_by(KnowledgeElement.id)
        )
        return list(result.scalars().all())

    async def _get_explored_transitions(self, db: AsyncSession, page_id: str, device_id: str) -> list[dict]:
        result = await db.execute(
            select(
                KnowledgeTransition.target_page_id,
                KnowledgeTransition.trigger_element_id,
                KnowledgeTransition.action,
            )
            .where(
                KnowledgeTransition.source_page_id == page_id,
                KnowledgeTransition.device_id == device_id,
            )
        )
        transitions = []
        for target_id, trigger_id, action in result.all():
            transitions.append({
                "target_page_id": target_id,
                "trigger_element_id": trigger_id,
                "action": action,
            })
        return transitions

    def _infer_unexplored_elements(
        self, elements: list[KnowledgeElement], explored_transitions: list[dict], page_id: str
    ) -> list[dict]:
        """从元素和已探索转移推断未探索元素"""
        explored_trigger_ids = {
            t["trigger_element_id"] for t in explored_transitions if t["trigger_element_id"]
        }

        unexplored = []
        for elem in elements:
            if elem.type == "icon":
                continue
            if elem.element_id in explored_trigger_ids:
                continue
            unexplored.append({
                "element_id": elem.element_id,
                "display_text": elem.display_text or elem.element_id,
                "type": elem.type or "unknown",
                "zone": self._extract_zone(elem),
            })
        return unexplored

    def _format_prompt(
        self,
        page_name: str,
        page_id: str,
        elements: list[KnowledgeElement],
        unexplored_elements: list[dict],
        explored_targets: set[str],
    ) -> str:
        """格式化拓扑导向探索 prompt"""
        lines = [
            "## 探索任务",
            "",
            f"当前页面：{page_name} ({page_id})",
            "",
            "探索策略（必须遵守）：",
            "1. **优先点击未探索元素**：如果当前页面有可交互元素尚未被点击过，优先点击它。",
            "2. **避免重复**：不要重复点击已探索过的元素。",
            "3. **全局导航**：底部 Dock 栏最左侧'主页图标'（小房子）可返回主页面；最右侧'应用列表图标'（四个小方格）可打开应用列表。",
            "4. **新页面报告**：每次进入从未见过的页面时，在 Thought 中报告 '发现新页面：XXX'。",
            "5. **终止条件**：连续 10 步没有发现新页面或新导航关系时，调用 agent.done() 标记探索完成。",
            "",
        ]

        if unexplored_elements:
            lines.append("【未探索元素】（优先点击这些）：")
            for elem in unexplored_elements[:8]:
                name = elem.get("display_text") or elem.get("element_id", "未知")
                elem_type = elem.get("type", "unknown")
                zone = elem.get("zone", "未知")
                lines.append(f"- {name} ({elem_type}): 位于{zone}")
            if len(unexplored_elements) > 8:
                lines.append(f"- ... 还有 {len(unexplored_elements) - 8} 个未探索元素")
            lines.append("")
        else:
            lines.append("【状态】当前页面所有主要元素已探索。")
            lines.append("建议：返回主页或应用列表，探索其他分支。")
            lines.append("")

        if explored_targets:
            lines.append(f"【已探索跳转】从当前页面已发现 {len(explored_targets)} 个目标页面：")
            for target in sorted(explored_targets)[:6]:
                lines.append(f"- {target}")
            if len(explored_targets) > 6:
                lines.append(f"- ... 还有 {len(explored_targets) - 6} 个")
            lines.append("")

        # 手势操作提示
        lines.append("【手势操作】如果页面内容超出屏幕，可使用滑动查看更多内容。")
        lines.append("")

        lines.append(
            "提示：以上信息来自历史探索记录，仅供参考。"
            "请优先根据当前截图判断元素位置，不要编造不存在的元素。"
        )

        return "\n".join(lines)

    def _build_generic_explore_prompt(self) -> str:
        """通用探索 prompt（无页面信息时回退）"""
        return """## 探索任务

当前页面未知。请根据截图分析当前页面内容，执行以下探索策略：

1. **优先系统功能**：先探索设置、导航、车辆控制、能源管理、全景影像、泊车辅助、蓝牙电话、系统升级、应用管理等系统级功能入口。
2. **后探索娱乐**：系统功能充分探索后，再探索音乐、视频、唱吧、哔哩哔哩等娱乐应用。
3. **新页面报告**：每次进入从未见过的页面时，在 Thought 中报告 "发现新页面：XXX"。
4. **充分探索后返回**：当前页面的主要功能按钮都已尝试后，返回主页继续探索其他分支。
5. **全局导航**：底部 Dock 栏最左侧"主页图标"（小房子）可返回主页面；最右侧"应用列表图标"（四个小方格）可打开应用列表。
6. **避免重复**：不要重复点击已探索过的元素，不要陷入 A->B->A->B 的循环。
7. **终止条件**：连续 10 步没有发现新页面或新导航关系时，调用 agent.done() 标记探索完成。
"""

    @staticmethod
    def _extract_zone(elem: KnowledgeElement) -> str:
        """从 position JSON 中提取 zone 字段"""
        if elem.function and "位于屏幕" in elem.function:
            return elem.function.replace("位于屏幕", "").strip()
        if elem.position:
            try:
                import json
                pos_data = json.loads(elem.position)
                if isinstance(pos_data, dict):
                    zone = pos_data.get("zone")
                    if zone:
                        return zone
            except (json.JSONDecodeError, TypeError):
                pass
        return "未知"
