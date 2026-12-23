"""UOG 局部上下文注入器

只向 UI-TARS 注入当前页面 + 一跳邻居的局部上下文，替代完整的 context.md。
目标长度 < 1500 字符，减少 prompt 截断和模型幻觉。
"""
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.knowledge import KnowledgeElement, KnowledgePage, KnowledgeTransition
from agents.uog_context_models import (
    UOGLocalContext,
    classify_fixed_bar_region as _classify_fixed_bar_region_fn,
    extract_bbox_normalized as _extract_bbox_normalized_fn,
    get_dock_icons_template,
    is_fixed_bar_element as _is_fixed_bar_fn,
)

logger = logging.getLogger(__name__)

# 重新导出，保持向后兼容
__all__ = ["UOGContextInjector", "UOGLocalContext"]


class UOGContextInjector:
    """UOG 局部上下文注入器

    从数据库查询当前页面及其一跳邻居，构建精简的局部上下文。
    """

    def __init__(self, db_session_factory):
        self.db_session_factory = db_session_factory

    async def build(
        self,
        page_id: Optional[str],
        device_id: str = "default",
        depth: int = 1,
        instruction: str = "",
        max_context_length: int = 1500,
        min_confidence: str = "low",
        exclude_icon_only: bool = False,
        dedupe_elements: bool = True,
        max_elements: int = 8,
        max_neighbors: int = 4,
        target_page_id: Optional[str] = None,
        planned_path: Optional[dict] = None,
    ) -> Optional[str]:
        """构建局部 UOG 上下文

        Args:
            page_id: 当前页面 ID。None 或不存在时返回 None。
            device_id: 设备 ID
            depth: 上下文深度（1 = 当前页面 + 一跳邻居）
            instruction: 当前任务指令，用于高亮相关元素
            max_context_length: 最大上下文字符数
            min_confidence: 最低置信度过滤 (high/medium/low)
            exclude_icon_only: 是否排除纯 icon（无转移关系）。默认 False，
                因为无文字图标更需要坐标辅助。
            dedupe_elements: 是否按名称+坐标去重
            max_elements: 最多展示元素数
            max_neighbors: 最多展示邻居页面数
            target_page_id: 任务目标页面 ID（可选），用于生成路径指引
            planned_path: 预计算的 BFS 路径（可选），结构同 Navigator.find_paths 返回值

        Returns:
            自然语言局部上下文文本，或 None（page_id 无效时）
        """
        if not page_id or page_id == "UNKNOWN":
            return None

        try:
            # 把 instruction 注入 planned_path，方便路径指引渲染目标描述
            enriched_path = planned_path
            if enriched_path is not None and instruction:
                enriched_path = dict(enriched_path)
                enriched_path["instruction"] = instruction

            local_context = await self._retrieve_local_context(
                page_id, device_id, depth, planned_path=enriched_path
            )
            if local_context is None:
                return None
            # 应用 token 压缩过滤
            local_context.elements = self._filter_elements(
                local_context.elements,
                instruction=instruction,
                min_confidence=min_confidence,
                exclude_icon_only=exclude_icon_only,
                dedupe_elements=dedupe_elements,
            )
            return local_context.to_prompt_text(
                instruction=instruction,
                max_length=max_context_length,
                max_elements=max_elements,
                max_neighbors=max_neighbors,
            )
        except Exception as e:
            logger.error(f"[UOGContextInjector] 构建上下文失败: {e}", exc_info=True)
            return None

    async def _retrieve_local_context(
        self,
        page_id: str,
        device_id: str,
        depth: int,
        planned_path: Optional[dict] = None,
    ) -> Optional[UOGLocalContext]:
        """从数据库检索局部 UOG 上下文"""
        async with self.db_session_factory() as db:
            # 1. 当前页面
            page = await self._get_page(db, page_id, device_id)
            if page is None:
                logger.info(f"[UOGContextInjector] page_id={page_id} 不在知识库中")
                return None

            # 2. 当前页面元素
            elements = await self._get_elements(db, page_id, device_id)

            # 3. 出边转移（当前页面 -> 其他页面）
            outgoing = await self._get_outgoing_transitions(db, page_id, device_id)

            # 4. 入边转移（其他页面 -> 当前页面）
            incoming = await self._get_incoming_transitions(db, page_id, device_id)

            # 5. 构建邻居页面列表
            neighbor_ids = set()
            for t in outgoing:
                neighbor_ids.add(t["target_page_id"])
            for t in incoming:
                neighbor_ids.add(t["source_page_id"])

            neighbor_pages = []
            if neighbor_ids:
                neighbor_pages = await self._get_neighbor_pages(db, list(neighbor_ids), device_id)

            # 6. 为元素附加转移信息并分离固定栏元素
            element_transitions = {}
            for t in outgoing:
                if t.get("trigger_element_id"):
                    element_transitions[t["trigger_element_id"]] = {
                        "target_page_id": t["target_page_id"],
                        "target_page_name": t.get("target_page_name"),
                    }

            enriched_elements = []
            top_status_names = []
            bottom_dock_names = []
            fixed_bar_names = []
            for elem in elements:
                elem_dict = {
                    "element_id": elem.element_id,
                    "display_text": elem.display_text or "",
                    "type": elem.type or "unknown",
                    "zone": self._extract_zone(elem),
                    "bbox": self._extract_bbox(elem),
                }
                vertical_zone = self._classify_vertical_zone(elem_dict)
                if vertical_zone == "top":
                    name = elem_dict["display_text"] or elem_dict["element_id"]
                    if name:
                        top_status_names.append(name)
                        fixed_bar_names.append(name)
                    continue
                if vertical_zone == "bottom":
                    name = elem_dict["display_text"] or elem_dict["element_id"]
                    if name:
                        bottom_dock_names.append(name)
                        fixed_bar_names.append(name)
                    continue
                if elem.element_id in element_transitions:
                    elem_dict.update(element_transitions[elem.element_id])
                enriched_elements.append(elem_dict)

            # 7. 加载通用 Dock 模板（替换 per-page 底部 Dock 元素）
            dock_icons = get_dock_icons_template()

            return UOGLocalContext(
                current_page_id=page_id,
                current_page_name=page.page_name or page_id,
                current_page_description=page.description,
                elements=enriched_elements,
                outgoing_transitions=outgoing,
                incoming_transitions=incoming,
                neighbor_pages=neighbor_pages,
                fixed_bar_elements=sorted(set(fixed_bar_names)) if fixed_bar_names else [],
                top_status_elements=sorted(set(top_status_names)) if top_status_names else [],
                dock_icons=dock_icons,
                planned_path=planned_path,
            )

    @staticmethod
    def _classify_vertical_zone(elem_dict: dict) -> Optional[str]:
        """判断元素属于顶部状态栏、底部 Dock 栏，还是普通区域。"""
        return _classify_fixed_bar_region_fn(elem_dict)

    # ===== Token 压缩过滤 =====

    @staticmethod
    def _confidence_rank(confidence: str) -> int:
        return {"high": 3, "medium": 2, "low": 1}.get(confidence.lower() if confidence else "low", 1)

    @staticmethod
    def _normalize_bbox_key(bbox_str: str) -> tuple:
        """把 bbox 字符串统一归一化为 0-1 后按 0.05 网格量化，用于去重"""
        try:
            vals = [float(v) for v in bbox_str.strip("[]").split(",")]
        except (TypeError, ValueError):
            return tuple()
        if len(vals) != 4:
            return tuple()
        # 先归一化到 0-1
        scale = 1000.0 if max(vals) > 1.0 else 1.0
        norm = [v / scale for v in vals]
        # 量化到 0.05 网格
        return tuple(round(v / 0.05) * 0.05 for v in norm)

    @staticmethod
    def _filter_elements(
        elements: list[dict],
        instruction: str = "",
        min_confidence: str = "low",
        exclude_icon_only: bool = True,
        dedupe_elements: bool = True,
    ) -> list[dict]:
        """对元素列表应用 token 压缩过滤：置信度 → 图标排除 → 去重 → 排序

        Returns:
            过滤并排序后的元素列表
        """
        if not elements:
            return []

        min_rank = UOGContextInjector._confidence_rank(min_confidence)
        keywords = [w for w in (instruction or "").split() if len(w) >= 2]

        # 1. 过滤：置信度 + 图标排除
        kept = []
        for e in elements:
            # 置信度过滤
            conf = e.get("confidence", "low")
            if UOGContextInjector._confidence_rank(conf) < min_rank:
                continue
            # 纯图标且无转移关系的排除
            if exclude_icon_only and e.get("type") == "icon" and not e.get("target_page_id"):
                # 除非命中指令关键词
                name = e.get("display_text") or ""
                if not any(kw in name for kw in keywords):
                    continue
            kept.append(e)

        # 2. 去重：按 (display_text, bbox 量化网格) 保留置信度高者
        if dedupe_elements:
            seen = {}
            for e in kept:
                name = (e.get("display_text") or "").lower()
                bbox_key = UOGContextInjector._normalize_bbox_key(e.get("bbox", ""))
                key = (name, bbox_key)
                if key in seen:
                    if UOGContextInjector._confidence_rank(e.get("confidence", "low")) > \
                       UOGContextInjector._confidence_rank(seen[key].get("confidence", "low")):
                        seen[key] = e
                else:
                    seen[key] = e
            kept = list(seen.values())

        # 3. 排序：指令关键词命中 → 无文字元素优先 → 有转移关系 → 高置信度 → 短名称
        def _sort_key(e):
            name = e.get("display_text") or ""
            has_text = bool(name.strip())
            hit_kw = any(kw in name for kw in keywords) if keywords else False
            has_transition = bool(e.get("target_page_id"))
            rank = UOGContextInjector._confidence_rank(e.get("confidence", "low"))
            return (not hit_kw, has_text, not has_transition, -rank, len(name))

        kept.sort(key=_sort_key)
        return kept

    async def _get_page(self, db: AsyncSession, page_id: str, device_id: str) -> Optional[KnowledgePage]:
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

    async def _get_outgoing_transitions(
        self, db: AsyncSession, page_id: str, device_id: str
    ) -> list[dict]:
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

    @staticmethod
    def _extract_bbox(elem: KnowledgeElement) -> str:
        """从 position JSON 中提取 bbox 字段"""
        if elem.position:
            try:
                import json
                pos_data = json.loads(elem.position)
                if isinstance(pos_data, dict):
                    bbox = pos_data.get("bbox")
                    if bbox and len(bbox) == 4:
                        return f"[{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}]"
            except (json.JSONDecodeError, TypeError):
                pass
        return "[未知]"

    # 向后兼容的静态方法（委托给共享模块）
    @staticmethod
    def _extract_bbox_normalized(bbox: list) -> list[float]:
        return _extract_bbox_normalized_fn(bbox)

    @staticmethod
    def _is_fixed_bar_element(elem_dict: dict) -> bool:
        return _is_fixed_bar_fn(elem_dict)
