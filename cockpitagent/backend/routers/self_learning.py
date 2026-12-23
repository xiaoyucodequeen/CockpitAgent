"""自主学习（UOG探索）相关路由"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/self-learning", tags=["self_learning"])
logger = logging.getLogger(__name__)

self_learning_manager = None  # type: ignore


def set_manager(mgr):
    """注入管理器（由 main.py 调用）"""
    global self_learning_manager
    self_learning_manager = mgr


@router.post("/start")
async def api_start_self_learning(request: dict):
    """启动自主学习探索"""
    try:
        if self_learning_manager is None:
            raise HTTPException(status_code=500, detail="管理器未初始化")
        max_steps = request.get("max_steps", 50)
        name = request.get("name")
        device_id = request.get("device_id", "default")
        session_id = await self_learning_manager.start_exploration(
            max_steps=max_steps, name=name, device_id=device_id
        )
        return {"success": True, "session_id": session_id}
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        logger.error(f"启动自主学习失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/stop/{session_id}")
async def api_stop_self_learning(session_id: str):
    """停止自主学习探索"""
    try:
        if self_learning_manager is None:
            raise HTTPException(status_code=500, detail="管理器未初始化")
        success = await self_learning_manager.stop_exploration(session_id)
        return {"success": success, "message": "已停止"}
    except Exception as e:
        logger.error(f"停止自主学习失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{session_id}")
async def api_get_self_learning_status(session_id: str):
    """获取自主学习任务状态"""
    try:
        status = await self_learning_manager.get_status(session_id)
        if not status:
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"success": True, "data": status}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/clip-health")
async def api_clip_health():
    """CLIP 服务健康检查"""
    try:
        health = await self_learning_manager.check_clip_health()
        return {"success": True, **health}
    except Exception as e:
        logger.error(f"健康检查失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
