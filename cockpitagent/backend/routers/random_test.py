"""随机测试相关路由"""
import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from models.schemas import (
    RandomTestTaskRequest,
    RandomTestTaskResponse,
    RandomTestTaskStatus,
    RandomTestLogEntry,
    CreateRandomTestTaskRequest,
    RandomTestTaskListItem,
    RandomTestTaskDetail,
    ReplayRequest,
)
from managers.random_test_manager import RandomTestManager

router = APIRouter(prefix="/api/random_test", tags=["random_test"])
logger = logging.getLogger(__name__)

# 全局管理器实例（将在main.py中注入）
random_test_manager: RandomTestManager = None  # type: ignore


def set_manager(mgr: RandomTestManager):
    """设置随机测试管理器实例"""
    global random_test_manager
    random_test_manager = mgr


@router.post("/start", response_model=RandomTestTaskResponse)
async def api_start_random_test(request: RandomTestTaskRequest):
    """启动随机测试任务"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")
        
        task_id = await random_test_manager.start_task(
            mode=request.mode,
            duration=request.duration,
            steps=request.steps,
            black_screen_check_interval=request.black_screen_check_interval
        )
        
        return RandomTestTaskResponse(
            success=True,
            task_id=task_id,
            status="pending",
            message="随机测试任务已创建并开始执行"
        )
    except Exception as e:
        logger.error(f"启动随机测试任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{task_id}", response_model=RandomTestTaskStatus)
async def api_get_random_test_status(task_id: str):
    """获取随机测试任务状态"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")
        
        status = await random_test_manager.get_task_status(task_id)
        if status is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        
        return RandomTestTaskStatus(**status)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取随机测试任务状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs/{task_id}", response_model=List[RandomTestLogEntry])
async def api_get_random_test_logs(task_id: str, limit: int = 500):
    """获取随机测试任务日志"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")
        
        logs = await random_test_manager.get_task_logs(task_id, limit)
        return [RandomTestLogEntry(**log) for log in logs]
    except Exception as e:
        logger.error(f"获取随机测试任务日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/latest_task")
async def api_get_latest_task():
    """获取最近一次任务的ID"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")
        
        task_id = await random_test_manager.get_latest_task_id()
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
async def api_cancel_random_test(task_id: str):
    """取消随机测试任务"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")
        
        success = await random_test_manager.cancel_task(task_id)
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
        logger.error(f"取消随机测试任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/logs")
async def api_clear_random_test_logs():
    """清空所有随机测试日志"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        success = await random_test_manager.clear_all_logs()
        if success:
            return {
                "success": True,
                "message": "所有随机测试日志已清空"
            }
        else:
            raise HTTPException(status_code=500, detail="清空日志失败")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"清空随机测试日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ========== 随机压力测试任务管理相关路由 ==========

@router.get("/tasks")
async def api_get_tasks(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    search: Optional[str] = Query(None, description="搜索关键词")
):
    """获取任务列表"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        result = await random_test_manager.get_tasks(page, page_size, search)
        return result
    except Exception as e:
        logger.error(f"获取任务列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tasks")
async def api_create_task(request: CreateRandomTestTaskRequest):
    """创建新任务（仅保存，不执行）"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        task_id = await random_test_manager.create_task(
            mode=request.mode,
            duration=request.duration,
            steps=request.steps,
            black_screen_check_interval=request.black_screen_check_interval,
            description=request.description
        )

        return {
            "success": True,
            "task_id": task_id,
            "message": "任务创建成功"
        }
    except Exception as e:
        logger.error(f"创建任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tasks/{task_id}", response_model=RandomTestTaskDetail)
async def api_get_task_detail(task_id: str):
    """获取任务详情"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        task = await random_test_manager.get_task_detail(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")

        return RandomTestTaskDetail(**task)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取任务详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/tasks/{task_id}")
async def api_delete_task(task_id: str):
    """删除任务"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        success = await random_test_manager.delete_task(task_id)
        if success:
            return {
                "success": True,
                "message": "任务已删除"
            }
        else:
            raise HTTPException(status_code=404, detail="任务不存在或无法删除")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tasks/{task_id}/execute")
async def api_execute_task(task_id: str):
    """执行已保存的任务"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        execution_id = await random_test_manager.execute_task(task_id)

        return {
            "success": True,
            "execution_id": execution_id,
            "message": "任务已开始执行"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"执行任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tasks/{task_id}/replay")
async def api_replay_task(task_id: str, request: ReplayRequest):
    """复现历史步骤"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        replay_id = await random_test_manager.replay_steps(
            task_id,
            request.from_step,
            request.stop_on_error
        )

        return {
            "success": True,
            "replay_id": replay_id,
            "message": "开始复现步骤"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"复现步骤失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/tasks/{task_id}/cancel-replay")
async def api_cancel_replay(task_id: str):
    """停止复现步骤"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        success = await random_test_manager.cancel_replay(task_id)
        if success:
            return {
                "success": True,
                "message": "复现任务已停止"
            }
        else:
            raise HTTPException(status_code=404, detail="没有正在运行的复现任务")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"停止复现任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/running_task")
async def api_get_running_task():
    """获取当前运行的任务信息"""
    try:
        if random_test_manager is None:
            raise HTTPException(status_code=500, detail="随机测试管理器未初始化")

        # 检查是否有正在运行的任务
        running_tasks = random_test_manager.running_tasks
        if running_tasks:
            # 返回第一个运行中的任务信息
            task_id = next(iter(running_tasks))
            return {
                "success": True,
                "type": "random",
                "task_id": task_id,
                "is_running": True
            }
        else:
            return {
                "success": True,
                "type": None,
                "task_id": None,
                "is_running": False
            }
    except Exception as e:
        logger.error(f"获取运行任务信息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
