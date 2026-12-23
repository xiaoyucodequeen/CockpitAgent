"""AI测试工具集 - 共享的工具函数

这些工具被 ai_test.py 和 executable_workflow_executor.py 共享使用
"""
import base64
import json
import logging
import re
import uuid
from typing import Annotated, Optional, Tuple

from agno.media import Image
from agno.tools.decorator import tool
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from utils.roi_utils import get_frame_with_bbox_roi, map_roi_coordinate_to_original

logger = logging.getLogger(__name__)


# 全局 ROI 信息（用于坐标映射）
_current_roi_info: Optional[dict] = None


async def _show_and_hide_bbox(
    component_name: str,
    bbox_message: dict,
    duration: float = 0.0
) -> bool:
    """显示和隐藏 bbox 的辅助函数

    Args:
        component_name: 组件名称
        bbox_message: bbox 显示消息
        duration: 显示时长（秒），0 表示立即隐藏

    Returns:
        bool: 是否成功
    """
    global _connection_manager

    if _connection_manager is None:
        return False

    try:
        # 显示 bbox
        await _connection_manager.broadcast(json.dumps(bbox_message))

        if duration > 0:
            import asyncio
            await asyncio.sleep(duration)

        # 隐藏 bbox
        hide_bbox_message = {"type": "hide_bbox"}
        await _connection_manager.broadcast(json.dumps(hide_bbox_message))
        return True
    except Exception as e:
        logger.warning(f"显示/隐藏 bbox 失败: {e}")
        return False


# ============================================================================
# 工具管理器（依赖注入）
# ============================================================================

# 全局管理器实例（将在外部注入）
_connection_manager: Optional[ConnectionManager] = None
_operation_manager: Optional[OperationManager] = None


def set_ai_test_tools_managers(
    connection_manager: ConnectionManager,
    operation_manager: OperationManager
):
    """设置管理器实例

    Args:
        connection_manager: 连接管理器
        operation_manager: 操作管理器
    """
    global _connection_manager, _operation_manager
    _connection_manager = connection_manager
    _operation_manager = operation_manager
    logger.info("AI测试工具管理器已设置")


def get_frame_from_websocket() -> Optional[bytes]:
    """从WebSocket获取最新帧数据（带ROI裁剪）

    Returns:
        bytes: ROI 区域图像字节数据，如果失败返回None
    """
    global _current_roi_info, _connection_manager

    if _connection_manager is None or _connection_manager.latest_frame is None:
        return None

    import asyncio

    try:
        # 运行异步函数获取 ROI
        loop = asyncio.get_event_loop()
        roi_bytes, roi_info = loop.run_until_complete(
            get_frame_with_bbox_roi(_connection_manager.latest_frame)
        )

        _current_roi_info = roi_info

        if roi_bytes:
            if roi_info:
                logger.info(f"ROI 裁剪成功，使用数据库配置区域")
            else:
                logger.warning("ROI 裁剪未配置，使用原始图像")
            return roi_bytes
        else:
            # 失败时返回原始帧
            from utils.websocket_utils import get_frame_from_websocket as get_raw_frame
            _current_roi_info = None
            return get_raw_frame(_connection_manager.latest_frame)

    except Exception as e:
        logger.error(f"获取 ROI 帧失败: {e}")
        from utils.websocket_utils import get_frame_from_websocket as get_raw_frame
        _current_roi_info = None
        return get_raw_frame(_connection_manager.latest_frame)


# ============================================================================
# 工具定义（使用 @tool 装饰器）
# ============================================================================

async def _press_component_impl(component_name: str) -> bool:
    """点击组件的实际实现（供外部直接调用）

    Args:
        component_name: 组件名称

    Returns:
        bool: 如果成功返回True，否则返回False
    """
    global _connection_manager, _operation_manager, _current_roi_info

    if _operation_manager is None:
        logger.error("OperationManager未初始化")
        return False

    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    # 获取最新帧
    image_bytes = get_frame_from_websocket()
    if image_bytes is None:
        logger.error("无法获取摄像头帧")
        return False

    try:
        # 动态导入 bbox_agent（避免循环导入）
        from agents.screen_agents import bbox_agent

        # 调用 bbox_agent 识别组件
        bbox_response = await bbox_agent.arun(
            input=component_name,
            images=[Image(content=image_bytes)]
        )

        # 使用共享的 bbox 解析函数
        from utils.screen_utils import parse_bbox_from_response
        bbox = await parse_bbox_from_response(bbox_response, component_name)
        if not bbox:
            return False

        # 检查组件是否识别成功
        if bbox.component_name == 'unknown':
            logger.error(f"无法识别组件: {component_name}")
            return False

        # 计算1000×1000坐标系的中心点
        center_x_1000 = (float(bbox.x1) + float(bbox.x2)) / 2
        center_y_1000 = (float(bbox.y1) + float(bbox.y2)) / 2

        # 转换为960×720坐标系（前端显示用）
        center_x_960 = int(center_x_1000 * 0.96)
        center_y_720 = int(center_y_1000 * 0.72)

        logger.info(f"识别到的组件: {component_name}, bbox: {bbox.model_dump()}, 中心点1000坐标系: ({center_x_1000}, {center_y_1000}), 960×720坐标系: ({center_x_960}, {center_y_720})")

        # 发送操作可视化消息
        click_viz_message = {
            "type": "operation_click",
            "data": {
                "x_960": center_x_960,
                "y_720": center_y_720,
                "component": component_name
            }
        }
        await _connection_manager.broadcast(json.dumps(click_viz_message))

        # ===== 坐标转换 =====
        # AI 返回的是 1000x1000 坐标系（相对于 ROI 图像）
        # 需要转换为 4000x3000 坐标系（机器人坐标）

        if _current_roi_info:
            # 使用 ROI 映射工具
            x1_4000, y1_3000 = map_roi_coordinate_to_original(
                int(float(bbox.x1) * _current_roi_info["roi_size"][0] / 1000),
                int(float(bbox.y1) * _current_roi_info["roi_size"][1] / 1000),
                _current_roi_info,
                target_4000_3000=True
            )
            x2_4000, y2_3000 = map_roi_coordinate_to_original(
                int(float(bbox.x2) * _current_roi_info["roi_size"][0] / 1000),
                int(float(bbox.y2) * _current_roi_info["roi_size"][1] / 1000),
                _current_roi_info,
                target_4000_3000=True
            )
            logger.info(f"ROI 坐标映射: ROI尺寸={_current_roi_info['roi_size']}, bbox=({_current_roi_info.get('bbox_frame')})")
        else:
            # 无 ROI，直接使用 1000x1000 -> 4000x3000 转换
            x1_4000 = float(bbox.x1) * 4
            y1_3000 = float(bbox.y1) * 3
            x2_4000 = float(bbox.x2) * 4
            y2_3000 = float(bbox.y2) * 3

        # 计算中心点（4000×3000坐标系）
        center_x_4000 = (x1_4000 + x2_4000) / 2
        center_y_3000 = (y1_3000 + y2_3000) / 2

        # ===== 安全检查：验证点击位置是否在屏幕范围内 =====
        from utils.screen_utils import (get_screen_bounds,
                                        is_point_in_screen_bounds)

        screen_bounds = await get_screen_bounds()
        if screen_bounds:
            screen_x, screen_y, screen_width, screen_height = screen_bounds
            if not is_point_in_screen_bounds(int(center_x_4000), int(center_y_3000), screen_x, screen_y, screen_width, screen_height):
                logger.error(
                    f"组件 '{component_name}' 的点击位置 ({center_x_4000}, {center_y_3000}) 超出屏幕范围 "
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
                "component_name": bbox.component_name,
                "bbox": {
                    "x1": x1_4000,
                    "y1": y1_3000,
                    "x2": x2_4000,
                    "y2": y2_3000,
                    "source": "ai_recognition"
                }
            }
        }

        # 显示 bbox
        await _show_and_hide_bbox(component_name, bbox_message, duration=0.0)

        # 执行点击操作
        operation_id = str(uuid.uuid4())
        _operation_manager.create_operation(operation_id)

        message = f"CLICK:{int(center_x_4000)},{int(center_y_3000)}:{operation_id}"
        success = await _connection_manager.broadcast_to_agents(message)
        logger.info(f"已向 agent 广播点击操作: {message}")

        if not success:
            logger.error("没有可用的agent连接")
            return False

        # 等待操作完成
        result = await _operation_manager.wait_for_operation(operation_id)

        # 隐藏bbox
        await _show_and_hide_bbox(component_name, {}, duration=0.0)

        return result

    except Exception as e:
        logger.error(f"点击组件时出错: {e}", exc_info=True)

        # 失败时也要隐藏bbox
        await _show_and_hide_bbox(component_name, {}, duration=0.0)

        return False


@tool(description="点击组件", instructions="根据组件名称点击组件", stop_after_tool_call=True)
async def press_component(component_name: str) -> bool:
    """点击组件（Agno Tool 包装器）"""
    return await _press_component_impl(component_name)


@tool(description="等待指定秒数", instructions="等待N秒后继续执行，用于在操作之间添加延迟", stop_after_tool_call=True)
async def wait(duration: Annotated[int, "等待的秒数，必须大于0"] = 1) -> bool:
    """等待指定秒数

    Args:
        duration: 等待的秒数，必须大于0

    Returns:
        bool: 如果成功返回True
    """
    import asyncio

    if duration <= 0:
        logger.warning(f"等待时间必须大于0，当前值: {duration}")
        return False

    logger.info(f"等待 {duration} 秒...")
    await asyncio.sleep(duration)
    logger.info(f"等待 {duration} 秒完成")
    return True


@tool(description="急踩刹车", instructions="控制车辆进行一次急踩刹车动作，可以指定持续时间（秒）", stop_after_tool_call=True)
async def hard_brake(duration: Optional[int] = None) -> bool:
    """
    急踩刹车（通过串口命令）

    Args:
        duration: 持续时间（秒），范围1-10，默认为None

    Returns:
        bool: 如果成功返回True
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    # 验证持续时间参数
    if duration is not None:
        if not (1 <= duration <= 10):
            logger.error(f"持续时间超出范围(1-10): {duration}")
            return False
        command = f"HARD_BRAKE:{duration}"
    else:
        command = "HARD_BRAKE"

    logger.info(f"发送急踩刹车命令: {command}")
    await _connection_manager.broadcast_to_agents(command)
    return True


@tool(description="缓踩刹车", instructions="控制车辆进行一次缓踩刹车动作，可以指定持续时间（秒）", stop_after_tool_call=True)
async def soft_brake(duration: Optional[int] = None) -> bool:
    """
    缓踩刹车（通过串口命令）

    Args:
        duration: 持续时间（秒），范围1-10，默认为None

    Returns:
        bool: 如果成功返回True
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    # 验证持续时间参数
    if duration is not None:
        if not (1 <= duration <= 10):
            logger.error(f"持续时间超出范围(1-10): {duration}")
            return False
        command = f"SOFT_BRAKE:{duration}"
    else:
        command = "SOFT_BRAKE"

    logger.info(f"发送缓踩刹车命令: {command}")
    await _connection_manager.broadcast_to_agents(command)
    return True


@tool(description="打左转向灯", instructions="开启左转向灯", stop_after_tool_call=True)
async def turn_left_signal() -> bool:
    """打开左转向灯

    Returns:
        bool: 如果成功返回True
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    logger.info("发送打开左转向灯命令")
    await _connection_manager.broadcast_to_agents("TURN_LEFT_SIGNAL")
    return True


@tool(description="打右转向灯", instructions="开启右转向灯", stop_after_tool_call=True)
async def turn_right_signal() -> bool:
    """打开右转向灯

    Returns:
        bool: 如果成功返回True
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    logger.info("发送打开右转向灯命令")
    await _connection_manager.broadcast_to_agents("TURN_RIGHT_SIGNAL")
    return True


@tool(description="开启雨刷器", instructions="开启车辆雨刷器", stop_after_tool_call=True)
async def wipers_on() -> bool:
    """开启雨刷器

    Returns:
        bool: 如果成功返回True
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return False

    logger.info("发送开启雨刷器命令")
    await _connection_manager.broadcast_to_agents("WIPERS_ON")
    return True


@tool(description="检查条件", instructions="检查当前屏幕是否满足指定的判断条件", stop_after_tool_call=True)
async def check_condition(condition: str) -> dict:
    """
    检查当前屏幕是否满足指定的判断条件

    Args:
        condition: 判断指令，例如"判断是否泊出完成"、"检查转角开启全景影像开关是否打开"等

    Returns:
        dict: {'satisfied': bool, 'reason': str, 'confidence': str}
    """
    if _connection_manager is None:
        logger.error("ConnectionManager未初始化")
        return {
            'satisfied': False,
            'reason': 'ConnectionManager未初始化',
            'confidence': '低'
        }

    # 获取最新帧
    image_bytes = get_frame_from_websocket()
    if image_bytes is None:
        logger.error("无法获取摄像头画面")
        return {
            'satisfied': False,
            'reason': '无法获取摄像头画面',
            'confidence': '低'
        }

    try:
        # 动态导入 condition_check_agent
        from agents.screen_agents import ConditionEvaluation, condition_check_agent

        # 调用 condition_check_agent 分析屏幕状态
        check_response = await condition_check_agent.arun(
            input="你需要判断当前屏幕是否满足用户指令：" + condition,
            images=[Image(content=image_bytes)]
        )

        if check_response is None or check_response.content is None:
            logger.error("condition_check_agent 返回 None")
            return {
                'satisfied': False,
                'reason': '视觉模型返回空结果',
                'confidence': '低'
            }

        # 使用通用的响应解析函数
        from utils.screen_utils import parse_structured_response
        result = await parse_structured_response(
            check_response,
            ConditionEvaluation,
            agent_name="condition_check_agent"
        )

        if not result:
            return {
                'satisfied': False,
                'reason': '视觉模型解析失败',
                'confidence': '低'
            }

        logger.info(f"条件检查完成: {condition} -> 满足: {result.satisfied}, 原因: {result.reason}, 置信度: {result.confidence}")

        return {
            'satisfied': result.satisfied,
            'reason': result.reason,
            'confidence': result.confidence
        }

    except Exception as e:
        logger.error(f"执行条件检查时出错: {e}", exc_info=True)
        return {
            'satisfied': False,
            'reason': f'执行出错: {str(e)}',
            'confidence': '低'
        }


# 导出所有工具
ALL_AI_TEST_TOOLS = [
    press_component,
    wait,
    hard_brake,
    soft_brake,
    turn_left_signal,
    turn_right_signal,
    wipers_on,
    check_condition,
]
