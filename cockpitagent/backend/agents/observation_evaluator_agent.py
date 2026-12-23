"""观测评估器 Agent (Observation Evaluator Agent)

LLM 视觉重排序 Agent：给每个候选页面打分，评估截图与页面的匹配度。

当前实现：Doubao Vision API（作为 HybridObservationEvaluator 的 LLM fallback）
未来可替换：Qwen3-VL-Reranker-2B 或其他专用 ReRanker
"""
import base64
import json
import logging
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)

# 复用全局配置
API_KEY = os.getenv("MODEL_API_KEY")
BASE_URL = os.getenv("MODEL_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
MODEL_ID = os.getenv("MODEL_ID", "doubao-seed-1-6-vision-250815")

# 未来可配置为 Qwen ReRanker
# RERANKER_MODEL_ID = os.getenv("RERANKER_MODEL_ID", "Qwen/Qwen3-VL-Reranker-2B")


def _get_openai_client():
    import openai
    return openai.OpenAI(api_key=API_KEY, base_url=BASE_URL)


def _encode_image_bytes(frame: bytes) -> str:
    return base64.b64encode(frame).decode("utf-8")


def _parse_json_response(content: str) -> dict:
    """解析 LLM 返回的 JSON，容错处理"""
    cleaned = content.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    if cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()
    # 尝试修复常见 JSON 截断：末尾缺少 }
    if not cleaned.endswith("}"):
        last_brace = cleaned.rfind("}")
        if last_brace > 0:
            cleaned = cleaned[: last_brace + 1]
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.warning(f"[JSONParse] 解析失败: {e}, content[:200]={cleaned[:200]}")
        return {}


class ObservationEvaluatorAgent:
    """LLM 视觉重排序 Agent

    职责：给每个候选页面打分（0-100），评估截图与页面的匹配度。

    当前实现使用 Doubao Vision API，支持两种模式：
    1. TopK 模式：给多个候选打分，返回排序后的分数
    2. 单一模式：直接判断当前截图是否属于目标页面（用于验证）

    未来可替换为 Qwen3-VL-Reranker-2B 等专用 ReRanker。
    """

    def __init__(
        self,
        model_id: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        detail: str = "low",
        temperature: float = 0.0,
        max_tokens: int = 256,
    ):
        """
        Args:
            model_id: 模型 ID，默认从环境变量读取
            base_url: API base URL
            api_key: API key
            detail: 图片细节级别（"low" | "high" | "auto"）
            temperature: 采样温度
            max_tokens: 最大输出 token 数
        """
        self.model_id = model_id or MODEL_ID
        self.base_url = base_url or BASE_URL
        self.api_key = api_key or API_KEY
        self.detail = detail
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._client = None

    def _get_client(self):
        if self._client is None:
            import openai
            self._client = openai.OpenAI(
                api_key=self.api_key, base_url=self.base_url
            )
        return self._client

    async def evaluate(
        self, frame_bytes: bytes, candidates: list[dict]
    ) -> dict[str, float]:
        """评估截图与候选页面的匹配度

        Args:
            frame_bytes: 当前屏幕截图
            candidates: 候选页面列表
                [{"page_id": str, "page_name": str, ...}, ...]

        Returns:
            {page_id: raw_score(0.0~100.0), ...}
            按分数降序排列。不包含不在候选列表中的 page_id。
        """
        if not candidates:
            return {}

        # 构建 prompt
        page_list = "\n".join([
            f"- {p['page_id']}: {p.get('page_name', p['page_id'])}"
            for p in candidates
        ])

        prompt = f"""你是一名车机测试工程师。请识别这张车机屏幕截图属于以下哪个页面。

已知页面：
{page_list}

请对以上每个候选页面打分（0-100），评估当前截图与该页面的匹配程度。
输出严格 JSON 格式：
{{
  "scores": [
    {{"page_id": "页面ID", "score": 85}},
    ...
  ]
}}

注意：
- 所有候选页面都必须打分
- score 越高表示匹配度越高
- 如果完全不符合任何页面，所有 score 应低于 30
"""
        image_b64 = _encode_image_bytes(frame_bytes)
        t0 = time.perf_counter()

        try:
            response = self._get_client().chat.completions.create(
                model=self.model_id,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{image_b64}",
                                    "detail": self.detail,
                                },
                            },
                        ],
                    }
                ],
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception as e:
            logger.error(f"[ObservationEvaluator] LLM API 调用失败: {e}")
            raise

        latency = time.perf_counter() - t0
        content = response.choices[0].message.content.strip()
        logger.debug(
            f"[ObservationEvaluator] 耗时={latency*1000:.0f}ms, "
            f"输出={content[:200]}"
        )

        # 解析分数
        result: dict[str, float] = {}
        try:
            data = _parse_json_response(content)
            scores = data.get("scores", [])
            for item in scores:
                pid = item.get("page_id", "")
                score = float(item.get("score", 0))
                # 验证 page_id 在候选列表中
                if pid and any(p["page_id"] == pid for p in candidates):
                    result[pid] = score  # 保持 0-100 原始分数
        except Exception as e:
            logger.warning(
                f"[ObservationEvaluator] 分数解析失败: {e}，"
                f"回退到子串匹配"
            )
            # Fallback：子串匹配
            for p in candidates:
                if p["page_id"] in content:
                    result[p["page_id"]] = 100.0
                    break

        # 按分数降序
        sorted_result = dict(
            sorted(result.items(), key=lambda x: x[1], reverse=True)
        )
        logger.info(f"[ObservationEvaluator] scores={sorted_result}")
        return sorted_result

    async def evaluate_single(
        self, frame_bytes: bytes, page_id: str, page_name: str
    ) -> float:
        """评估截图是否属于单个页面（返回 0-100 分数）

        用于页面验证场景（如 Navigator._verify_page）。
        """
        result = await self.evaluate(
            frame_bytes,
            [{"page_id": page_id, "page_name": page_name}],
        )
        return result.get(page_id, 0.0)
