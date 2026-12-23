"""操作相关路由"""
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from models.schemas import (
    ClickRequest,
    DoubleClickRequest,
    SwipeRequest,
    ClickMultiRequest,
    ClickComponentRequest,
    SerialCommandRequest,
    OperationResponse,
)
from utils.screen_utils import click_component

router = APIRouter(prefix="/api", tags=["operations"])

# 全局管理器实例（将在main.py中注入）
manager: ConnectionManager = None  # type: ignore
operation_manager: OperationManager = None  # type: ignore

# 额外的管理器（将在main.py中注入）
pressure_test_manager = None  # type: ignore
random_test_manager = None  # type: ignore
teaching_task_manager = None  # type: ignore
todo_list_manager = None  # type: ignore


class RunningTasksResponse(BaseModel):
    """运行中任务响应"""
    has_running_tasks: bool
    tasks: list[dict]
    message: str


def set_managers(mgr: ConnectionManager, op_mgr: OperationManager):
    """设置管理器实例"""
    global manager, operation_manager
    manager = mgr
    operation_manager = op_mgr


def set_additional_managers(
    pressure_mgr,
    random_mgr,
    teaching_mgr,
    todo_mgr
):
    """设置额外的管理器实例"""
    global pressure_test_manager, random_test_manager
    global teaching_task_manager, todo_list_manager
    pressure_test_manager = pressure_mgr
    random_test_manager = random_mgr
    teaching_task_manager = teaching_mgr
    todo_list_manager = todo_mgr


@router.post("/click", response_model=OperationResponse)
async def api_click(request: ClickRequest):
    """点击操作API"""
    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    # 创建操作等待事件
    operation_manager.create_operation(operation_id)

    # 向agent广播点击指令
    message = f"CLICK:{request.x},{request.y}:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    # 等待操作完成
    result = await operation_manager.wait_for_operation(operation_id)
    duration = int((datetime.now() - start_time).total_seconds() * 1000)

    return OperationResponse(
        success=result["success"],
        message=result["message"],
        operation_id=operation_id,
        duration_ms=duration
    )


@router.post("/double_click", response_model=OperationResponse)
async def api_double_click(request: DoubleClickRequest):
    """双击操作API"""
    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    operation_manager.create_operation(operation_id)

    message = f"DOUBLE_CLICK:{request.x},{request.y}:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    result = await operation_manager.wait_for_operation(operation_id)
    duration = int((datetime.now() - start_time).total_seconds() * 1000)

    return OperationResponse(
        success=result["success"],
        message=result["message"],
        operation_id=operation_id,
        duration_ms=duration
    )


@router.post("/swipe", response_model=OperationResponse)
async def api_swipe(request: SwipeRequest):
    """滑动操作API"""
    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    operation_manager.create_operation(operation_id)

    message = f"SWIPE:{request.x1},{request.y1},{request.x2},{request.y2}:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    result = await operation_manager.wait_for_operation(operation_id)
    duration = int((datetime.now() - start_time).total_seconds() * 1000)

    return OperationResponse(
        success=result["success"],
        message=result["message"],
        operation_id=operation_id,
        duration_ms=duration
    )


@router.post("/click_multi", response_model=OperationResponse)
async def api_click_multi(request: ClickMultiRequest):
    """批量点击操作API"""
    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    operation_manager.create_operation(operation_id)

    # 将坐标列表转换为字符串格式
    coordinates_str = ';'.join([f"{coord[0]},{coord[1]}" for coord in request.coordinates])
    message = f"CLICK_MULTI:{coordinates_str}:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    result = await operation_manager.wait_for_operation(operation_id)
    duration = int((datetime.now() - start_time).total_seconds() * 1000)

    return OperationResponse(
        success=result["success"],
        message=result["message"],
        operation_id=operation_id,
        duration_ms=duration
    )


@router.post("/click_component", response_model=OperationResponse)
async def api_click_component(request: ClickComponentRequest):
    """点击组件操作API"""
    import base64
    import logging

    logger = logging.getLogger(__name__)
    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    # 创建操作等待事件
    operation_manager.create_operation(operation_id)

    try:
        # 解码图片
        image_bytes = base64.b64decode(request.image_base64)

        # 调用点击组件函数
        success = await click_component(manager, request.component_name, image_bytes, operation_id)

        if not success:
            return OperationResponse(
                success=False,
                message=f"未找到组件: {request.component_name}",
                operation_id=operation_id,
                duration_ms=0
            )

        # 等待操作完成
        result = await operation_manager.wait_for_operation(operation_id)
        duration = int((datetime.now() - start_time).total_seconds() * 1000)

        return OperationResponse(
            success=result["success"],
            message=result["message"],
            operation_id=operation_id,
            duration_ms=duration
        )

    except Exception as e:
        logger.error(f"点击组件API错误: {e}")
        return OperationResponse(
            success=False,
            message=f"点击组件失败: {str(e)}",
            operation_id=operation_id,
            duration_ms=0
        )


@router.post("/serial_command", response_model=OperationResponse)
async def api_serial_command(request: SerialCommandRequest):
    """串口命令操作API"""
    import logging
    logger = logging.getLogger(__name__)

    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    # 支持的串口命令列表
    valid_commands = {
        'LEFT_MOTOR_BUTTON_WIPERS_ON',
        'LEFT_MOTOR_LEVER_LEFT_LIGHT_ON',
        'LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON',
        'RIGHT_MOTOR_BOTTOM_P',
        'RIGHT_MOTOR_LEVER_R',
        'RIGHT_MOTOR_LEVER_D',
        'BOTTOM_MOTOR_HARD_BRAKE',
        'BOTTOM_MOTOR_SOFT_BRAKE',
    }

    # 验证命令是否有效
    command_upper = request.command.upper()
    is_valid = False

    # 检查是否是基础命令
    if command_upper in valid_commands:
        is_valid = True
    # 检查是否是带时间后缀的刹车命令（如 BOTTOM_MOTOR_HARD_BRAKE_4）
    elif command_upper.startswith('BOTTOM_MOTOR_HARD_BRAKE_') or command_upper.startswith('BOTTOM_MOTOR_SOFT_BRAKE_'):
        # 提取基础命令和时间后缀
        parts = command_upper.rsplit('_', 1)
        if len(parts) == 2 and parts[1].isdigit():
            base_command = parts[0]  # BOTTOM_MOTOR_HARD_BRAKE 或 BOTTOM_MOTOR_SOFT_BRAKE
            duration = int(parts[1])
            # 验证基础命令有效且时间在合理范围内（1-60秒）
            if base_command in valid_commands and 1 <= duration <= 60:
                is_valid = True
                logger.info(f"检测到带时间后缀的刹车命令: {command_upper}, 基础命令: {base_command}, 持续时间: {duration}秒")

    if not is_valid:
        return OperationResponse(
            success=False,
            message=f"无效的串口命令: {request.command}",
            operation_id=operation_id,
            duration_ms=0
        )

    # 创建操作等待事件
    operation_manager.create_operation(operation_id)

    # 向agent广播串口命令
    message = f"SERIAL_COMMAND:{request.command.upper()}:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    logger.info(f"已向agent发送串口命令: {request.command}, operation_id: {operation_id}")

    # 等待操作完成（串口命令会返回success消息）
    try:
        result = await operation_manager.wait_for_operation(operation_id, timeout=10.0)
        duration = int((datetime.now() - start_time).total_seconds() * 1000)

        return OperationResponse(
            success=result["success"],
            message=result["message"],
            operation_id=operation_id,
            duration_ms=duration
        )
    except Exception as e:
        logger.error(f"等待串口命令完成时出错: {e}")
        duration = int((datetime.now() - start_time).total_seconds() * 1000)
        return OperationResponse(
            success=False,
            message=f"串口命令执行超时或出错: {str(e)}",
            operation_id=operation_id,
            duration_ms=duration
        )


@router.post("/clear_robot_error", response_model=OperationResponse)
async def api_clear_robot_error():
    """清除机械臂错误并返回初始位置"""
    import logging
    logger = logging.getLogger(__name__)

    start_time = datetime.now()
    operation_id = str(uuid.uuid4())

    # 创建操作等待事件
    operation_manager.create_operation(operation_id)

    # 向agent广播清除错误指令
    message = f"CLEAR_ROBOT_ERROR:{operation_id}"
    success = await manager.broadcast_to_agents(message)

    if not success:
        return OperationResponse(
            success=False,
            message="没有可用的agent连接",
            operation_id=operation_id,
            duration_ms=0
        )

    logger.info(f"已向agent发送清除错误指令, operation_id: {operation_id}")

    # 等待操作完成（设置更长的超时时间，因为需要清除错误并移动到初始位置）
    try:
        result = await operation_manager.wait_for_operation(operation_id, timeout=30.0)
        duration = int((datetime.now() - start_time).total_seconds() * 1000)

        return OperationResponse(
            success=result["success"],
            message=result["message"],
            operation_id=operation_id,
            duration_ms=duration
        )
    except Exception as e:
        logger.error(f"等待清除错误完成时出错: {e}")
        duration = int((datetime.now() - start_time).total_seconds() * 1000)
        return OperationResponse(
            success=False,
            message=f"清除错误超时或出错: {str(e)}",
            operation_id=operation_id,
            duration_ms=duration
        )


@router.get("/running_tasks", response_model=RunningTasksResponse)
async def get_running_tasks():
    """获取当前运行中的任务列表"""
    import logging
    logger = logging.getLogger(__name__)

    running_tasks = []

    # 检查压力测试任务
    if pressure_test_manager:
        try:
            pressure_tasks = await pressure_test_manager.get_all_tasks()
            for task in pressure_tasks:
                if task.status in ["running", "pending"]:
                    running_tasks.append({
                        "type": "压力测试",
                        "name": task.name,
                        "task_id": task.task_id,
                        "status": task.status
                    })
        except Exception as e:
            logger.error(f"获取压力测试任务失败: {e}")

    # 检查随机测试任务
    if random_test_manager:
        try:
            random_tasks = await random_test_manager.get_all_tasks()
            for task in random_tasks:
                if task.status in ["running", "pending"]:
                    running_tasks.append({
                        "type": "随机测试",
                        "name": task.name,
                        "task_id": task.task_id,
                        "status": task.status
                    })
        except Exception as e:
            logger.error(f"获取随机测试任务失败: {e}")

    # 检查示教任务执行
    if teaching_task_manager:
        try:
            teaching_tasks = await teaching_task_manager.get_all_tasks()
            for task in teaching_tasks:
                if task.last_execution_task_id:
                    try:
                        execution_status = await teaching_task_manager.get_execution_status(task.id)
                        if execution_status and execution_status.status in ["running", "pending"]:
                            running_tasks.append({
                                "type": "示教任务",
                                "name": task.name,
                                "task_id": task.id,
                                "status": execution_status.status
                            })
                    except Exception:
                        pass
        except Exception as e:
            logger.error(f"获取示教任务失败: {e}")

    # 检查AI测试（TODO LIST）
    if todo_list_manager:
        try:
            sessions = await todo_list_manager.get_all_sessions()
            for session in sessions:
                if session.status in ["running", "pending"]:
                    running_tasks.append({
                        "type": "AI测试",
                        "name": f"会话 {session.id[:8]}",
                        "task_id": session.id,
                        "status": session.status
                    })
        except Exception as e:
            logger.error(f"获取AI测试会话失败: {e}")

    message = "当前没有运行中的任务" if not running_tasks else f"检测到 {len(running_tasks)} 个运行中的任务"

    return RunningTasksResponse(
        has_running_tasks=len(running_tasks) > 0,
        tasks=running_tasks,
        message=message
    )


@router.post("/stop_all_tasks")
async def stop_all_tasks():
    """停止所有运行中的任务"""
    import logging
    logger = logging.getLogger(__name__)

    stopped_tasks = []
    errors = []

    # 停止压力测试任务
    if pressure_test_manager:
        try:
            tasks = await pressure_test_manager.get_all_tasks()
            for task in tasks:
                if task.status in ["running", "pending"]:
                    try:
                        await pressure_test_manager.cancel_task(task.task_id)
                        stopped_tasks.append(f"压力测试: {task.name}")
                        logger.info(f"已停止压力测试任务: {task.task_id}")
                    except Exception as e:
                        errors.append(f"停止压力测试任务失败 ({task.name}): {e}")
                        logger.error(f"停止压力测试任务失败: {e}")
        except Exception as e:
            errors.append(f"获取压力测试任务失败: {e}")
            logger.error(f"获取压力测试任务失败: {e}")

    # 停止随机测试任务
    if random_test_manager:
        try:
            tasks = await random_test_manager.get_all_tasks()
            for task in tasks:
                if task.status in ["running", "pending"]:
                    try:
                        await random_test_manager.cancel_task(task.task_id)
                        stopped_tasks.append(f"随机测试: {task.name}")
                        logger.info(f"已停止随机测试任务: {task.task_id}")
                    except Exception as e:
                        errors.append(f"停止随机测试任务失败 ({task.name}): {e}")
                        logger.error(f"停止随机测试任务失败: {e}")
                    # 尝试停止复现任务
                    if task.replay_status == "running":
                        try:
                            await random_test_manager.cancel_replay(task.task_id)
                            stopped_tasks.append(f"随机测试复现: {task.name}")
                            logger.info(f"已停止随机测试复现: {task.task_id}")
                        except Exception as e2:
                            errors.append(f"停止随机测试复现失败 ({task.name}): {e2}")
        except Exception as e:
            errors.append(f"获取随机测试任务失败: {e}")
            logger.error(f"获取随机测试任务失败: {e}")

    # 停止示教任务执行
    if teaching_task_manager:
        try:
            tasks = await teaching_task_manager.get_all_tasks()
            for task in tasks:
                if task.last_execution_task_id:
                    try:
                        execution_status = await teaching_task_manager.get_execution_status(task.id)
                        if execution_status and execution_status.status in ["running", "pending"]:
                            try:
                                await teaching_task_manager.stop_execution(task.last_execution_task_id)
                                stopped_tasks.append(f"示教任务: {task.name}")
                                logger.info(f"已停止示教任务执行: {task.last_execution_task_id}")
                            except Exception as e:
                                errors.append(f"停止示教任务执行失败 ({task.name}): {e}")
                                logger.error(f"停止示教任务执行失败: {e}")
                    except Exception:
                        pass
        except Exception as e:
            errors.append(f"获取示教任务失败: {e}")
            logger.error(f"获取示教任务失败: {e}")

    # 停止AI测试（TODO LIST）
    if todo_list_manager:
        try:
            sessions = await todo_list_manager.get_all_sessions()
            for session in sessions:
                if session.status in ["running", "pending"]:
                    try:
                        await todo_list_manager.update_session_status(session.id, "cancelled")
                        stopped_tasks.append(f"AI测试: 会话 {session.id[:8]}")
                        logger.info(f"已停止AI测试会话: {session.id}")
                    except Exception as e:
                        errors.append(f"停止AI测试会话失败 ({session.id}): {e}")
                        logger.error(f"停止AI测试会话失败: {e}")
        except Exception as e:
            errors.append(f"获取AI测试会话失败: {e}")
            logger.error(f"获取AI测试会话失败: {e}")

    message_parts = []
    if stopped_tasks:
        message_parts.append(f"已停止 {len(stopped_tasks)} 个任务")
    if errors:
        message_parts.append(f"停止 {len(errors)} 个任务时出错")

    return {
        "success": True,
        "message": "、".join(message_parts) if message_parts else "没有需要停止的任务",
        "stopped_tasks": stopped_tasks,
        "errors": errors
    }
