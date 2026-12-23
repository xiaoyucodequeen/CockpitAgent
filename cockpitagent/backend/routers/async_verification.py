"""异步验证相关路由"""
import logging

from fastapi import APIRouter

from managers.async_verification_manager import AsyncVerificationManager
from models.schemas import AsyncVerificationRequest

router = APIRouter(prefix="/api/async_verification", tags=["async_verification"])
logger = logging.getLogger(__name__)

# 全局管理器实例（将在main.py中注入）
async_verification_manager: AsyncVerificationManager = None  # type: ignore


def set_manager(mgr: AsyncVerificationManager):
    """设置管理器实例"""
    global async_verification_manager
    async_verification_manager = mgr


@router.post("/add_task")
async def api_add_async_verification_task(request: AsyncVerificationRequest):
    """添加异步验证任务"""
    try:
        success = await async_verification_manager.add_verification_task(
            request.pressure_test_id,
            request.step_index,
            request.image_base64,
            request.expected_screen_state
        )
        
        if success:
            return {
                "success": True,
                "message": "异步验证任务已添加"
            }
        else:
            return {
                "success": False,
                "error": "添加异步验证任务失败"
            }
    except Exception as e:
        logger.error(f"添加异步验证任务失败: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.get("/status/{pressure_test_id}")
async def api_get_async_verification_status(pressure_test_id: str):
    """获取压力测试的异步验证状态"""
    try:
        status = await async_verification_manager.get_pressure_test_status(pressure_test_id)
        return {
            "success": True,
            "status": {
                "pressure_test_id": status.pressure_test_id,
                "has_failure": status.has_failure,
                "failed_step_index": status.failed_step_index,
                "failure_message": status.failure_message
            }
        }
    except Exception as e:
        logger.error(f"获取异步验证状态失败: {e}")
        return {
            "success": False,
            "error": str(e)
        }
