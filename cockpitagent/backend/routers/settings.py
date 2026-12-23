"""测试设置相关路由 - 使用 SQLAlchemy ORM 重构版"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import DATABASE_URL
from database import get_db, model_to_dict
from database.models.settings import TestSettings
from models.schemas import TestSettingsRequest, TestSettingsResponse

router = APIRouter(prefix="/api/settings", tags=["settings"])
logger = logging.getLogger(__name__)


async def _ensure_default_settings(db: AsyncSession) -> TestSettings:
    """确保默认设置存在（单行表，id=1）"""
    result = await db.execute(select(TestSettings).where(TestSettings.id == 1))
    settings = result.scalar_one_or_none()

    if not settings:
        # 创建默认设置
        settings = TestSettings(
            id=1,
            exit_on_error=False,
            debug_mode=False,
            bus_verification_on_teaching=False,
            brake_duration=3,
            check_black_screen_each_step=False,
            use_roi_for_ai_test=True,
        )
        db.add(settings)
        await db.flush()

    return settings


@router.get("/test", response_model=TestSettingsResponse)
async def api_get_test_settings():
    """获取测试设置"""
    try:
        async with get_db() as db:
            settings = await _ensure_default_settings(db)

            return TestSettingsResponse(
                success=True,
                exit_on_error=settings.exit_on_error,
                debug_mode=settings.debug_mode,
                bus_verification_on_teaching=settings.bus_verification_on_teaching,
                brake_duration=settings.brake_duration,
                check_black_screen_each_step=settings.check_black_screen_each_step,
                use_roi_for_ai_test=settings.use_roi_for_ai_test,
                message="获取测试设置成功"
            )
    except Exception as e:
        logger.error(f"获取测试设置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/test", response_model=TestSettingsResponse)
async def api_update_test_settings(request: TestSettingsRequest):
    """更新测试设置"""
    try:
        async with get_db() as db:
            settings = await _ensure_default_settings(db)

            # 更新字段
            settings.exit_on_error = request.exit_on_error
            settings.debug_mode = request.debug_mode
            settings.bus_verification_on_teaching = request.bus_verification_on_teaching
            settings.brake_duration = request.brake_duration
            settings.check_black_screen_each_step = request.check_black_screen_each_step
            settings.use_roi_for_ai_test = request.use_roi_for_ai_test
            # updated_at 会自动更新

            return TestSettingsResponse(
                success=True,
                exit_on_error=settings.exit_on_error,
                debug_mode=settings.debug_mode,
                bus_verification_on_teaching=settings.bus_verification_on_teaching,
                brake_duration=settings.brake_duration,
                check_black_screen_each_step=settings.check_black_screen_each_step,
                use_roi_for_ai_test=settings.use_roi_for_ai_test,
                message="测试设置已更新"
            )
    except Exception as e:
        logger.error(f"更新测试设置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# Router-level default-settings helper is used by endpoints above.
