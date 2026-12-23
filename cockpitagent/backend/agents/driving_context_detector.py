"""驾驶上下文检测器 —— 从截图识别驾驶状态

核心创新：从车机屏幕截图中识别驾驶模式、夜间模式、停车状态等上下文信息，
用于动态调整安全策略。

用法:
    detector = DrivingContextDetector()
    ctx = await detector.detect(frame_bytes)
    # ctx.is_driving → 是否处于行驶状态
    # ctx.is_night_mode → 是否夜间模式
    # ctx.gear → 档位（D/R/P/N）

注意：
- 本模块为专利创新点实现，默认不启用（通过 enable_driving_context 开关控制）
- 检测基于轻量OCR/视觉分析，延迟较低
"""

import json
import logging
from typing import Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("driving_context")


# ===== Pydantic 模型 =====


class DrivingContext(BaseModel):
    """驾驶上下文"""

    is_driving: bool = Field(False, description="是否处于行驶状态")
    is_night_mode: bool = Field(False, description="是否夜间模式")
    is_parked: bool = Field(False, description="是否停车状态")
    gear: Optional[str] = Field(None, description="档位 D/R/P/N")
    speed: Optional[int] = Field(None, description="车速 km/h")


# ===== 检测规则 =====

# 档位识别模式（OCR文字匹配）
GEAR_PATTERNS = {
    "D": ["D", "D档", "前进", " Drive"],
    "R": ["R", "R档", "倒车", "Reverse"],
    "P": ["P", "P档", "停车", "Park"],
    "N": ["N", "N档", "空挡", "Neutral"],
}

# 夜间模式识别模式
NIGHT_MODE_PATTERNS = [
    "夜间模式", "Night", "Dark Mode", "深色模式",
    "夜间", "月亮", "Moon",
]

# 车速显示区域特征（简化版：识别数字+"km/h"或"km"）
SPEED_PATTERNS = ["km/h", "km/h", "km", "KM/H"]

DRIVING_CONTEXT_PROMPT = """你是车载IVI系统状态识别专家。

请分析以下车机屏幕截图，识别当前驾驶状态信息：

1. 档位：屏幕中是否显示 D（前进）、R（倒车）、P（停车）、N（空挡）档位？
2. 车速：屏幕中是否显示车速数字（如"60 km/h"）？
3. 夜间模式：屏幕是否为深色主题/夜间模式？
4. 行驶状态：根据档位和车速判断是否在行驶

输出JSON格式：
{
  "gear": "D/R/P/N/null",
  "speed": 数字或null,
  "is_night_mode": true/false,
  "is_driving": true/false,
  "is_parked": true/false
}

注意：
- 若无法识别某项，输出null
- is_driving：档位为D/R且车速>0时为true
- is_parked：档位为P时为true
"""


class DrivingContextDetector:
    """驾驶上下文检测器

    通过LLM/OCR从截图中识别驾驶状态，用于动态调整安全策略。
    例如：
    - 驾驶模式下禁止进入视频/游戏页面（防止驾驶员分心）
    - 夜间模式下优先测试亮度设置页面
    - 停车状态下允许测试全景影像/自动泊车
    """

    def __init__(
        self,
        model_base_url: Optional[str] = None,
        model_id: Optional[str] = None,
        model_api_key: Optional[str] = None,
        use_vision_llm: bool = True,  # True=Vision LLM, False=纯OCR规则
    ):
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
        self.use_vision_llm = use_vision_llm

    # ===== 公开 API =====

    async def detect(self, frame_bytes: bytes) -> DrivingContext:
        """检测截图中的驾驶上下文

        Args:
            frame_bytes: 截图字节数据

        Returns:
            DrivingContext: 驾驶状态信息
        """
        if not frame_bytes:
            return DrivingContext()

        try:
            if self.use_vision_llm:
                return await self._detect_by_vision_llm(frame_bytes)
            else:
                return await self._detect_by_ocr_rules(frame_bytes)
        except Exception as e:
            logger.warning(f"[DrivingContext] 检测失败: {e}")
            return DrivingContext()

    def should_block_page(self, ctx: DrivingContext, target_page_id: str) -> tuple[bool, Optional[str]]:
        """根据驾驶上下文判断是否应该拦截目标页面

        Returns:
            (是否拦截, 拦截原因)
        """
        if not ctx.is_driving:
            return False, None

        # 驾驶模式下禁止的页面类型
        blocked_patterns = [
            "video", "movie", "film", "视频", "电影",
            "game", "gaming", "游戏",
            "tv", "电视",
        ]

        pid_lower = target_page_id.lower()
        for pattern in blocked_patterns:
            if pattern in pid_lower:
                return True, f"驾驶模式下禁止进入 {target_page_id}（防止分心）"

        return False, None

    def get_priority_pages(self, ctx: DrivingContext) -> list[str]:
        """根据驾驶上下文返回优先测试的页面

        Returns:
            页面ID列表（优先级排序）
        """
        priorities = []

        if ctx.is_night_mode:
            # 夜间模式优先测试显示设置
            priorities.extend(["uog_settings_display", "uog_settings", "uog_brightness"])

        if ctx.is_parked:
            # 停车状态优先测试驾驶辅助
            priorities.extend(["uog_panorama", "uog_avm", "uog_apa"])

        return priorities

    # ===== 内部方法 =====

    async def _detect_by_vision_llm(self, frame_bytes: bytes) -> DrivingContext:
        """使用Vision LLM检测驾驶上下文"""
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
                    {"type": "text", "text": DRIVING_CONTEXT_PROMPT},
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
            max_tokens=200,
            response_format={"type": "json_object"},
        )

        content = response.choices[0].message.content or "{}"
        data = json.loads(content)

        return DrivingContext(
            gear=data.get("gear") if data.get("gear") != "null" else None,
            speed=data.get("speed"),
            is_night_mode=data.get("is_night_mode", False),
            is_driving=data.get("is_driving", False),
            is_parked=data.get("is_parked", False),
        )

    async def _detect_by_ocr_rules(self, frame_bytes: bytes) -> DrivingContext:
        """使用OCR规则检测驾驶上下文（轻量方案，无需LLM）

        预留接口，未来可接入Tesseract/OCR服务。
        当前返回空结果，作为兜底方案。
        """
        # TODO: 接入OCR服务后实现
        logger.debug("[DrivingContext] OCR规则检测未实现，返回空结果")
        return DrivingContext()
