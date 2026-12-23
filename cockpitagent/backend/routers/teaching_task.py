"""示教任务管理相关路由"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from models.schemas import (
    CreateTeachingTaskRequest,
    UpdateTeachingTaskRequest,
    StartTeachingTaskRecordingRequest,
    AddTeachingTaskStepRequest,
    StopTeachingTaskRecordingRequest,
    ExecuteTeachingTaskRequest,
    BusVerificationConfig,
)
from decorators.robot_status import require_robot_ready

router = APIRouter(prefix="/api/teaching/tasks", tags=["teaching-tasks"])
logger = logging.getLogger(__name__)

# 全局管理器实例（将在 main.py 中注入）
teaching_task_manager = None  # type: ignore


def set_manager(mgr):
    """设置示教任务管理器实例"""
    global teaching_task_manager
    teaching_task_manager = mgr


# ========== 任务 CRUD API ==========

@router.post("")
async def create_task(request: CreateTeachingTaskRequest):
    """创建新的示教任务"""
    try:
        task_id = await teaching_task_manager.create_task(
            name=request.name,
            description=request.description,
        )
        return {
            "success": True,
            "task_id": task_id,
            "message": "任务创建成功"
        }
    except Exception as e:
        logger.error(f"创建任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("")
async def list_tasks(
    page: int = 1,
    page_size: int = 20,
    search: Optional[str] = None,
):
    """获取任务列表"""
    try:
        result = await teaching_task_manager.list_tasks(
            page=page,
            page_size=page_size,
            search=search,
        )
        return {
            "success": True,
            **result
        }
    except Exception as e:
        logger.error(f"获取任务列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{task_id}")
async def get_task(task_id: str):
    """获取任务详情"""
    try:
        task = await teaching_task_manager.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {
            "success": True,
            **task
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取任务详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{task_id}")
async def update_task(task_id: str, request: UpdateTeachingTaskRequest):
    """更新任务信息"""
    try:
        success = await teaching_task_manager.update_task(
            task_id=task_id,
            name=request.name,
            description=request.description,
        )
        if not success:
            raise HTTPException(status_code=404, detail="任务不存在或没有更新")
        return {
            "success": True,
            "message": "任务更新成功"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{task_id}")
async def delete_task(task_id: str):
    """删除任务"""
    try:
        success = await teaching_task_manager.delete_task(task_id=task_id)
        if not success:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {
            "success": True,
            "message": "任务删除成功"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{task_id}/steps/{step_index}")
async def delete_step(task_id: str, step_index: int):
    """删除指定步骤"""
    try:
        result = await teaching_task_manager.delete_step(
            task_id=task_id,
            step_index=step_index,
        )
        if not result:
            raise HTTPException(status_code=404, detail="任务不存在或步骤索引无效")
        return {
            "success": True,
            "message": "步骤删除成功",
            "total_steps": result["total_steps"]
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除步骤失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ========== 录制控制 API ==========

@router.post("/{task_id}/start")
@require_robot_ready
async def start_recording(task_id: str, request: StartTeachingTaskRecordingRequest):
    """开始录制"""
    try:
        result = await teaching_task_manager.start_recording(
            task_id=task_id,
            initial_screen_state=request.initial_screen_state,
        )
        return {
            "success": True,
            **result
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"开始录制失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{task_id}/steps")
@require_robot_ready
async def add_step(task_id: str, request: AddTeachingTaskStepRequest):
    """添加录制步骤"""
    try:
        # 将总线验证配置转换为字典（如果存在）
        bus_verification_dict: Optional[dict] = None
        if request.bus_verification:
            if hasattr(request.bus_verification, 'model_dump'):
                bus_verification_dict = request.bus_verification.model_dump()
            elif hasattr(request.bus_verification, 'dict'):
                bus_verification_dict = request.bus_verification.dict()
            elif isinstance(request.bus_verification, dict):
                bus_verification_dict = request.bus_verification
            else:
                bus_verification_dict = dict(request.bus_verification) if hasattr(request.bus_verification, '__dict__') else None

        result = await teaching_task_manager.add_step(
            task_id=task_id,
            step_type=request.step_type,
            timestamp=request.timestamp,
            coordinates=request.coordinates,
            screen_state=request.screen_state,
            bus_verification=bus_verification_dict,
        )
        return {
            "success": True,
            **result
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"添加步骤失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{task_id}/stop")
async def stop_recording(task_id: str, request: StopTeachingTaskRecordingRequest):
    """停止录制"""
    try:
        result = await teaching_task_manager.stop_recording(
            task_id=task_id,
            session_id=request.session_id,
        )
        return {
            "success": True,
            **result
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"停止录制失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ========== 任务执行 API ==========

@router.post("/{task_id}/execute")
@require_robot_ready
async def execute_task(task_id: str, request: ExecuteTeachingTaskRequest):
    """执行示教任务的压力测试"""
    try:
        test_task_id = await teaching_task_manager.execute_task(
            task_id=task_id,
            loop_count=request.loop_count,
            verification_strategy=request.verification_strategy,
        )
        return {
            "success": True,
            "task_id": test_task_id,
            "message": "压力测试已启动"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"执行任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{task_id}/execution")
async def get_task_execution_status(task_id: str):
    """获取示教任务的执行状态

    返回该示教任务最近一次执行的状态。
    如果任务从未执行过，则返回 404。
    """
    try:
        status = await teaching_task_manager.get_execution_status(task_id)

        if status is None:
            raise HTTPException(
                status_code=404,
                detail="该示教任务没有执行记录"
            )

        return {
            "success": True,
            "data": status
        }
    except HTTPException:
        # Let HTTPException propagate (already has proper status code)
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"获取执行状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
