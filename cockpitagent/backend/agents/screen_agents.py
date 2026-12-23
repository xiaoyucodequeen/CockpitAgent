"""屏幕分析Agent配置

使用 Agno 框架统一管理所有 Agent

生产环境（prod）：
- 使用豆包 Response API（OpenAIResponses）
- 支持 previous_response_id 缓存
- 50-90% API 成本降低

开发环境（dev）：
- 使用标准 VLLM API
- 完整的日志输出
"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from agno.agent import Agent
from agno.media import Image as AgnoImage
from agno.models.message import Message
from agno.models.openai.responses import OpenAIResponses
from agno.models.vllm import VLLM
from config.settings import ENV, MODEL_API_KEY, MODEL_BASE_URL, MODEL_ID
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ===== Pydantic 模型 =====


class BBox(BaseModel):
    """边界框数据结构"""

    x1: int = Field(..., description="左上角x坐标", ge=0)
    y1: int = Field(..., description="左上角y坐标", ge=0)
    x2: int = Field(..., description="右下角x坐标", gt=0)
    y2: int = Field(..., description="右下角y坐标", gt=0)
    component_name: str = Field(..., description="组件名称")


class ConditionEvaluation(BaseModel):
    """条件检查结果"""

    satisfied: bool = Field(..., description="条件是否满足：true表示满足，false表示不满足")
    reason: str = Field(..., description="判断原因说明")
    confidence: str = Field(..., description="判断置信度：高/中/低")


# ===== Response API 模型（生产环境）=====


class DoubaoResponseModel(OpenAIResponses):
    """
    豆包 Response API 模型

    继承自 OpenAIResponses，启用 previous_response_id 缓存机制
    实现 50-90% 的 API 成本降低

    注意：豆包模型不支持 reasoning 参数，需要重写相关方法
    """

    def _using_reasoning_model(self) -> bool:
        """
        返回 True 以启用 previous_response_id 缓存

        注意：虽然返回 True（模拟推理模型），但会重写 _set_reasoning_request_param
        来禁用 reasoning 参数，因为豆包模型不支持
        """
        return True

    def _set_reasoning_request_param(self, base_params: Dict[str, Any]) -> Dict[str, Any]:
        """
        重写此方法，不添加 reasoning 参数

        豆包模型不支持 reasoning 参数，但我们需要 _using_reasoning_model()
        返回 True 来启用 previous_response_id 缓存

        因此这里直接返回原参数，不添加 reasoning 配置
        """
        return base_params


@dataclass
class StatefulAgent:
    """
    有状态的 Agent 包装器

    管理消息历史，使用固定 previous_response_id 实现缓存
    适用于豆包 Response API

    缓存策略：
    - 第一次请求：获取 response_id 并保存
    - 后续请求：固定使用第一次的 response_id，只缓存系统提示词
    - 不缓存用户输入和助手回复，避免成本累积
    """

    agent: Agent
    system_message: Optional[Message] = None
    messages: List[Message] = field(default_factory=list)
    _first_response_id: Optional[str] = field(default=None, init=False, repr=False)
    _cached_assistant_msg: Optional[Message] = field(default=None, init=False, repr=False)

    def __post_init__(self):
        """初始化后创建 system 消息"""
        if self.system_message is None:
            # 从 agent 的 instructions 和 additional_context 创建 system 消息
            instructions = self.agent.instructions or []
            additional_context = getattr(self.agent, 'additional_context', '')
            content = "\n".join(instructions)
            if additional_context:
                content += f"\n\n{additional_context}"
            self.system_message = Message(role="system", content=content)
            self.messages = [self.system_message]

    def _log_metrics(self, response_usage) -> None:
        """记录 API 指标和缓存信息"""
        logger.info(
            f"Metrics - input_tokens: {response_usage.input_tokens}, "
            f"output_tokens: {response_usage.output_tokens}, "
            f"total_tokens: {response_usage.total_tokens}"
        )

        cache_read = getattr(response_usage, 'cache_read_tokens', None) or 0
        cache_write = getattr(response_usage, 'cache_write_tokens', None) or 0
        if cache_read > 0:
            logger.info(f"缓存命中: {cache_read} tokens (节省成本!)")
        if cache_write > 0:
            logger.info(f"缓存写入: {cache_write} tokens")

    def _create_run_output(self, model_response) -> "RunOutput":
        """创建 RunOutput 对象并记录指标"""
        from agno.run.agent import RunOutput

        self._log_metrics(model_response.response_usage)

        output = RunOutput()
        output.content = model_response.content
        output.metrics = model_response.response_usage
        output.model_provider_data = model_response.provider_data
        return output

    def run(self, user_message: Optional[str] = None, images: Optional[List] = None, input: Optional[str] = None, **kwargs):
        """
        运行 Agent，使用固定 previous_response_id 实现缓存（同步版本）

        缓存策略：
        - 第一次请求：获取 response_id 并保存到 _first_response_id
        - 后续请求：使用 [system, cached_assistant_with_first_response_id, user]
        - 只缓存系统提示词，不缓存对话历史，避免成本累积

        Args:
            user_message: 用户消息（兼容旧代码）
            images: 图片列表（可选）
            input: 用户消息（兼容 Agno 的参数名）
            **kwargs: 其他参数传递给 agent.run()

        Returns:
            RunOutput: Agent 响应
        """
        # 支持 input 和 user_message 两种参数名
        message_content = input or user_message or ""

        # 第一次或后续请求的消息管理策略
        is_first_call = self._first_response_id is None

        if is_first_call:
            # 第一次请求：正常添加用户消息
            user_msg = Message(role="user", content=message_content)
            if images:
                user_msg.images = images
            self.messages.append(user_msg)
        else:
            # 后续请求：使用 [system, cached_assistant, user]
            # cached_assistant 包含固定的 _first_response_id
            user_msg = Message(role="user", content=message_content)
            if images:
                user_msg.images = images
            self.messages = [self.system_message, self._cached_assistant_msg, user_msg]

        # 创建 assistant 消息（用于接收响应）
        assistant_msg = Message(role="assistant", content="")

        # 调用底层模型的 invoke 方法
        model = self.agent.model
        model_response = model.invoke(
            messages=self.messages,
            assistant_message=assistant_msg,
            response_format=getattr(self.agent, 'response_format', None),
        )

        # 第一次请求：保存 response_id 供后续使用，并创建缓存的 assistant 消息
        if is_first_call:
            if model_response.provider_data and "response_id" in model_response.provider_data:
                self._first_response_id = model_response.provider_data["response_id"]
                logger.info(f"首次请求完成，保存 response_id: {self._first_response_id}")

                # 创建缓存的 assistant 消息，包含固定的 response_id
                self._cached_assistant_msg = Message(role="assistant", content="")
                self._cached_assistant_msg.provider_data = {"response_id": self._first_response_id}
            # 添加到历史
            self.messages.append(assistant_msg)

        # 更新消息内容
        assistant_msg.content = model_response.content
        if model_response.provider_data:
            assistant_msg.provider_data = model_response.provider_data

        return self._create_run_output(model_response)

    async def arun(self, input: Optional[str] = None, images: Optional[List[AgnoImage]] = None, **kwargs):
        """
        异步运行 Agent，使用固定 previous_response_id 实现缓存

        缓存策略：
        - 第一次请求：获取 response_id 并保存到 _first_response_id
        - 后续请求：使用 [system, cached_assistant_with_first_response_id, user]
        - 只缓存系统提示词，不缓存对话历史，避免成本累积

        Args:
            input: 用户消息（注意：参数名是 input 不是 user_message）
            images: 图片列表（可选）
            **kwargs: 其他参数

        Returns:
            RunOutput: Agent 响应
        """
        # 第一次或后续请求的消息管理策略
        is_first_call = self._first_response_id is None

        if is_first_call:
            # 第一次请求：正常添加用户消息
            user_msg = Message(role="user", content=input or "")
            if images:
                user_msg.images = images
            self.messages.append(user_msg)
        else:
            # 后续请求：使用 [system, cached_assistant, user]
            user_msg = Message(role="user", content=input or "")
            if images:
                user_msg.images = images
            self.messages = [self.system_message, self._cached_assistant_msg, user_msg]

        # 创建 assistant 消息
        assistant_msg = Message(role="assistant", content="")

        # 调用底层模型的方法
        model = self.agent.model
        model_response = await model.ainvoke(
            messages=self.messages,
            assistant_message=assistant_msg,
            response_format=getattr(self.agent, 'response_format', None),
        )

        # 第一次请求：保存 response_id 供后续使用
        if is_first_call:
            if model_response.provider_data and "response_id" in model_response.provider_data:
                self._first_response_id = model_response.provider_data["response_id"]
                logger.info(f"首次请求完成，保存 response_id: {self._first_response_id}")

                # 创建缓存的 assistant 消息，包含固定的 response_id
                self._cached_assistant_msg = Message(role="assistant", content="")
                self._cached_assistant_msg.provider_data = {"response_id": self._first_response_id}
            # 添加到历史
            self.messages.append(assistant_msg)

        # 更新消息内容
        assistant_msg.content = model_response.content
        if model_response.provider_data:
            assistant_msg.provider_data = model_response.provider_data

        return self._create_run_output(model_response)


# ===== Agent 配置数据类 =====


@dataclass
class AgentConfig:
    """Agent 配置

    Attributes:
        name: Agent 名称（唯一标识）
        instructions: 系统提示词列表
        additional_context: 额外上下文信息
        model_id: 使用的模型 ID（为 None 时使用默认模型）
        temperature: 模型温度参数
    """

    name: str
    instructions: list[str]
    additional_context: str = ""
    model_id: Optional[str] = None
    temperature: float = 0.6

    @property
    def system_prompt(self) -> str:
        """组合完整的 system prompt"""
        content = "\n".join(self.instructions)
        if self.additional_context:
            content += f"\n\n{self.additional_context}"
        return content


# ===== 提示词配置 =====

SCREEN_STATE_INSTRUCTIONS = [
    "你是一个汽车中控屏幕分析专家，你的任务是分析用户给定的屏幕图片中的所有可交互组件名称及类型",
    "1. 需要用中文描述屏幕中是什么页面，以及页面中的所有可交互的元素",
    "2. 需要返回元素的名称和类型(button, text, image, input, switch, slider)，如果是switch类型, 需要返回开关状态",
    "3. 提示：图片中的开关状态一般是左右滑块形状，开状态是蓝色(向右滑动)，关状态是灰色(向左滑动)",
    "4. 如果是黑屏或未知状态，请返回 'black' 或 'unknown' 表示屏幕状态",
    "5. 请基于截图内容进行判断。",
    "6. 返回的是json格式，不要有任何其他内容，不要有任何换行符",
]

SCREEN_STATE_ADDITIONAL_CONTEXT = """返回示例1: {"page_name": "全景影像设置页面", "elements": [["全景影像", "switch", "off"], ["大转角开启全景影像", "switch", "on"], ["主页图标", "button"]]},
返回示例2: {"page_name": "主页面", "elements": [["我的爱车卡片", "card"], ["高德导航卡片", "card"], ["语音专区卡片", "card"], ["蓝牙电话卡片", "card"], ["能源管理卡片", "card"], ["主页按钮图标", "button"], ["空调及座椅设置图标", "button"], ["车辆设置图标", "button"], ["高德导航图标", "button"], ["音乐图标", "button"], ["全景影像图标", "button"], ["应用列表图标", "button"]]},
返回示例3: {"page_name": "black/unknown", "elements": []}"""

# 错误屏幕检测提示词
ERROR_SCREEN_INSTRUCTIONS = [
    "你是一个汽车中控屏幕异常检测专家，你的任务是分析用户给定的图片是否是黑屏",
    "1. 如果是黑屏，请返回'black'；如果是正常屏幕，请返回'normal'；如果无法确定屏幕状态（例如图片模糊、无法识别等），请返回'unknown'",
    "2. 返回格式为: 'black' 或 'normal' 或 'unknown'",
    "3. 请基于截图内容进行判断。",
]

# 屏幕状态验证提示词
SCREEN_STATE_VERIFY_INSTRUCTIONS = [
    "你是一个汽车中控屏幕状态验证专家，用户会给的定一个图片和一个json格式的屏幕状态描述，你的任务是分析用户给定的图片所在的页面是不是描述中给定的page_name。",
    "1. 只需要验证是不是同一page_name, 不需要验证其他内容，比如不需要检查开关状态或者卡片数量，以json方式返回",
    "2. 返回格式为：{'success': true, 'message': '页面一致'} 或 {'success': false, 'message': '页面不一致，原因：xxx'}",
    "3. 请基于截图内容进行判断。",
]


BBOX_INSTRUCTIONS = [
    "你是一个汽车中控屏幕组件定位专家，任务是找到指定组件的边界框(bbox)坐标",
    "1. 必须只返回纯 JSON 格式，不要有任何其他内容，不要有 Markdown 标记，不要有解释文字",
    "2. 返回格式：{\"component_name\": \"组件名\", \"x1\": 左上x, \"y1\": 左上y, \"x2\": 右下x, \"y2\": 右下y}",
    "3. 坐标范围：x1, x2 在 0-1000 之间，y1, y2 在 0-1000 之间",
    "4. 如果未找到组件，component_name 返回 'unknown'，所有坐标返回 0",
    "5. 如果组件是开关（左右滑块），bbox只包含开关滑块部分，不包含文字",
    "6. 返回示例：{\"component_name\": \"主页按钮图标\", \"x1\": 200, \"y1\": 865, \"x2\": 221, \"y2\": 890}",
    "7. 请基于截图内容进行判断。",
    "8. 重要：只返回 JSON 字符串，不要包含```json```标记",
]

# 条件判断提示词
CONDITION_CHECK_INSTRUCTIONS = [
    "你是一个汽车中控屏幕状态判断专家，你的任务是分析用户给定的屏幕图片，判断是否满足用户指定的条件",
    "1. 用户会提供一个判断指令（如：判断是否泊出完成、检查转角开启全景影像开关是否打开等），你需要分析屏幕内容并给出判断结果",
    "2. 返回格式为：{\"satisfied\": true/false, \"reason\": \"判断原因说明\", \"confidence\": \"高/中/低\"}",
    "3. satisfied: 如果满足条件返回true，否则返回false",
    "4. reason: 详细说明判断依据，为什么满足或不满足条件",
    "5. confidence: 表示判断的置信度（高/中/低）",
    "6. 请基于截图内容进行判断。",
]

CONDITION_CHECK_ADDITIONAL_CONTEXT = """返回示例1: {"satisfied": true, "reason": "屏幕显示'泊出完成'提示信息，且周围环境显示车辆已完全驶出停车位", "confidence": "高"}
返回示例2: {"satisfied": true, "reason": "在全景影像设置页面中，'大转角开启全景影像'开关处于打开状态（蓝色滑块向右）", "confidence": "高"}
返回示例3: {"satisfied": false, "reason": "当前不在泊出界面，而是在主页面，无法判断泊出是否完成", "confidence": "高"}
返回示例4: {"satisfied": false, "reason": "全景影像设置页面中，'大转角开启全景影像'开关处于关闭状态（灰色滑块向左）", "confidence": "高"}
返回示例5: {"satisfied": false, "reason": "屏幕内容模糊无法识别，无法做出准确判断", "confidence": "低"}"""

# AI 测试简单模式 Agent 提示词
SIMPLE_AGENT_INSTRUCTIONS = [
    "1. 根据用户命令，确定下一步需要的操作",
    "2. 你需要根据用户命令选择合适的工具：",
    "   - 使用 press_component 点击屏幕上的组件，请基于截图内容判断组件位置，如果没有找到符合的组件，请返回'Completed'",
    "   - 使用 hard_brake 触发急踩刹车（可选的 duration 参数：持续时间，秒，范围1-10）",
    "   - 使用 soft_brake 触发缓踩刹车（可选的 duration 参数：持续时间，秒，范围1-10）",
    "   - 使用 turn_left_signal 打开左转向灯",
    "   - 使用 turn_right_signal 打开右转向灯",
    "   - 使用 wipers_on 开启雨刷器",
    "   - 使用 wait 等待指定秒数（必须的 duration 参数：等待时间，秒，范围1-60）",
    "   - 使用 check_condition 检查当前屏幕是否满足指定的判断条件（必须的 condition 参数：判断指令，例如'判断是否泊出完成'、'检查转角开启全景影像开关是否打开'等），返回格式：{'satisfied': bool, 'reason': str, 'confidence': str}",
    "3. 仅返回工具调用或者Completed,其他内容不要返回",
]


# ===== Agent 配置列表 =====
ALL_AGENT_CONFIGS = [
    # 基础屏幕分析 agents
    AgentConfig(
        name="screen_state_agent",
        instructions=SCREEN_STATE_INSTRUCTIONS,
        additional_context=SCREEN_STATE_ADDITIONAL_CONTEXT,
        model_id=MODEL_ID,
    ),
    AgentConfig(
        name="error_screen_agent",
        instructions=ERROR_SCREEN_INSTRUCTIONS,
        model_id=MODEL_ID,
    ),
    AgentConfig(
        name="screen_state_verify_agent",
        instructions=SCREEN_STATE_VERIFY_INSTRUCTIONS,
        model_id=MODEL_ID,
    ),
    AgentConfig(
        name="bbox_agent",
        instructions=BBOX_INSTRUCTIONS,
        model_id=MODEL_ID,
    ),
    AgentConfig(
        name="condition_check_agent",
        instructions=CONDITION_CHECK_INSTRUCTIONS,
        additional_context=CONDITION_CHECK_ADDITIONAL_CONTEXT,
        model_id=MODEL_ID,
    ),
]


# ===== 工厂类 =====


class ScreenAgentFactory:
    """Screen Agent 工厂类

    使用 Agno 框架创建和管理所有 Agent 实例
    """

    # 模型 ID 到 base URL 的映射
    _MODEL_URL_MAP: dict[str, str] = {}

    # Agent 名称到输出 schema 的映射
    _OUTPUT_SCHEMA_MAP: dict[str, type[BaseModel]] = {
        "bbox_agent": BBox,
        "condition_check_agent": ConditionEvaluation,
    }

    def __init__(self):
        self._configs: dict[str, AgentConfig] = {}
        self._agents: dict[str, Agent] = {}

        # 初始化模型 URL 映射（现在所有模型使用统一的配置）
        self._MODEL_URL_MAP = {
            MODEL_ID: MODEL_BASE_URL,
        }

        logger.info("初始化 ScreenAgentFactory (使用 Agno 框架)")

    def register_config(self, config: AgentConfig) -> None:
        """注册 Agent 配置

        Args:
            config: Agent 配置对象
        """
        self._configs[config.name] = config
        logger.debug(f"注册 Agent 配置: {config.name}")

    def _get_base_url(self, model_id: str) -> str:
        """根据模型 ID 获取对应的 base URL

        Args:
            model_id: 模型 ID

        Returns:
            对应的 base URL，默认返回 MODEL_BASE_URL
        """
        return self._MODEL_URL_MAP.get(model_id, MODEL_BASE_URL)

    def get_agent(self, name: str):
        """获取 Agent 实例

        Args:
            name: Agent 名称

        Returns:
            Agent 实例或 StatefulAgent 包装器

        Raises:
            ValueError: 当未找到对应的 Agent 配置时
        """
        if name in self._agents:
            return self._agents[name]

        config = self._configs.get(name)
        if not config:
            raise ValueError(f"未找到 Agent 配置: {name}")

        model_id = config.model_id or MODEL_ID
        base_url = self._get_base_url(model_id)

        # 根据 environment 选择模型类型
        is_prod = ENV == "prod"

        if is_prod:
            # 生产环境：使用豆包 Response API
            model = DoubaoResponseModel(
                id=model_id,
                base_url=base_url,
                api_key=MODEL_API_KEY,
                temperature=config.temperature,
                store=True,  # 启用存储以支持 previous_response_id
                extra_body={
                    "thinking": {"type": "disabled"},
                    "caching": {"type": "enabled"},
                }
            )
            logger.info(f"使用 Response API 模型: {name}")
        else:
            # 开发环境：使用标准 VLLM
            model = VLLM(
                id=model_id,
                base_url=base_url,
                api_key=MODEL_API_KEY,
                temperature=config.temperature,
                enable_thinking=False  # 关闭 thinking 功能，直接返回响应
            )
            logger.info(f"使用 VLLM 模型: {name}")

        kwargs = {
            "model": model,
            "instructions": config.instructions,
            "additional_context": config.additional_context,
            "telemetry": False,
        }

        # 注意：生产环境不使用 output_schema（与 caching 冲突）
        # 改为在 prompt 中要求 JSON 格式
        if not is_prod and name in self._OUTPUT_SCHEMA_MAP:
            kwargs["output_schema"] = self._OUTPUT_SCHEMA_MAP[name]

        agent = Agent(**kwargs)

        # 生产环境：使用 StatefulAgent 包装器
        if is_prod:
            wrapped_agent = StatefulAgent(agent=agent)
            self._agents[name] = wrapped_agent
            logger.info(f"创建 StatefulAgent: {name}, 模型: {model_id}")
        else:
            self._agents[name] = agent
            logger.info(f"创建 Agent: {name}, 模型: {model_id}")

        return self._agents[name]

    def get_model_id(self, name: str) -> str:
        """获取 Agent 使用的模型 ID

        Args:
            name: Agent 名称

        Returns:
            模型 ID 字符串
        """
        config = self._configs.get(name)
        return config.model_id if config and config.model_id else MODEL_ID


# ===== 全局工厂实例 =====
_factory: Optional[ScreenAgentFactory] = None


def get_agent_factory() -> ScreenAgentFactory:
    """获取全局 Agent 工厂实例（单例模式）

    Returns:
        ScreenAgentFactory 实例
    """
    global _factory
    if _factory is None:
        logger.info("创建 ScreenAgentFactory 单例")
        _factory = ScreenAgentFactory()

        for config in ALL_AGENT_CONFIGS:
            _factory.register_config(config)

    return _factory


# ===== 导出 Agent 实例（模块级别变量） =====
_factory = get_agent_factory()

screen_state_agent = _factory.get_agent("screen_state_agent")
error_screen_agent = _factory.get_agent("error_screen_agent")
screen_state_verify_agent = _factory.get_agent("screen_state_verify_agent")
bbox_agent = _factory.get_agent("bbox_agent")
condition_check_agent = _factory.get_agent("condition_check_agent")

logger.info("所有 Agent 初始化完成 (使用 Agno 框架)")
