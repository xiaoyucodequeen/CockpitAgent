"""语义黑名单Agent —— 自动识别截图中的危险操作

核心创新：LLM视觉理解 + 车载IVI危险关键词库

用法:
    agent = SemanticBlacklistAgent()
    dangers = await agent.detect(frame_bytes)
    # dangers = [{"text": "恢复出厂设置", "bbox": [x1,y1,x2,y2], "level": "high"}]

注意：
- 本模块为专利创新点实现，默认不启用（通过 enable_semantic_blacklist 开关控制）
- 仅在高风险页面（设置/系统类）触发，非每步都调用
"""

import json
import logging
from typing import Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("semantic_blacklist")


# ===== Pydantic 模型 =====


class DangerItem(BaseModel):
    """危险项"""

    text: str = Field(..., description="危险文字内容")
    bbox: list[int] = Field(..., description="边界框 [x1, y1, x2, y2]")
    level: str = Field(..., description="危险等级 high/medium/low")


class DangerDetectionResult(BaseModel):
    """危险检测结果"""

    has_danger: bool = Field(False, description="是否存在危险操作")
    danger_items: list[DangerItem] = Field(default_factory=list, description="危险项列表")


# ===== 车载IVI危险关键词库 =====

IVI_DANGER_KEYWORDS = {
    "high": [
        "恢复出厂设置", "格式化", "删除所有数据", "恢复默认",
        "重置系统", "降级系统", "关闭安全系统",
    ],
    "medium": [
        "清除缓存", "重置网络", "删除数据", "恢复初始",
        "关闭蓝牙", "断开连接",
    ],
    "low": [
        "注销账号", "退出登录",
    ],
}

# 高风险页面ID列表（进入这些页面时触发语义检测）
HIGH_RISK_PAGE_PATTERNS = [
    "setting", "settings", "系统设置", "设置",
    "factory", "恢复", "重置", "格式化",
]


SEMANTIC_BLACKLIST_PROMPT = """你是车载IVI系统安全检测专家。

请分析以下车机屏幕截图，识别是否存在危险操作按钮或选项。

危险操作定义：
- 高风险：恢复出厂设置、格式化、删除所有数据、降级系统、关闭安全系统
- 中风险：清除缓存、重置网络、删除数据
- 低风险：注销账号、退出登录

输出要求：
1. 若存在危险操作，输出每个危险项的文字内容、大致位置（左上角和右下角坐标，范围0-1000）、危险等级
2. 若不存在危险操作，has_danger 为 false

输出JSON格式：
{
  "has_danger": true/false,
  "danger_items": [
    {"text": "文字内容", "bbox": [x1, y1, x2, y2], "level": "high/medium/low"}
  ]
}
"""


class SemanticBlacklistAgent:
    """语义黑名单Agent

    通过LLM视觉理解自动识别截图中的危险操作文字，无需人工预标注坐标。
    """

    def __init__(
        self,
        model_base_url: Optional[str] = None,
        model_id: Optional[str] = None,
        model_api_key: Optional[str] = None,
        danger_keywords: Optional[dict] = None,
    ):
        # 模型配置
        if model_base_url and model_id and model_api_key:
            self._model_base_url = model_base_url
            self._model_id = model_id
            self._model_api_key = model_api_key
        else:
            from config.settings import MODEL_BASE_URL, MODEL_ID, MODEL_API_KEY

            self._model_base_url = MODEL_BASE_URL
            self._model_id = MODEL_ID
            self._model_api_key = MODEL_API_KEY

        self._client = None
        self.danger_keywords = danger_keywords or IVI_DANGER_KEYWORDS

    # ===== 公开 API =====

    async def detect(self, frame_bytes: bytes) -> list[DangerItem]:
        """检测截图中的危险操作

        Args:
            frame_bytes: 截图字节数据

        Returns:
            DangerItem列表（空列表表示无危险）
        """
        if not frame_bytes:
            return []

        try:
            result = await self._call_vision_llm(frame_bytes)
            return self._filter_by_keywords(result)
        except Exception as e:
            logger.warning(f"[SemanticBlacklist] 检测失败: {e}")
            return []

    @staticmethod
    def is_high_risk_page(page_id: str) -> bool:
        """判断页面是否为高风险页面（触发语义检测的条件）"""
        if not page_id:
            return False
        pid_lower = page_id.lower()
        return any(pattern.lower() in pid_lower for pattern in HIGH_RISK_PAGE_PATTERNS)

    @staticmethod
    def is_blacklisted(
        coordinate: list,
        dangers: list[DangerItem],
        tolerance_ratio: float = 0.15,
    ) -> tuple[bool, Optional[str]]:
        """判断坐标是否在危险区域内

        Args:
            coordinate: [x, y]
            dangers: 危险项列表
            tolerance_ratio: 容差比例（危险区域外扩比例）

        Returns:
            (是否命中, 命中的危险文字)
        """
        if not coordinate or len(coordinate) < 2 or not dangers:
            return False, None

        x, y = coordinate[0], coordinate[1]

        for danger in dangers:
            bbox = danger.bbox
            if len(bbox) != 4:
                continue

            x1, y1, x2, y2 = bbox
            w, h = x2 - x1, y2 - y1

            # 外扩容差区域
            margin_x = w * tolerance_ratio
            margin_y = h * tolerance_ratio

            if (x1 - margin_x) <= x <= (x2 + margin_x) \
                    and (y1 - margin_y) <= y <= (y2 + margin_y):
                return True, danger.text

        return False, None

    # ===== 内部方法 =====

    async def _call_vision_llm(self, frame_bytes: bytes) -> DangerDetectionResult:
        """调用Vision LLM分析截图"""
        import base64

        if self._client is None:
            import openai

            self._client = openai.AsyncOpenAI(
                api_key=self._model_api_key,
                base_url=self._model_base_url,
            )

        image_b64 = base64.b64encode(frame_bytes).decode("utf-8")

        response = await self._client.chat.completions.create(
            model=self._model_id,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": SEMANTIC_BLACKLIST_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_b64}",
                            "detail": "low",
                        },
                    },
                ],
            }],
            temperature=0.1,
            max_tokens=300,
            response_format={"type": "json_object"},
        )

        content = response.choices[0].message.content or "{}"
        data = json.loads(content)

        return DangerDetectionResult(
            has_danger=data.get("has_danger", False),
            danger_items=[
                DangerItem(
                    text=item.get("text", ""),
                    bbox=item.get("bbox", [0, 0, 0, 0]),
                    level=item.get("level", "medium"),
                )
                for item in data.get("danger_items", [])
            ],
        )

    def _filter_by_keywords(self, result: DangerDetectionResult) -> list[DangerItem]:
        """用车载IVI危险关键词库过滤LLM结果"""
        filtered: list[DangerItem] = []

        for item in result.danger_items:
            item_text = item.text.lower()

            # 匹配关键词库
            matched_level = None
            for level, keywords in self.danger_keywords.items():
                for kw in keywords:
                    if kw.lower() in item_text or item_text in kw.lower():
                        matched_level = level
                        break
                if matched_level:
                    break

            if matched_level:
                # 使用关键词库中的等级（覆盖LLM的判断）
                item.level = matched_level
                filtered.append(item)
                logger.info(
                    f"[SemanticBlacklist] 识别到危险操作: '{item.text}' "
                    f"level={item.level} bbox={item.bbox}"
                )

        return filtered
