"""压力测试相关路由"""
import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from models.schemas import (
    PressureTestTaskRequest,
    PressureTestTaskResponse,
    PressureTestTaskStatus,
    PressureTestLogEntry,
)
from managers.pressure_test_manager import PressureTestManager

router = APIRouter(prefix="/api/pressure_test", tags=["pressure_test"])
logger = logging.getLogger(__name__)

# 全局管理器实例（将在main.py中注入）
pressure_test_manager: PressureTestManager = None  # type: ignore


def set_manager(mgr: PressureTestManager):
    """设置压力测试管理器实例"""
    global pressure_test_manager
    pressure_test_manager = mgr


@router.post("/start", response_model=PressureTestTaskResponse)
async def api_start_pressure_test(request: PressureTestTaskRequest):
    """启动压力测试任务"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        task_id = await pressure_test_manager.start_task(
            session_id=request.session_id,
            loop_count=request.loop_count,
            verification_strategy=request.verification_strategy
        )
        
        return PressureTestTaskResponse(
            success=True,
            task_id=task_id,
            status="pending",
            message="压力测试任务已创建并开始执行"
        )
    except Exception as e:
        logger.error(f"启动压力测试任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{task_id}", response_model=PressureTestTaskStatus)
async def api_get_pressure_test_status(task_id: str):
    """获取压力测试任务状态"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        status = await pressure_test_manager.get_task_status(task_id)
        if status is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        
        return PressureTestTaskStatus(**status)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取压力测试任务状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs/{task_id}", response_model=List[PressureTestLogEntry])
async def api_get_pressure_test_logs(task_id: str, limit: int = 500):
    """获取压力测试任务日志"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        logs = await pressure_test_manager.get_task_logs(task_id, limit)
        return [PressureTestLogEntry(**log) for log in logs]
    except Exception as e:
        logger.error(f"获取压力测试任务日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/latest_task")
async def api_get_latest_task():
    """获取最近一次任务的ID"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        task_id = await pressure_test_manager.get_latest_task_id()
        if task_id:
            return {
                "success": True,
                "task_id": task_id
            }
        else:
            return {
                "success": False,
                "task_id": None,
                "message": "没有找到任何任务"
            }
    except Exception as e:
        logger.error(f"获取最近任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/cancel/{task_id}")
async def api_cancel_pressure_test(task_id: str):
    """取消压力测试任务"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        success = await pressure_test_manager.cancel_task(task_id)
        if success:
            return {
                "success": True,
                "message": "任务已取消"
            }
        else:
            raise HTTPException(status_code=404, detail="任务不存在或无法取消")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"取消压力测试任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/logs")
async def api_clear_pressure_test_logs():
    """清空所有压力测试日志"""
    try:
        if pressure_test_manager is None:
            raise HTTPException(status_code=500, detail="压力测试管理器未初始化")
        
        success = await pressure_test_manager.clear_all_logs()
        if success:
            return {
                "success": True,
                "message": "所有压力测试日志已清空"
            }
        else:
            raise HTTPException(status_code=500, detail="清空日志失败")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"清空压力测试日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
