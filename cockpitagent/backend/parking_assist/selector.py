from __future__ import annotations

import base64
import json
import logging
from typing import Any

import cv2

from .models import ParkingSpace


logger = logging.getLogger(__name__)


PARKING_SPACE_PROMPT = """这是一张泊入车位选择面板的截图。每个蓝色框代表一个可选车位。

未选中的车位框显示数字编号。
当前选中的车位框不显示原编号，而是显示字母 P。
P 替代了该车位原来显示的数字。

请返回：
1. 所有显示数字的蓝色车位框，包括数字和 bbox。
2. 显示 P 的蓝色车位框，包括 bbox。

不要推测 P 原来的数字。
不要返回灰色框、车辆图形、按钮或其他图标。
bbox 使用这张截图内的 0-1000 归一化坐标。
只返回 JSON，不要添加解释或 Markdown：
{"spaces":[{"number":2,"bbox":[x1,y1,x2,y2],"confidence":"high"}],"selected":{"label":"P","bbox":[x1,y1,x2,y2],"confidence":"high"}}

没有数字车位时，spaces 返回 []。
没有 P 车位时，selected 返回 null。
"""


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw[:-3]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    if start < 0:
        raise ValueError("豆包未返回JSON对象")
    depth = 0
    for index in range(start, len(raw)):
        if raw[index] == "{":
            depth += 1
        elif raw[index] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(raw[start : index + 1])
                except json.JSONDecodeError as exc:
                    raise ValueError("豆包返回的JSON无法解析") from exc
    raise ValueError("豆包返回的JSON不完整")


def _parse_bbox(bbox: Any) -> tuple[int, int, int, int] | None:
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = [int(round(float(v))) for v in bbox]
    except (TypeError, ValueError):
        return None
    if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
        return None
    return x1, y1, x2, y2


def _parse_parking_layout(
    content: str,
) -> tuple[list[ParkingSpace], tuple[int, int, int, int] | None]:
    payload = _extract_json_object(content)
    parsed: list[ParkingSpace] = []
    seen: set[int] = set()
    for item in payload.get("spaces", []):
        number = item.get("number")
        bbox = item.get("bbox")
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            continue
        if isinstance(number, float) and not number.is_integer():
            continue
        number = int(number)
        parsed_bbox = _parse_bbox(bbox)
        if number <= 0 or number in seen or parsed_bbox is None:
            continue
        x1, y1, x2, y2 = parsed_bbox
        parsed.append(
            ParkingSpace(
                number=number,
                bbox=(x1, y1, x2, y2),
                center=((x1 + x2) // 2, (y1 + y2) // 2),
                confidence=str(item.get("confidence") or "medium").lower(),
            )
        )
        seen.add(number)
    selected = payload.get("selected")
    selected_bbox = (
        _parse_bbox(selected.get("bbox")) if isinstance(selected, dict) else None
    )
    return sorted(parsed, key=lambda space: space.number), selected_bbox


def parse_parking_spaces(content: str) -> list[ParkingSpace]:
    """向后兼容的数字车位解析接口。"""
    spaces, _ = _parse_parking_layout(content)
    return spaces


class DoubaoParkingSpaceSelector:
    """One-shot dynamic parking-space detector.

    Input coordinates are relative to the cropped parking panel. The selected
    coordinate returned by ``select_smallest`` is mapped back to the full
    screen ROI's normalized 0-1000 coordinate system.
    """

    def __init__(self, *, client=None, model_id: str | None = None):
        if client is None:
            import openai
            from config.settings import MODEL_API_KEY, MODEL_BASE_URL

            client = openai.AsyncOpenAI(api_key=MODEL_API_KEY, base_url=MODEL_BASE_URL)
        if model_id is None:
            from config.settings import MODEL_ID

            model_id = MODEL_ID
        self.client = client
        self.model_id = model_id

    async def _request_layout(
        self, panel_image
    ) -> tuple[list[ParkingSpace], tuple[int, int, int, int] | None]:
        ok, encoded = cv2.imencode(".jpg", panel_image)
        if not ok:
            raise ValueError("车位面板JPEG编码失败")
        image_b64 = base64.b64encode(encoded.tobytes()).decode("ascii")
        kwargs = dict(
            model=self.model_id,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": PARKING_SPACE_PROMPT},
                    {"type": "image_url", "image_url": {
                        "url": f"data:image/jpeg;base64,{image_b64}", "detail": "high"
                    }},
                ],
            }],
            temperature=0.0,
            max_tokens=512,
        )
        # This module always uses AsyncOpenAI in production.  Call it exactly
        # like the project's other async Doubao integrations.  The SDK wraps
        # ``create`` in a regular-looking method, so iscoroutinefunction(create)
        # can be False even though calling it returns an awaitable.
        response = await self.client.chat.completions.create(**kwargs)
        raw_content = response.choices[0].message.content or ""
        compact_content = " ".join(raw_content.split())
        if len(compact_content) > 1000:
            compact_content = compact_content[:1000] + "...<truncated>"
        logger.info(
            "[ParkingAssist] 豆包原始结果=%s",
            compact_content or "<empty>",
        )
        return _parse_parking_layout(raw_content)

    async def detect(self, panel_image) -> list[ParkingSpace]:
        """保留原接口，仅返回可见的数字车位。"""
        spaces, _ = await self._request_layout(panel_image)
        return spaces

    async def select_smallest(
        self,
        panel_image,
        panel_bbox: list[int] | tuple[int, int, int, int],
    ) -> tuple[ParkingSpace, tuple[int, int] | None]:
        spaces, selected_bbox = await self._request_layout(panel_image)
        if not spaces and selected_bbox is None:
            raise ValueError("当前画面未识别到数字车位或已选P车位")

        visible_numbers = {space.number for space in spaces}
        inferred_p_number = None
        if selected_bbox is not None:
            inferred_p_number = 1
            while inferred_p_number in visible_numbers:
                inferred_p_number += 1

        target_number = min(
            visible_numbers
            | ({inferred_p_number} if inferred_p_number is not None else set())
        )
        logger.info(
            "[ParkingAssist] 豆包识别车位=%s p_inferred=%s selected=%s",
            sorted(visible_numbers),
            inferred_p_number,
            target_number,
        )

        if inferred_p_number == target_number:
            x1, y1, x2, y2 = selected_bbox
            selected = ParkingSpace(
                number=target_number,
                bbox=selected_bbox,
                center=((x1 + x2) // 2, (y1 + y2) // 2),
                confidence="selected",
            )
            # None 表示最小号已经是 P，不需要再次点击车位。
            return selected, None

        selected = next(
            space for space in spaces if space.number == target_number
        )
        px1, py1, px2, py2 = panel_bbox
        panel_width = px2 - px1
        panel_height = py2 - py1
        screen_center = (
            round(px1 + selected.center[0] * panel_width / 1000),
            round(py1 + selected.center[1] * panel_height / 1000),
        )
        return selected, screen_center
