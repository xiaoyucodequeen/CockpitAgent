"""动作可视化：在 ROI 图像上绘制动作（支持中文渲染、扩展画布防遮挡）"""
import logging
import os
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class ActionVisualizer:
    """将 Worker 输出的动作可视化绘制在 ROI 图像上

    坐标系统：
    - Worker 输出：0-1000 归一化坐标（基于 ROI 图像尺寸）
    - 绘制：归一化 → ROI 像素坐标
        x_px = coord[0] / 1000 * roi_width
        y_px = coord[1] / 1000 * roi_height

    画布布局（扩展画布，不遮挡原图）：
    - 顶部 36px：动作类型 + action_desc
    - 中间：原始 ROI 图像
    - 底部 80px：thought + 补充信息
    """

    COLORS = {
        "click": (0, 0, 255),          # 红色 (BGR)
        "swipe": (255, 128, 0),        # 橙色
        "wait": (0, 255, 0),           # 绿色
        "check": (0, 255, 255),        # 黄色
        "replan": (255, 0, 255),       # 紫色
        "terminate": (128, 128, 128),  # 灰色
        "type": (255, 0, 0),           # 蓝色
    }

    TOP_BAR_H = 36
    BOTTOM_PANEL_H = 80

    # 常见中文字体路径（Windows / Linux / macOS）
    _FONT_PATHS = [
        # Windows
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simkai.ttf",
        "C:/Windows/Fonts/simsunb.ttf",
        # Linux
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ]

    def __init__(self):
        self._font_cache: dict[int, Optional["ImageFont.FreeTypeFont"]] = {}
        self._font_path: Optional[str] = None
        self._default_font_warning_shown = False

    def _get_font(self, size: int = 16) -> Optional["ImageFont.FreeTypeFont"]:
        """懒加载中文字体，带 fallback。"""
        if size in self._font_cache:
            return self._font_cache[size]

        try:
            from PIL import ImageFont

            # 按顺序尝试已知字体路径
            for path in self._FONT_PATHS:
                if os.path.exists(path):
                    try:
                        font = ImageFont.truetype(path, size)
                        self._font_path = path
                        logger.debug(f"[ActionVisualizer] 加载字体: {path}")
                        self._font_cache[size] = font
                        return font
                    except Exception as e:
                        logger.debug(f"加载字体失败 {path}: {e}")
                        continue

            # Fallback: PIL 默认字体（可能不支持中文）
            font = ImageFont.load_default()
            if not self._default_font_warning_shown:
                logger.warning(
                    "[ActionVisualizer] 未找到中文字体，中文可能显示为方块或 '?'. "
                    f"尝试路径: {self._FONT_PATHS}"
                )
                self._default_font_warning_shown = True
            self._font_cache[size] = font
            return font

        except ImportError:
            logger.error("[ActionVisualizer] 缺少 PIL/Pillow，无法渲染中文文本")
            self._font_cache[size] = None
            return None

    def _draw_text_pil(
        self,
        img: np.ndarray,
        text: str,
        pos: Tuple[int, int],
        color_bgr: Tuple[int, int, int],
        font_size: int = 16,
    ) -> np.ndarray:
        """使用 PIL 在 OpenCV 图像上绘制文本（支持中文）。"""
        try:
            from PIL import Image, ImageDraw

            font = self._get_font(font_size)
            if font is None:
                # 终极回退：cv2（中文会显示为 ?）
                cv2.putText(img, text, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.5, color_bgr, 1)
                return img

            # BGR -> RGB
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(img_rgb)
            draw = ImageDraw.Draw(pil_img)
            color_rgb = (color_bgr[2], color_bgr[1], color_bgr[0])

            draw.text(pos, text, font=font, fill=color_rgb)

            # RGB -> BGR
            return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        except Exception as e:
            logger.warning(f"[ActionVisualizer] PIL 文本绘制失败: {e}")
            cv2.putText(img, text, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.5, color_bgr, 1)
            return img

    def _draw_text_with_background(
        self,
        img: np.ndarray,
        text: str,
        pos: Tuple[int, int],
        color_bgr: Tuple[int, int, int],
        font_size: int = 16,
        bg_color: Tuple[int, int, int] = (40, 40, 40),
        padding: int = 4,
    ) -> np.ndarray:
        """绘制带背景色的文本，提升可读性。"""
        try:
            from PIL import Image, ImageDraw

            font = self._get_font(font_size)
            if font is None:
                cv2.putText(img, text, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.5, color_bgr, 1)
                return img

            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(img_rgb)
            draw = ImageDraw.Draw(pil_img)
            color_rgb = (color_bgr[2], color_bgr[1], color_bgr[0])
            bg_rgb = (bg_color[2], bg_color[1], bg_color[0])

            x, y = pos
            bbox = draw.textbbox((0, 0), text, font=font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]

            draw.rectangle(
                [x - padding, y - padding, x + text_w + padding, y + text_h + padding],
                fill=bg_rgb,
            )
            draw.text((x, y), text, font=font, fill=color_rgb)

            return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        except Exception as e:
            logger.warning(f"[ActionVisualizer] 背景文本绘制失败: {e}")
            cv2.putText(img, text, pos, cv2.FONT_HERSHEY_SIMPLEX, 0.5, color_bgr, 1)
            return img

    def draw(self, roi_frame: np.ndarray, action: dict, roi_info: dict) -> np.ndarray:
        """在 ROI 图像上绘制动作

        Args:
            roi_frame: ROI 图像（OpenCV BGR 格式）
            action: Worker 输出的动作 {
                "action_type": "click",
                "args": {"coordinate": [x, y], "component": "..."},
                "thought": "...",
                "action_desc": "..."
            }
            roi_info: extract_roi_from_frame 返回的 info

        Returns:
            标注后的图像（BGR 格式），画布高度扩展以容纳文字面板
        """
        img = roi_frame.copy()
        h, w = img.shape[:2]

        action_type = action.get("action_type", "")
        args = action.get("args", {})
        thought = action.get("thought", "")
        action_desc = action.get("action_desc", "")

        color = self.COLORS.get(action_type, (128, 128, 128))
        roi_w, roi_h = roi_info.get("roi_size", (w, h))

        # 创建扩展画布
        new_h = self.TOP_BAR_H + h + self.BOTTOM_PANEL_H
        canvas = np.zeros((new_h, w, 3), dtype=np.uint8)
        canvas[:] = (30, 30, 30)  # 深灰背景

        # 将原图粘贴到中间区域
        canvas[self.TOP_BAR_H:self.TOP_BAR_H + h, 0:w] = img

        # 顶部栏：动作类型 + 关键参数
        top_text = f"[{action_type.upper()}]"
        if action_type == "click":
            coord = args.get("coordinate", [500, 500])
            component = args.get("component", "")
            top_text += f"  coord=({coord[0]}, {coord[1]})"
            if component:
                top_text += f"  {component}"
        elif action_type == "swipe":
            coord = args.get("coordinate", [500, 500])
            direction = args.get("direction", "down")
            top_text += f"  direction={direction}  from=({coord[0]}, {coord[1]})"
        elif action_type == "type":
            text = args.get("text", "")
            top_text += f"  text={text[:30]}"
        elif action_type in ("wait", "check", "replan", "terminate"):
            text = args.get("text", "")
            if text:
                top_text += f"  {text[:40]}"

        if action_desc and action_type not in ("click", "swipe", "type"):
            top_text += f"  {action_desc}"

        canvas = self._draw_text_pil(
            canvas, top_text, (10, 8), color, font_size=16
        )

        # 在图像区域绘制动作特定标记（几何图形，无文字）
        if action_type == "click":
            canvas = self._draw_click_on_canvas(
                canvas, args, color, roi_w, roi_h, self.TOP_BAR_H
            )
        elif action_type == "swipe":
            canvas = self._draw_swipe_on_canvas(
                canvas, args, color, roi_w, roi_h, self.TOP_BAR_H
            )
        # type / wait / check / replan / terminate 不在图像上绘制几何标记

        # 底部面板：thought
        if thought:
            thought_text = thought[:120] + "..." if len(thought) > 120 else thought
            canvas = self._draw_text_pil(
                canvas,
                f"Thought: {thought_text}",
                (10, self.TOP_BAR_H + h + 10),
                (200, 200, 200),
                font_size=14,
            )

        # 底部面板：补充 action_desc（如果还没在顶部显示过且不是点击/滑动/输入）
        if action_desc and action_type not in ("click", "swipe", "type"):
            canvas = self._draw_text_pil(
                canvas,
                f"Action: {action_desc}",
                (10, self.TOP_BAR_H + h + 38),
                (180, 180, 180),
                font_size=14,
            )

        return canvas

    def _draw_click_on_canvas(
        self,
        canvas: np.ndarray,
        args: dict,
        color: tuple,
        roi_w: int,
        roi_h: int,
        top_offset: int,
    ) -> np.ndarray:
        """绘制点击动作：红圈 + 十字线（无文字，文字在顶部栏）"""
        coord = args.get("coordinate", [500, 500])
        x = int(coord[0] / 1000 * roi_w)
        y = int(coord[1] / 1000 * roi_h)
        y_canvas = y + top_offset

        # 外圈
        cv2.circle(canvas, (x, y_canvas), 20, color, 2)
        # 内实心点
        cv2.circle(canvas, (x, y_canvas), 4, color, -1)
        # 十字线
        cv2.line(canvas, (x - 25, y_canvas), (x + 25, y_canvas), color, 1)
        cv2.line(canvas, (x, y_canvas - 25), (x, y_canvas + 25), color, 1)

        return canvas

    def _draw_swipe_on_canvas(
        self,
        canvas: np.ndarray,
        args: dict,
        color: tuple,
        roi_w: int,
        roi_h: int,
        top_offset: int,
    ) -> np.ndarray:
        """绘制滑动动作：箭头（起点 → 终点，无文字，文字在顶部栏）"""
        coord = args.get("coordinate", [500, 500])
        direction = args.get("direction", "down")
        x = int(coord[0] / 1000 * roi_w)
        y = int(coord[1] / 1000 * roi_h)
        y_canvas = y + top_offset

        # 滑动距离（20% ROI 宽度）
        swipe_dist = int(0.2 * roi_w)
        direction_offsets = {
            "up": (0, -swipe_dist),
            "down": (0, swipe_dist),
            "left": (-swipe_dist, 0),
            "right": (swipe_dist, 0),
        }
        dx, dy = direction_offsets.get(direction, (0, swipe_dist))
        end_x, end_y = x + dx, y_canvas + dy

        # 箭头线
        cv2.arrowedLine(canvas, (x, y_canvas), (end_x, end_y), color, 3, tipLength=0.2)
        # 起点圆圈
        cv2.circle(canvas, (x, y_canvas), 6, color, -1)

        return canvas

    def _draw_type_on_canvas(
        self,
        canvas: np.ndarray,
        args: dict,
        color: tuple,
        top_offset: int,
    ) -> np.ndarray:
        """绘制输入动作：无几何标记，文字在顶部栏"""
        return canvas

    def _draw_text_action_on_canvas(
        self,
        canvas: np.ndarray,
        action_type: str,
        args: dict,
        thought: str,
        color: tuple,
        top_offset: int,
    ) -> np.ndarray:
        """绘制纯文字动作：无几何标记，文字在顶部栏"""
        return canvas
