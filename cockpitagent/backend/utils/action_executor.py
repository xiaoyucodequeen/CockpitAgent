"""共享的动作执行器模块

提供统一的机器人操作执行逻辑，支持：
- click: 点击操作
- swipe: 滑动操作
- wait: 等待操作
- brake: 刹车操作（串口命令）
- left_turn_signal: 左转向灯（串口命令）
- right_turn_signal: 右转向灯（串口命令）
- type: 文本输入
- check: 条件检查（仅记录）
- replan: 重新规划（仅记录）
"""
import asyncio
import json
import logging
import uuid
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


async def execute_action(
    action_type: str,
    args: dict,
    connection_manager,
    operation_manager,
    send_visualization: bool = False,
    session_id: Optional[str] = None,
    step_number: Optional[int] = None,
    progress_notifier = None
) -> Tuple[bool, Optional[str]]:
    """执行机器人操作

    Args:
        action_type: 操作类型（click, swipe, wait, brake, left_turn_signal, right_turn_signal, type, check, replan）
        args: 操作参数
        connection_manager: 连接管理器
        operation_manager: 操作管理器
        send_visualization: 是否发送前端可视化消息
        session_id: 会话 ID（用于进度通知）
        step_number: 步骤编号（用于进度通知）
        progress_notifier: 进度通知函数

    Returns:
        (success, error_message)
    """
    try:
        if action_type == "click":
            return await _execute_click(args, connection_manager, operation_manager, send_visualization)

        elif action_type == "swipe":
            return await _execute_swipe(args, connection_manager, operation_manager, send_visualization)

        elif action_type == "wait":
            return await _execute_wait(args)

        elif action_type == "brake":
            return await _execute_brake(args, connection_manager, operation_manager)

        elif action_type == "left_turn_signal":
            return await _execute_turn_signal("left", connection_manager, operation_manager)

        elif action_type == "right_turn_signal":
            return await _execute_turn_signal("right", connection_manager, operation_manager)

        elif action_type == "type":
            # type 操作需要特殊处理（在调用方实现）
            return False, "type 操作需要特殊处理，请使用 execute_type_action"

        elif action_type in ["check", "replan"]:
            # 条件检查和重新规划（记录但不执行）
            text = args.get("text", "")
            logger.info(f"记录: {action_type} - {text}")
            return True, None

        else:
            return False, f"未知动作类型: {action_type}"

    except Exception as e:
        logger.error(f"执行动作失败: {e}", exc_info=True)
        return False, str(e)


async def _execute_click(
    args: dict,
    connection_manager,
    operation_manager,
    send_visualization: bool
) -> Tuple[bool, Optional[str]]:
    """执行点击操作"""
    coordinate = args.get("coordinate")
    component = args.get("component")

    if not coordinate or not component:
        return False, "click 操作缺少 component 或 coordinate"

    # 坐标转换：1000×1000 -> 4000×3000（机械臂坐标系）
    x = int(coordinate[0] * 4)
    y = int(coordinate[1] * 3)

    logger.info(f"执行点击: {component} at ({x}, {y})")

    # 发送前端可视化消息
    if send_visualization:
        x_960 = int(coordinate[0] * 0.96)
        y_720 = int(coordinate[1] * 0.72)
        click_viz_message = {
            "type": "operation_click",
            "data": {
                "x_960": x_960,
                "y_720": y_720,
                "component": component
            }
        }
        await connection_manager.broadcast(json.dumps(click_viz_message))

    # 创建操作 ID
    operation_id = str(uuid.uuid4())
    operation_manager.create_operation(operation_id)

    # 向 agent 广播点击命令
    message = f"CLICK:{x},{y}:{operation_id}"
    success = await connection_manager.broadcast_to_agents(message)

    if not success:
        return False, "没有可用的 agent 连接"

    # 等待操作完成
    result = await operation_manager.wait_for_operation(operation_id)
    return result["success"], None if result["success"] else result.get("message", "点击操作失败")


async def _execute_swipe(
    args: dict,
    connection_manager,
    operation_manager,
    send_visualization: bool
) -> Tuple[bool, Optional[str]]:
    """执行滑动操作"""
    coordinate = args.get("coordinate", [500, 500])
    direction = args.get("direction", "down")

    x = int(coordinate[0] * 4)
    y = int(coordinate[1] * 3)

    logger.info(f"执行滑动: 从 ({x}, {y}) 向 {direction}")

    # 发送前端可视化消息
    if send_visualization:
        start_x_960 = int(coordinate[0] * 0.96)
        start_y_720 = int(coordinate[1] * 0.72)

        # 计算滑动终点（前端显示用）
        swipe_distance = 200  # 滑动距离（像素）
        direction_offsets = {
            "up": (0, -swipe_distance),
            "down": (0, swipe_distance),
            "left": (-swipe_distance, 0),
            "right": (swipe_distance, 0)
        }
        offset_x, offset_y = direction_offsets.get(direction, (0, swipe_distance))
        end_x_960 = start_x_960 + offset_x
        end_y_720 = start_y_720 + offset_y

        swipe_viz_message = {
            "type": "operation_swipe",
            "data": {
                "start_x_960": start_x_960,
                "start_y_720": start_y_720,
                "end_x_960": end_x_960,
                "end_y_720": end_y_720,
                "direction": direction
            }
        }
        await connection_manager.broadcast(json.dumps(swipe_viz_message))

    # 创建操作 ID
    operation_id = str(uuid.uuid4())
    operation_manager.create_operation(operation_id)

    # 向 agent 广播滑动命令
    message = f"SWIPE_DIRECTION:{x},{y},{direction}:{operation_id}"
    success = await connection_manager.broadcast_to_agents(message)

    if not success:
        return False, "没有可用的 agent 连接"

    # 等待操作完成
    result = await operation_manager.wait_for_operation(operation_id)
    return result["success"], None if result["success"] else result.get("message", "滑动操作失败")


async def _execute_wait(args: dict) -> Tuple[bool, Optional[str]]:
    """执行等待操作"""
    duration = args.get("time", 1.0)
    logger.info(f"等待 {duration} 秒")
    await asyncio.sleep(duration)
    return True, None


async def _execute_brake(
    args: dict,
    connection_manager,
    operation_manager
) -> Tuple[bool, Optional[str]]:
    """执行刹车操作（串口命令）"""
    brake_type = args.get("brake_type", "hard")

    if brake_type not in ["hard", "soft"]:
        return False, f"无效的刹车类型: {brake_type}"

    # 映射到串口命令
    brake_command = "BOTTOM_MOTOR_HARD_BRAKE" if brake_type == "hard" else "BOTTOM_MOTOR_SOFT_BRAKE"

    logger.info(f"执行刹车: {brake_type} ({brake_command})")

    # 创建操作 ID
    operation_id = str(uuid.uuid4())
    operation_manager.create_operation(operation_id)

    # 向 agent 广播串口命令
    message = f"SERIAL_COMMAND:{brake_command}:{operation_id}"
    success = await connection_manager.broadcast_to_agents(message)

    if not success:
        return False, "没有可用的 agent 连接"

    # 等待操作完成
    result = await operation_manager.wait_for_operation(operation_id, timeout=10.0)
    return result["success"], None if result["success"] else result.get("message", "刹车操作失败")


async def _execute_turn_signal(
    direction: str,
    connection_manager,
    operation_manager
) -> Tuple[bool, Optional[str]]:
    """执行转向灯操作（串口命令）

    Args:
        direction: "left" 或 "right"
        connection_manager: 连接管理器
        operation_manager: 操作管理器
    """
    if direction == "left":
        command = "LEFT_MOTOR_LEVER_LEFT_LIGHT_ON"
        logger.info("执行: 打开左转向灯")
    else:
        command = "LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON"
        logger.info("执行: 打开右转向灯")

    # 创建操作 ID
    operation_id = str(uuid.uuid4())
    operation_manager.create_operation(operation_id)

    # 向 agent 广播串口命令
    message = f"SERIAL_COMMAND:{command}:{operation_id}"
    success = await connection_manager.broadcast_to_agents(message)

    if not success:
        return False, "没有可用的 agent 连接"

    # 等待操作完成
    result = await operation_manager.wait_for_operation(operation_id, timeout=10.0)
    direction_cn = "左" if direction == "left" else "右"
    return result["success"], None if result["success"] else result.get("message", f"{direction_cn}转向灯操作失败")
