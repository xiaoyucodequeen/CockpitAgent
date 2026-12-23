"""Decorators for checking robot status before route execution"""
from functools import wraps
from typing import Callable

from fastapi import HTTPException, status

from managers.connection_manager import ConnectionManager

# Global manager reference (injected in main.py)
manager: ConnectionManager = None

def set_manager(mgr: ConnectionManager):
    """Set the global manager reference"""
    global manager
    manager = mgr

def require_robot_ready(func: Callable):
    """Decorator to check if robot is in normal mode before executing route.

    Returns HTTPException if robot status is abnormal or unavailable.
    """
    @wraps(func)
    async def wrapper(*args, **kwargs):
        if manager is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="ConnectionManager not initialized"
            )

        if not manager.is_robot_ready():
            robot_status = manager.get_robot_status()
            mode = robot_status.get("mode") if robot_status else None
            mode_name = manager.get_robot_mode_name()

            error_msg = f"机械臂状态异常：当前状态为[{mode_name or '未知'}]，无法执行操作。"

            if mode == 9:  # 错误
                error_msg += "请先清除机械臂错误，点击错误状态进行恢复。"
            elif mode == 3:  # 下电
                error_msg += "请检查机械臂电源并重新上电。"
            elif mode == 10:  # 暂停
                error_msg += "请先解除暂停状态。"
            elif mode == 11:  # 碰撞检测
                error_msg += "请检查碰撞情况并解除碰撞状态。"
            else:
                error_msg += "请等待机械臂恢复到正常状态（使能且空闲）。"

            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "success": False,
                    "message": error_msg,
                    "error_code": "ROBOT_NOT_READY",
                    "robot_mode": mode,
                    "robot_mode_name": mode_name
                }
            )

        return await func(*args, **kwargs)

    return wrapper
