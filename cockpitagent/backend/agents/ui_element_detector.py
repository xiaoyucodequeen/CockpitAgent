"""可复用 UI 元素检测器（豆包 Vision，可注入 client）。纯函数，无 DB、无副作用。"""
import asyncio, base64, io, json, logging, re
from PIL import Image

logger = logging.getLogger(__name__)

UI_DETECTOR_PROMPT = """你是一个汽车中控屏幕UI元素检测专家。

请仔细分析这张屏幕截图，识别图中所有可交互的UI元素。

要求：
1. 识别所有可点击、可滑动、可切换的组件
2. 对每个元素返回：
   - name: 元素的中文名称
   - type: 元素类型（button, switch, slider, tab, card, icon, input, checkbox 等）
   - bbox: 边界框坐标 [x1, y1, x2, y2]，使用归一化坐标（范围 0-1000）
   - confidence: 检测置信度（high/medium/low）
3. 开关（switch）类型：如果看到左右滑块形状，请识别并标注开关状态和开关滑块位置
4. 图标（icon）：底部 Dock 栏、顶部状态栏的图标也需要识别

输出格式（严格 JSON，不要换行，不要 markdown 标记）：
{
  "page_name": "页面名称",
  "elements": [
    {"name": "元素名称", "type": "button", "bbox": [x1, y1, x2, y2], "confidence": "high"}
  ]
}

只返回 JSON，不要有任何其他文字说明。"""


def _encode_frame(frame: bytes) -> str:
    return base64.b64encode(frame).decode("utf-8")


def _extract_first_json_object(text: str):
    """提取第一个括号平衡的 {...} 子串——比贪婪/非贪婪正则都稳：
    贪婪会吞到最后一个 }（多块时过头），非贪婪会在第一个 } 截断（嵌套时不全）。"""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _parse_json_response(content: str) -> dict:
    cleaned = (content or "").strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    snippet = _extract_first_json_object(cleaned)
    if snippet:
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            pass
    logger.warning(f"JSON 解析失败，返回空: {(content or '')[:200]}")
    return {}


def _normalize_bbox(bbox: list, img_w: int, img_h: int):
    if not bbox or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    mx = max(x1, y1, x2, y2)
    if 0 < mx <= 1.0:
        # 0-1 归一化坐标 → 0-1000
        x1, y1, x2, y2 = x1 * 1000, y1 * 1000, x2 * 1000, y2 * 1000
    elif mx > 1100:
        # 像素坐标 → 0-1000
        if not img_w or not img_h:
            return None
        sx, sy = 1000.0 / img_w, 1000.0 / img_h
        x1 *= sx; x2 *= sx; y1 *= sy; y2 *= sy
    x1 = max(0, min(1000, int(round(x1)))); y1 = max(0, min(1000, int(round(y1))))
    x2 = max(0, min(1000, int(round(x2)))); y2 = max(0, min(1000, int(round(y2))))
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def _compute_zone(bbox: list) -> str:
    cx = (bbox[0] + bbox[2]) / 2
    cy = (bbox[1] + bbox[3]) / 2
    col = "左" if cx < 334 else ("中" if cx < 667 else "右")
    row = "上" if cy < 334 else ("中" if cy < 667 else "下")
    if col == "中" and row == "中":
        return "中心"
    return f"{col}{row}"


def _make_element_id(page_id: str, idx: int, name: str) -> str:
    safe = re.sub(r"\s+", "_", name).strip("_")[:20]
    return f"{page_id}_e{idx:02d}_{safe}"


async def detect_ui_elements(
    frame: bytes,
    *,
    client=None,
    model_id=None,
    return_page: bool = False,
) -> list[dict] | dict:
    """检测 JPEG 帧中的 UI 元素。client/model_id 可注入（便于测试）。失败抛异常。"""
    import openai
    if client is None:
        from config.settings import MODEL_API_KEY, MODEL_BASE_URL
        client = openai.OpenAI(api_key=MODEL_API_KEY, base_url=MODEL_BASE_URL)
    if model_id is None:
        from config.settings import MODEL_ID
        model_id = MODEL_ID

    image_b64 = _encode_frame(frame)
    create = client.chat.completions.create
    if asyncio.iscoroutinefunction(create):
        response = await create(
            model=model_id,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": UI_DETECTOR_PROMPT},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/jpeg;base64,{image_b64}", "detail": "high"}},
            ]}],
            temperature=0.2,
            max_tokens=4096,
        )
    else:
        # 同步 OpenAI client：扔到线程池，避免阻塞事件循环，让 Semaphore 真并发
        response = await asyncio.to_thread(
            create,
            model=model_id,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": UI_DETECTOR_PROMPT},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/jpeg;base64,{image_b64}", "detail": "high"}},
            ]}],
            temperature=0.2,
            max_tokens=4096,
        )
    result = _parse_json_response(response.choices[0].message.content)

    try:
        img_w, img_h = Image.open(io.BytesIO(frame)).size
    except Exception:
        img_w, img_h = 1920, 1080

    out = []
    for e in result.get("elements", []):
        name = (e.get("name") or "").strip()
        if not name:
            continue
        bbox = _normalize_bbox(e.get("bbox", []), img_w, img_h)
        if bbox is None:
            logger.warning(f"跳过非法 bbox 元素: {e.get('name')} {e.get('bbox')}")
            continue
        out.append({
            "name": name,
            "type": (e.get("type") or "unknown").strip().lower(),
            "bbox": bbox,
            "zone": _compute_zone(bbox),
            "confidence": (e.get("confidence") or "medium").strip().lower(),
        })
    if return_page:
        return {
            "page_name": (result.get("page_name") or "").strip(),
            "elements": out,
        }
    return out
