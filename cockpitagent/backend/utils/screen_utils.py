"""屏幕相关工具函数"""
import json
import logging
import re
import time
from typing import Literal, Optional, Tuple

from agno.media import Image
from database import get_db
from database.models.screen_bbox import ScreenBbox
from managers.connection_manager import ConnectionManager
from rich.pretty import pprint
from sqlalchemy import select

logger = logging.getLogger(__name__)


# ===== 响应解析共享函数 =====


async def parse_structured_response(
    response,
    schema_class,
    agent_name: str = "agent"
):
    """
    从 Agent 响应中解析结构化对象（支持多种格式）

    支持三种格式：
    1. 结构化对象（开发环境，output_schema 生效）
    2. JSON 字符串（生产环境）
    3. 自然语言文本（需要正则提取，仅限 bbox）

    Args:
        response: agent.run() 或 arun() 的返回值
        schema_class: Pydantic 模型类（如 BBox, ConditionEvaluation）
        agent_name: Agent 名称（用于日志）

    Returns:
        解析后的对象，解析失败返回 None
    """
    if response is None or response.content is None:
        logger.error(f"{agent_name} 返回 None")
        return None

    # 情况1: 直接返回结构化对象（开发环境）
    if not isinstance(response.content, str):
        return response.content

    # 情况2: 返回 JSON 字符串（生产环境）
    content_str = response.content
    try:
        # 尝试直接解析 JSON
        obj_dict = json.loads(content_str)
        obj = schema_class(**obj_dict)
        logger.info(f"✅ {agent_name} JSON 解析成功: {obj_dict}")
        return obj
    except json.JSONDecodeError as e:
        # 情况3: 返回自然语言文本
        logger.warning(f"⚠️ {agent_name} JSON 解析失败: {e}, 内容: {content_str[:200]}")

        # 对于 bbox，尝试正则提取
        if schema_class.__name__ == "BBox":
            patterns = [
                r'<bbox>\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*</bbox>',
                r'bbox[：:]\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)',
                r'(\d+)\s+(\d+)\s+(\d+)\s+(\d+)',
            ]

            for pattern in patterns:
                match = re.search(pattern, content_str)
                if match:
                    from agents.screen_agents import BBox
                    x1, y1, x2, y2 = map(int, match.groups())
                    # 从 content 中提取组件名称（假设在参数中传递）
                    bbox = BBox(
                        component_name="unknown",
                        x1=x1, y1=y1, x2=x2, y2=y2
                    )
                    logger.info(f"✅ 使用正则表达式提取 bbox 成功: {bbox.model_dump()}")
                    return bbox

        logger.error(f"❌ 无法从文本中解析 {schema_class.__name__}: {content_str[:200]}")
        return None


async def parse_bbox_from_response(
    bbox_response,
    component_name: str
) -> Optional["BBox"]:
    """
    从 bbox_agent 的响应中解析 BBox 对象

    支持三种格式：
    1. BBox 对象（开发环境，output_schema 生效）
    2. JSON 字符串（生产环境）
    3. 自然语言文本（需要正则提取）

    Args:
        bbox_response: bbox_agent.run() 或 arun() 的返回值
        component_name: 组件名称

    Returns:
        BBox 对象，解析失败返回 None
    """
    from agents.screen_agents import BBox

    # 使用通用解析函数
    bbox = await parse_structured_response(
        bbox_response,
        BBox,
        agent_name="bbox_agent"
    )

    # 如果解析成功且 component_name 需要更新（对于正则提取的情况）
    if bbox and bbox.component_name == "unknown" and component_name:
        bbox.component_name = component_name

    return bbox


async def get_screen_bounds() -> Optional[Tuple[int, int, int, int]]:
    """从数据库获取屏幕边界框（4000×3000 坐标系）

    Returns:
        (x, y, width, height) 或 None（如果数据库中没有记录）
    """
    try:
        async with get_db() as db:
            result = await db.execute(
                select(ScreenBbox)
                .order_by(ScreenBbox.created_at.desc())
                .limit(1)
            )
            screen_bbox = result.scalar_one_or_none()

            if screen_bbox:
                return (
                    screen_bbox.x_4000,
                    screen_bbox.y_3000,
                    screen_bbox.width_4000,
                    screen_bbox.height_3000
                )
            return None
    except Exception as e:
        logger.error(f"获取屏幕边界框失败: {e}")
        return None


def is_point_in_screen_bounds(
    x: int,
    y: int,
    screen_x: int,
    screen_y: int,
    screen_width: int,
    screen_height: int
) -> bool:
    """检查点是否在屏幕边界框内

    Args:
        x: 点的 x 坐标
        y: 点的 y 坐标
        screen_x: 屏幕 x 坐标
        screen_y: 屏幕 y 坐标
        screen_width: 屏幕宽度
        screen_height: 屏幕高度

    Returns:
        bool: 是否在屏幕范围内
    """
    x_min = screen_x
    x_max = screen_x + screen_width
    y_min = screen_y
    y_max = screen_y + screen_height

    return x_min <= x <= x_max and y_min <= y <= y_max


async def _click_component_by_bbox(
    manager: ConnectionManager,
    component: str,
    bbox_message: dict,
    click_x: int,
    click_y: int,
    operation_id: Optional[str] = None,
    show_bbox_duration: float = 0.0
) -> bool:
    """根据 bbox 信息点击组件的核心逻辑

    Args:
        manager: 连接管理器
        component: 组件名称
        bbox_message: bbox 显示消息（已包含坐标转换）
        click_x: 点击位置 x 坐标（4000×3000 坐标系）
        click_y: 点击位置 y 坐标（4000×3000 坐标系）
        operation_id: 操作 ID（可选）
        show_bbox_duration: bbox 显示时长（秒），0 表示立即隐藏

    Returns:
        bool: 是否成功
    """
    try:
        # 广播 bbox 给前端显示
        await manager.broadcast(json.dumps(bbox_message))

        # 执行点击操作
        if operation_id:
            logger.info(f"通过操作ID点击组件 {component}，操作ID: {operation_id}")
            message = f"CLICK:{click_x},{click_y}:{operation_id}"
            await manager.broadcast_to_agents(message)
        else:
            logger.info(f"点击组件 {component}，无操作ID")
            await manager.broadcast(f"CLICK:{click_x},{click_y}")

        # 处理 bbox 隐藏逻辑
        if show_bbox_duration > 0:
            import asyncio
            await asyncio.sleep(show_bbox_duration)

        # 隐藏 bbox
        hide_bbox_message = {"type": "hide_bbox"}
        await manager.broadcast(json.dumps(hide_bbox_message))

        return True
    except Exception as e:
        logger.error(f"点击组件 {component} 失败: {e}")
        return False


# 延迟导入 helper 函数
def _get_agents():
    """延迟导入 agents 以避免循环导入"""
    from agents.screen_agents import error_screen_agent, screen_state_agent
    return {
        'screen_state_agent': screen_state_agent,
        'error_screen_agent': error_screen_agent,
    }


async def identify_screen(image_bytes: bytes) -> str | None:
    """识别屏幕"""
    # 延迟导入 agent
    agents = _get_agents()
    screen_state_agent = agents['screen_state_agent']

    # 使用 output_schema 时，直接获取结构化响应
    response = screen_state_agent.run(
        "给出这个图片中的屏幕元素名称及类型，如果是开关类型, 需要返回开关状态，用json格式返回",
        images=[Image(content=image_bytes)],
        detail="high",
        stream=False,
    )
    return response.content if response and response.content else ""


async def click_component(
    manager: ConnectionManager,
    component: str,
    image_bytes: bytes,
    operation_id: Optional[str] = None
) -> bool:
    """点击组件（使用 bbox 中心点）

    Args:
        manager: 连接管理器
        component: 组件名称
        image_bytes: 图像字节数据
        operation_id: 操作 ID（可选）

    Returns:
        bool: 是否成功
    """
    logger.info(f"点击组件: {component}")

    try:
        from agents.screen_agents import bbox_agent

        bbox_response = bbox_agent.run(
            input=f"给出'{component}'组件的边界框坐标",
            images=[Image(content=image_bytes)]
        )

        # 使用共享的 bbox 解析函数
        bbox = await parse_bbox_from_response(bbox_response, component)
        if not bbox:
            return False

        # 转换为 4000×3000 坐标系
        x1_4000 = float(bbox.x1) * 4
        y1_3000 = float(bbox.y1) * 3
        x2_4000 = float(bbox.x2) * 4
        y2_3000 = float(bbox.y2) * 3

        # 计算中心点（4000×3000坐标系）
        center_x_4000 = int((x1_4000 + x2_4000) / 2)
        center_y_3000 = int((y1_3000 + y2_3000) / 2)

        logger.info(f"识别到的组件: {component}, bbox: {bbox.model_dump()}, 中心点: ({center_x_4000}, {center_y_3000})")

        # ===== 安全检查：验证点击位置是否在屏幕范围内 =====
        screen_bounds = await get_screen_bounds()
        if screen_bounds:
            screen_x, screen_y, screen_width, screen_height = screen_bounds
            if not is_point_in_screen_bounds(center_x_4000, center_y_3000, screen_x, screen_y, screen_width, screen_height):
                logger.error(
                    f"组件 '{component}' 的点击位置 ({center_x_4000}, {center_y_3000}) 超出屏幕范围 "
                    f"[{screen_x}, {screen_y}, {screen_x + screen_width}, {screen_y + screen_height}]"
                )
                return False
            logger.info(f"点击位置安全检查通过: ({center_x_4000}, {center_y_3000})")
        else:
            logger.warning("数据库中没有屏幕边界框配置，跳过安全检查")

        # 构建 bbox 消息
        bbox_message = {
            "type": "show_bbox",
            "data": {
                "component_name": component,
                "bbox": {
                    "x1": bbox.x1 * 4,
                    "y1": bbox.y1 * 3,
                    "x2": bbox.x2 * 4,
                    "y2": bbox.y2 * 3,
                    "source": "ai"
                }
            }
        }

        # 使用共享的核心逻辑（点击中心点，延迟 3 秒隐藏）
        return await _click_component_by_bbox(
            manager=manager,
            component=component,
            bbox_message=bbox_message,
            click_x=center_x_4000,
            click_y=center_y_3000,
            operation_id=operation_id,
            show_bbox_duration=3.0
        )
    except Exception as e:
        logger.warning(f"点击组件失败: {e}")
        return False


async def error_screen_detection(
    image_bytes: bytes
) -> Literal["black", "unknown", "normal"] | None:
    """检测屏幕是否为黑屏或未知状态，如果不是，请返回'normal'，否则返回'black'或'unknown'"""

    # 延迟导入 agent
    agents = _get_agents()
    error_screen_agent = agents['error_screen_agent']

    response = error_screen_agent.run(
        "检测屏幕是否为黑屏或者未知状态，如果不是，请返回'normal'，否则返回'black'或'unknown'",
        images=[Image(content=image_bytes)],
        detail="high",
        stream=False,
    )
    if not response:
        logger.error("检测屏幕状态失败：响应为空")
        return "unknown"

    result = response.content if response.content else None
    pprint(result)
    if result == "black" or result == "unknown":
        return result
    else:
        return "normal"
