"""动作效果验证器（基于 Agent S s3 BBON 改造）

职责：验证一个动作是否产生了预期的屏幕变化。
核心逻辑：
1. 在 before 截图上标记动作位置（红圈）
2. 截取 after 截图的动作位置附近放大图
3. 调用 Doubao Vision API 判断是否有预期变化

用法:
    verifier = ActionVerifier()
    is_effective, reason = await verifier.verify(
        before_frame=frame_before,
        after_frame=frame_after,
        action={"action_type": "click", "coordinate": [500, 500]},
        expected_change="进入应用列表页面",
    )
"""
import base64
import io
import json
import logging
import os
import time
from io import BytesIO
from typing import Optional

import cv2
import numpy as np
import openai
from config.settings import (
    MODEL_API_KEY,
    MODEL_BASE_URL,
    MODEL_ID,
    QWEN_VERIFIER_API_KEY,
    QWEN_VERIFIER_BASE_URL,
    QWEN_VERIFIER_MODEL_ID,
    QWEN_VERIFIER_TIMEOUT,
)
from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)

# 复用项目模型配置
_API_KEY = MODEL_API_KEY or os.getenv("VISION_API_KEY")
_BASE_URL = MODEL_BASE_URL or os.getenv("VISION_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
_MODEL_ID = MODEL_ID or os.getenv("VISION_MODEL_ID", "doubao-seed-1-6-vision-250815")

# 系统提示词（参考 Agent S s3 BBON）
_VERIFIER_SYSTEM_PROMPT = """你是一位 GUI 动作效果验证专家。

给你两张截图（动作前、动作后），以及一个动作描述。
请判断该动作是否产生了预期的屏幕变化。

验证标准：
1. 仔细对比两张截图的整体布局和元素差异
2. 关注动作位置附近（红圈标记处）是否有明显变化
3. 如果屏幕完全没有变化，说明动作无效（可能点错了位置或点击未生效）
4. 如果屏幕发生了变化但与预期不符，说明动作方向错误

输出格式（严格 JSON，不要 markdown，不要额外文字）：
{"effective": true/false, "reason": "简短中文说明"}
"""


class ActionVerifier:
    """动作效果验证器

    基于 Agent S s3 BBON 的 BehaviorNarrator 改造，用于在线验证动作效果。
    """

    def __init__(self):
        self.client = openai.OpenAI(api_key=_API_KEY, base_url=_BASE_URL)

    @staticmethod
    def describe_terminate_verifier(provider: str) -> str:
        provider = (provider or "qwen").lower()
        if provider == "qwen":
            return (
                f"selected=qwen base_url={QWEN_VERIFIER_BASE_URL} "
                f"model={QWEN_VERIFIER_MODEL_ID} timeout={QWEN_VERIFIER_TIMEOUT}s "
                "thinking=false"
            )
        return f"selected=doubao base_url={_BASE_URL} model={_MODEL_ID}"

    async def verify_task_completion_qwen(
        self,
        before_frame: Optional[bytes],
        after_frame: bytes,
        instruction: str,
    ) -> tuple[bool, str]:
        """Verify final task completion with the configured Qwen verifier service."""
        content = []
        if before_frame is not None:
            content.extend([
                {"type": "text", "text": "操作前截图："},
                self._image_message(before_frame),
            ])
        content.extend([
            {"type": "text", "text": "操作后截图："},
            self._image_message(after_frame),
            {
                "type": "text",
                "text": (
                    f"任务描述：{instruction}\n"
                    "请判断任务是否已经完成。只回答“已完成”或“未完成”，"
                    "并简要说明判断依据。"
                ),
            },
        ])

        try:
            client = openai.OpenAI(
                api_key=QWEN_VERIFIER_API_KEY,
                base_url=QWEN_VERIFIER_BASE_URL,
            )
            t0 = time.perf_counter()
            response = client.chat.completions.create(
                model=QWEN_VERIFIER_MODEL_ID,
                messages=[{"role": "user", "content": content}],
                temperature=0.1,
                max_tokens=200,
                timeout=QWEN_VERIFIER_TIMEOUT,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )
            latency = time.perf_counter() - t0
            raw = (response.choices[0].message.content or "").strip()
            finished = self._parse_qwen_completion(raw)
            logger.info(
                "[TerminateVerifier] result provider=qwen valid=%s latency=%.0fms reason=%s",
                finished,
                latency * 1000,
                raw,
            )
            return finished, raw or "Qwen verifier returned empty response"
        except Exception as e:
            logger.error(f"[TerminateVerifier] qwen verifier failed: {e}")
            return True, f"Qwen verifier exception, default pass: {e}"

    async def verify_goal_state(
        self,
        frame: bytes,
        instruction: str,
    ) -> tuple[bool, str]:
        """验证当前截图是否显示任务目标已达成（用于 Worker 返回 terminate 时验证）

        Args:
            frame: 当前截图
            instruction: 原始任务指令

        Returns:
            (is_goal_reached, reason)
        """
        b64 = base64.b64encode(frame).decode("utf-8")
        messages = [
            {"role": "system", "content": _VERIFIER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"任务指令：{instruction}\n\n请判断当前截图显示任务目标是否已经达成。"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}},
                ],
            },
        ]
        try:
            response = self.client.chat.completions.create(
                model=_MODEL_ID,
                messages=messages,
                temperature=0.0,
                max_tokens=256,
            )
            content = response.choices[0].message.content.strip()
            result = self._parse_json(content)
            return result.get("effective", False), result.get("reason", "未提供原因")
        except Exception as e:
            logger.error(f"verify_goal_state 失败: {e}")
            return True, f"验证异常，默认通过: {e}"

    async def verify(
        self,
        before_frame: bytes,
        after_frame: bytes,
        action: dict,
        expected_change: str = "",
    ) -> tuple[bool, str]:
        """验证动作是否有效

        Args:
            before_frame: 动作执行前的截图（JPEG bytes）
            after_frame: 动作执行后的截图（JPEG bytes）
            action: 动作字典，如 {"action_type": "click", "coordinate": [x, y]}
            expected_change: 预期变化描述（如"进入应用列表页面"）

        Returns:
            (is_effective, reason)
        """
        action_type = action.get("action_type", "")
        coordinate = action.get("coordinate", [])

        # 只有 click/swipe 类型需要标记位置
        if action_type in ("click", "swipe") and coordinate and len(coordinate) >= 2:
            x, y = coordinate[0], coordinate[1]
            before_marked = self._mark_action(before_frame, x, y, action_type)
            after_zoomed, after_marked = self._get_zoomed_image(
                after_frame, x, y, width=300, height=300, scale=2
            )
        else:
            before_marked = before_frame
            after_marked = after_frame
            after_zoomed = None

        # 构建 prompt
        user_text = "请判断以下动作是否产生了预期的屏幕变化。\n\n"
        if expected_change:
            user_text += f"预期变化：{expected_change}\n"
        user_text += f"动作类型：{action_type}\n"
        if coordinate:
            user_text += f"动作坐标：[{coordinate[0]}, {coordinate[1]}]（0~1000 归一化）\n"

        # 构建多模态消息
        messages = [
            {"role": "system", "content": _VERIFIER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "text", "text": "动作前截图（红圈标记动作位置）："},
                    self._image_message(before_marked),
                    {"type": "text", "text": "动作后截图："},
                    self._image_message(after_marked),
                ],
            },
        ]

        if after_zoomed:
            messages[1]["content"].extend([
                {"type": "text", "text": "动作后截图（动作位置附近放大）："},
                self._image_message(after_zoomed),
            ])

        try:
            t0 = __import__("time").perf_counter()
            response = self.client.chat.completions.create(
                model=_MODEL_ID,
                messages=messages,
                temperature=0.0,
                max_tokens=256,
            )
            latency = __import__("time").perf_counter() - t0
            content = response.choices[0].message.content.strip()
            logger.info(f"ActionVerifier 结果: {content} (latency={latency*1000:.0f}ms)")

            result = self._parse_json(content)
            effective = result.get("effective", False)
            reason = result.get("reason", "未提供原因")
            return effective, reason

        except Exception as e:
            logger.error(f"ActionVerifier 调用失败: {e}")
            # 验证失败时默认认为动作有效（避免阻塞主循环）
            return True, f"验证器异常，默认通过: {e}"

    # ===== 内部方法 =====

    @staticmethod
    def _mark_action(frame: bytes, x: int, y: int, action_type: str) -> bytes:
        """在截图上标记动作位置（红圈）"""
        img = Image.open(BytesIO(frame)).convert("RGB")
        draw = ImageDraw.Draw(img)

        # 坐标是 0~1000 归一化，转为像素坐标
        px = int(x * img.width / 1000)
        py = int(y * img.height / 1000)

        # 画红圈
        radius = max(8, min(img.width, img.height) // 80)
        draw.ellipse(
            [(px - radius, py - radius), (px + radius, py + radius)],
            outline=(255, 0, 0),
            width=3,
        )

        # 画十字线
        line_len = radius + 5
        draw.line([(px - line_len, py), (px + line_len, py)], fill=(255, 0, 0), width=2)
        draw.line([(px, py - line_len), (px, py + line_len)], fill=(255, 0, 0), width=2)

        buf = BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return buf.getvalue()

    @staticmethod
    def _get_zoomed_image(
        frame: bytes,
        x: int,
        y: int,
        width: int = 300,
        height: int = 300,
        scale: int = 2,
    ) -> tuple[bytes, bytes]:
        """截取动作位置附近的放大图

        Returns:
            (zoomed_bytes, marked_original_bytes)
        """
        img = Image.open(BytesIO(frame)).convert("RGB")
        W, H = img.size

        # 归一化坐标转像素
        px = int(x * W / 1000)
        py = int(y * H / 1000)

        # 计算裁剪区域（以动作位置为中心）
        left = min(max(px - width // 2, 0), W - width)
        top = min(max(py - height // 2, 0), H - height)
        right = left + width
        bottom = top + height

        # 原始图加红框标记 zoom 区域
        marked_img = img.copy()
        draw = ImageDraw.Draw(marked_img)
        draw.rectangle([left, top, right, bottom], outline="red", width=3)

        # 裁剪 + 放大
        zoomed = img.crop((left, top, right, bottom))
        if scale > 1:
            zoomed = zoomed.resize(
                (width * scale, height * scale),
                Image.LANCZOS,
            )

        # 转 bytes
        buf_original = BytesIO()
        marked_img.save(buf_original, format="JPEG", quality=85)

        buf_zoomed = BytesIO()
        zoomed.save(buf_zoomed, format="JPEG", quality=85)

        return buf_zoomed.getvalue(), buf_original.getvalue()

    @staticmethod
    def _image_message(frame: bytes) -> dict:
        """构建 OpenAI 兼容格式的图像消息"""
        b64 = base64.b64encode(frame).decode("utf-8")
        return {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"},
        }

    @staticmethod
    def _parse_qwen_completion(text: str) -> bool:
        cleaned = text.strip()
        negative_markers = ("未完成", "没有完成", "尚未完成", "未达成", "失败")
        positive_markers = ("已完成", "完成", "成功", "达成")
        if any(marker in cleaned for marker in negative_markers):
            return False
        return any(marker in cleaned[:80] for marker in positive_markers)

    @staticmethod
    def _parse_json(text: str) -> dict:
        """安全解析 JSON"""
        cleaned = text.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:]
        if cleaned.startswith("```"):
            cleaned = cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            logger.warning(f"ActionVerifier JSON 解析失败: {text[:200]}")
            return {"effective": False, "reason": f"无法解析验证结果: {text[:100]}"}
