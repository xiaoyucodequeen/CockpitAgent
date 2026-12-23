"""基础路由"""
from fastapi import APIRouter, HTTPException, status
from typing import Optional

from managers.connection_manager import ConnectionManager
from managers.robot_lock_manager import RobotLockManager

router = APIRouter(prefix="/api", tags=["base"])

# 全局管理器实例（将在main.py中注入）
manager: ConnectionManager = None  # type: ignore
_robot_lock_manager: Optional[RobotLockManager] = None


def set_manager(mgr: ConnectionManager):
    """设置管理器实例"""
    global manager
    manager = mgr


def set_robot_lock_manager(mgr: RobotLockManager):
    """Set the robot lock manager instance"""
    global _robot_lock_manager
    _robot_lock_manager = mgr


def get_robot_lock_manager() -> Optional[RobotLockManager]:
    """Get the robot lock manager instance"""
    return _robot_lock_manager


@router.get("/")
async def root():
    """根路径，返回 API 信息"""
    return {
        "message": "Probe Testing Backend API",
        "version": "1.0.0",
        "active_connections": len(manager.active_connections)
    }


@router.get("/health")
async def health_check():
    """健康检查端点"""
    return {
        "status": "healthy",
        "active_connections": len(manager.active_connections)
    }


@router.get("/stats")
async def get_stats():
    """获取服务器统计信息"""
    return {
        "active_connections": len(manager.active_connections),
        "agent_connections": len(manager.agent_connections),
        "has_latest_frame": manager.latest_frame is not None
    }


@router.get("/robot-lock/status")
async def get_robot_lock_status():
    """Get current robot lock status"""
    if not _robot_lock_manager:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Robot lock manager not initialized"
        )

    lock_status = _robot_lock_manager.get_lock_status()

    return {
        "success": True,
        **lock_status
    }
