"""UOG 局部上下文共享数据模型与辅助函数。

uog_context_injector.py 和 knowledge_retriever.py 共享同一份 UOGLocalContext 定义，
避免字段不同步。
"""
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from config.settings import (
    UOG_DOCK_ICONS_PATH,
    UOG_FIXED_BAR_BOTTOM_THRESHOLD,
    UOG_FIXED_BAR_TOP_THRESHOLD,
)

logger = logging.getLogger(__name__)


# ===== 通用底部 Dock 栏模板 =====
# dock_icons.json 中的坐标位于 0-1000 画布，需除以 1000 归一化。
# 名称到目标页面的映射是静态近似（最可能入口），不保证与实际车机状态完全一致。
_DOCK_TARGET_MAP: dict[str, Optional[str]] = {
    "主页": "uog_home_day",
    "泊车辅助": "uog_apa",
    "车辆设置": "uog_setting_vehicle",
    "地图": "uog_map",
    "全景影像": "uog_avm",
    "应用列表": "uog_app_list1",
}


def _load_dock_icons_template(path) -> list[dict]:
    """加载并归一化通用 Dock 栏模板。"""
    if isinstance(path, str):
        path = Path(path)
    try:
        if not path.exists():
            logger.warning(f"[DockTemplate] 文件不存在: {path}")
            return []
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        logger.warning(f"[DockTemplate] 加载失败: {e}")
        return []

    icons = []
    for raw in data.get("dock_icons", []):
        bbox = raw.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        try:
            vals = [float(v) for v in bbox]
        except (TypeError, ValueError):
            continue
        norm = [v / 1000.0 for v in vals]
        cx, cy = round((norm[0] + norm[2]) / 2, 3), round((norm[1] + norm[3]) / 2, 3)
        name = raw.get("name") or "未知图标"
        icons.append({
            "name": name,
            "type": raw.get("type", "icon"),
            "zone": raw.get("zone", "底部"),
            "bbox": norm,
            "center": (cx, cy),
            # 静态近似：仅当能明确映射到 UOG 页面时才附加目标页
            "target_page_id": _DOCK_TARGET_MAP.get(name),
        })
    return icons


# 模块导入时一次性加载，后续只读
_DOCK_ICONS_TEMPLATE: list[dict] = _load_dock_icons_template(UOG_DOCK_ICONS_PATH)


def get_dock_icons_template() -> list[dict]:
    """返回通用底部 Dock 栏模板（深拷贝，防止调用方修改）"""
    return [dict(icon) for icon in _DOCK_ICONS_TEMPLATE]


@dataclass
class UOGLocalContext:
    """局部 UOG 上下文数据结构

    包含当前页面信息、一跳邻居页面、可交互元素和转移关系。
    """

    current_page_id: str
    current_page_name: str
    current_page_description: Optional[str]
    elements: list[dict] = field(default_factory=list)
    outgoing_transitions: list[dict] = field(default_factory=list)
    incoming_transitions: list[dict] = field(default_factory=list)
    neighbor_pages: list[dict] = field(default_factory=list)
    # 兼容旧字段：仍保留，但新 prompt 优先使用 top_status_elements + dock_icons
    fixed_bar_elements: list[str] = field(default_factory=list)
    top_status_elements: list[str] = field(default_factory=list)
    dock_icons: list[dict] = field(default_factory=list)
    planned_path: Optional[dict] = None

    def to_prompt_text(
        self,
        instruction: str = "",
        max_length: int = 1500,
        max_elements: int = 8,
        max_neighbors: int = 4,
        max_dock_icons: int = 10,
        max_top_status: int = 5,
    ) -> str:
        """将局部上下文格式化为自然语言 prompt 文本"""
        lines = [
            "## 当前页面上下文",
            "",
            f"【当前页面】{self.current_page_name} ({self.current_page_id})",
        ]

        # 1. 页面布局单句提示
        layout_hint = _page_layout_hint(self.current_page_description, self.current_page_name)
        if layout_hint:
            lines.append(layout_hint)

        # 2. 使用规则（与 quantized_minimal prompt 配置对齐：上下文自带规则）
        lines.append("")
        lines.append(
            "【使用规则】本段为离线页面地图，仅作参考。"
            "元素坐标可能因分辨率或主题变化，请优先根据当前截图确认实际位置；"
            "若截图与地图明显不符，以截图为准。"
        )

        # 3. 任务路径指引
        if self.planned_path:
            path_section = self._render_path_guidance()
            if path_section:
                lines.append("")
                lines.append("【任务路径指引】")
                lines.extend(path_section)

        # 4. 顶部状态栏一句话摘要
        if self.top_status_elements:
            shown = self.top_status_elements[:max_top_status]
            tail = " 等" if len(self.top_status_elements) > max_top_status else ""
            lines.append("")
            lines.append(
                f"【顶部状态栏】{', '.join(shown)}{tail}系统图标（通常无需点击，以当前截图为准）"
            )

        # 5. 底部 Dock 栏精确注入
        if self.dock_icons:
            lines.append("")
            lines.append("【底部 Dock 栏 — 通用导航】")
            for icon in self.dock_icons[:max_dock_icons]:
                name = icon.get("name", "未知图标")
                elem_type = icon.get("type", "icon")
                zone = icon.get("zone", "底部")
                cx, cy = icon.get("center", (None, None))
                target = icon.get("target_page_id")
                target_hint = f" → 跳转至: {target}" if target else ""
                if cx is not None and cy is not None:
                    lines.append(
                        f"- {name} ({elem_type}): 位于{zone}, 中心坐标≈({cx:.3f},{cy:.3f}, 仅供参考){target_hint}"
                    )
                else:
                    lines.append(f"- {name} ({elem_type}): 位于{zone}{target_hint}")

        # 6. 可交互元素
        if self.elements:
            lines.append("")
            lines.append("【可交互元素】")
            keywords = [w for w in (instruction or "").split() if len(w) >= 2]
            shown = 0
            for elem in self.elements:
                if shown >= max_elements:
                    break
                name = elem.get("display_text") or elem.get("element_id", "未命名图标")
                if not elem.get("display_text"):
                    name = f"{name} [图标]"
                if len(name) > 40:
                    name = name[:38] + "…"
                elem_type = elem.get("type", "unknown")
                zone = elem.get("zone", "未知")
                center = _extract_center_normalized(elem.get("bbox", ""))
                coord_str = ""
                if center:
                    cx, cy = center
                    coord_str = f", 中心坐标≈({cx:.3f},{cy:.3f}, 仅供参考)"
                highlight = ""
                if keywords and any(kw in name for kw in keywords):
                    highlight = " ← 与目标相关"
                transition_hint = ""
                if elem.get("target_page_id"):
                    target_name = elem.get("target_page_name") or elem["target_page_id"]
                    transition_hint = f" → 跳转至: {target_name}"
                lines.append(
                    f"- {name} ({elem_type}): 位于{zone}{coord_str}{transition_hint}{highlight}"
                )
                shown += 1
            if len(self.elements) > max_elements:
                lines.append(f"- ... 还有 {len(self.elements) - max_elements} 个元素")

        # 7. 相邻页面
        if self.neighbor_pages:
            lines.append("")
            lines.append("【相邻页面】")
            for neighbor in self.neighbor_pages[:max_neighbors]:
                name = neighbor.get("page_name") or neighbor["page_id"]
                relation = neighbor.get("relation", "可达")
                lines.append(f"- {name} ({relation})")
            if len(self.neighbor_pages) > max_neighbors:
                lines.append(
                    f"- ... 还有 {len(self.neighbor_pages) - max_neighbors} 个相邻页面"
                )

        # 8. 手势操作
        gesture_transitions = [
            t for t in self.outgoing_transitions if not t.get("trigger_element")
        ]
        if gesture_transitions:
            lines.append("")
            lines.append("【手势操作】")
            for gt in gesture_transitions[:3]:
                action = gt.get("action", "滑动")
                target = gt.get("target_page_name") or gt.get("target_page_id", "未知")
                if action == "swipe_right":
                    lines.append(f"- 向右滑动 → 可进入: {target}")
                elif action == "swipe_left":
                    lines.append(f"- 向左滑动 → 可进入: {target}")
                elif action == "swipe_up":
                    lines.append(f"- 向上滑动 → 可进入: {target}")
                elif action == "swipe_down":
                    lines.append(f"- 向下滑动 → 可进入: {target}")
                else:
                    lines.append(f"- {action} → 可进入: {target}")

        lines.append("")
        lines.append(
            "提示：以上信息仅供参考，元素位置可能因分辨率或主题变化。请优先根据当前截图判断元素位置。"
        )

        text = "\n".join(lines)
        if len(text) > max_length:
            cutoff = text.rfind("\n-", 0, max_length - 50)
            if cutoff > 0:
                text = text[:cutoff] + "\n...（上下文已截断）"
            else:
                text = text[:max_length - 50] + "\n...（上下文已截断）"
        return text

    def _render_path_guidance(self) -> list[str]:
        """渲染任务路径指引段落，返回多行文本或空列表。"""
        if not self.planned_path:
            return []
        path = self.planned_path.get("path", [])
        if len(path) < 2:
            return []
        actions = self.planned_path.get("actions", [])
        target_name = self.planned_path.get("target_page_name") or self.planned_path.get(
            "target_page_id", "目标页面"
        )
        instruction = self.planned_path.get("instruction", "到达目标页面")

        try:
            current_idx = path.index(self.current_page_id)
        except ValueError:
            current_idx = 0

        total_steps = len(path) - 1
        lines = [
            f"目标：{instruction}（{target_name}）",
            f"计划路径：{' → '.join(path)}",
        ]
        lines.append(f"当前进度：第 {min(current_idx + 1, total_steps)}/{total_steps} 步")

        if current_idx < total_steps:
            next_page = path[current_idx + 1]
            next_action = actions[current_idx] if current_idx < len(actions) else {}
            action_desc = _path_action_desc(next_action)
            lines.append(f"下一步：{action_desc}进入\"{next_page}\"")
        else:
            lines.append("已到达目标页面，请在当前页面查找并操作目标元素。")
        return lines


def extract_bbox_normalized(bbox: list) -> list[float]:
    """把 0-1000 或 0-1 的 bbox 统一归一化为 0-1 浮点列表。空/非法输入返回空列表。"""
    if not bbox or len(bbox) != 4:
        return []
    try:
        vals = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return []
    scale = 1000.0 if max(vals) > 1.0 else 1.0
    return [round(v / scale, 6) for v in vals]


def _extract_center_normalized(bbox_str) -> Optional[tuple[float, float]]:
    """从 bbox 字符串或列表中提取归一化中心点 (cx, cy)。"""
    if not bbox_str:
        return None
    if isinstance(bbox_str, str):
        try:
            bbox = [float(v) for v in bbox_str.strip("[]").split(",")]
        except (TypeError, ValueError):
            return None
    else:
        bbox = list(bbox_str)
    bbox = extract_bbox_normalized(bbox)
    if len(bbox) != 4:
        return None
    cx = round((bbox[0] + bbox[2]) / 2, 3)
    cy = round((bbox[1] + bbox[3]) / 2, 3)
    return cx, cy


def _page_layout_hint(description: Optional[str], page_name: str) -> str:
    """生成极简页面布局单句提示。"""
    if description:
        desc = description.strip()
        if desc:
            return f"【页面布局】{desc}"

    name_lower = (page_name or "").lower()
    if "setting" in name_lower or "设置" in page_name:
        return "【页面布局】当前为设置类页面，常见左侧/顶部为菜单列表，右侧/下方为内容区。"
    if "applist" in name_lower or "app" in name_lower or "应用" in page_name:
        return "【页面布局】当前为应用列表/网格页面，图标以网格形式排列，可滑动翻页。"
    if "map" in name_lower or "地图" in page_name:
        return "【页面布局】当前为地图导航页面，中央为动态地图，顶部/侧边有搜索与控制按钮。"
    if "avm" in name_lower or "全景" in page_name or "apa" in name_lower:
        return "【页面布局】当前为影像/泊车辅助页面，主要区域为实时视频画面，控制按钮多在边缘。"
    if "music" in name_lower or "音乐" in page_name:
        return "【页面布局】当前为音乐/媒体页面，常见顶部 Tab 与内容卡片，底部有播放控制。"
    if "home" in name_lower or "主页" in page_name:
        return "【页面布局】当前为车机主页，中间为卡片/Widget 区，底部有 Dock 栏。"
    return "【页面布局】当前页面为普通交互页面，可从下方元素列表与相邻页面关系中找到目标入口。"


def _path_action_desc(action: dict) -> str:
    """把路径动作转成自然语言描述。"""
    action_type = (action.get("action") or "click").lower()
    if action_type in ("click",):
        return "点击对应元素"
    if action_type in ("swipe_right", "scroll_right"):
        return "向右滑动屏幕"
    if action_type in ("swipe_left", "scroll_left"):
        return "向左滑动屏幕"
    if action_type in ("swipe_up", "scroll_up"):
        return "向上滑动屏幕"
    if action_type in ("swipe_down", "scroll_down"):
        return "向下滑动屏幕"
    return action_type


def classify_fixed_bar_region(element_or_bbox) -> Optional[str]:
    """按 bbox 判断元素位于顶部固定栏、底部 Dock 栏或正文区域。

    支持元素字典、0-1/0-1000 bbox 列表以及 ``"[x1,y1,x2,y2]"` 字符串。
    正文或非法输入返回 ``None``。
    """
    bbox_value = (
        element_or_bbox.get("bbox")
        if isinstance(element_or_bbox, dict)
        else element_or_bbox
    )
    if not bbox_value or bbox_value == "[未知]":
        return None
    if isinstance(bbox_value, str):
        try:
            bbox = [
                float(value)
                for value in bbox_value.strip("[]").split(",")
            ]
        except (TypeError, ValueError):
            return None
    elif isinstance(bbox_value, (list, tuple)):
        bbox = list(bbox_value)
    else:
        return None

    bbox = extract_bbox_normalized(bbox)
    if len(bbox) != 4:
        return None

    cy = (bbox[1] + bbox[3]) / 2
    top = bbox[3] <= UOG_FIXED_BAR_TOP_THRESHOLD or cy <= UOG_FIXED_BAR_TOP_THRESHOLD
    bottom = bbox[1] >= UOG_FIXED_BAR_BOTTOM_THRESHOLD or cy >= UOG_FIXED_BAR_BOTTOM_THRESHOLD
    if top:
        return "top"
    if bottom:
        return "bottom"
    return None


def is_fixed_bar_element(elem_dict: dict) -> bool:
    """判断元素是否属于顶部状态栏或底部 Dock 栏。"""
    return classify_fixed_bar_region(elem_dict) is not None
