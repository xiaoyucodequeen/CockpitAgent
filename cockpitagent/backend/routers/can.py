"""CAN 协议相关路由 - 使用 SQLAlchemy ORM 重构版"""
import json
import logging

from fastapi import APIRouter
from sqlalchemy import select

from config.settings import DATABASE_URL
from database import get_db, model_to_dict
from database.models.can_config import CanConfig
from models.schemas import CanConfigRequest

router = APIRouter(prefix="/api", tags=["can"])
logger = logging.getLogger(__name__)


@router.post("/can/save_config")
async def api_save_can_config(request: CanConfigRequest):
    """保存 CAN JSON 配置到数据库"""
    try:
        async with get_db() as db:
            # 创建新配置记录
            new_config = CanConfig(
                name=request.name,
                description=request.description,
                data=request.data,  # SQLAlchemy 的 JSON 类型会自动处理 dict
            )
            db.add(new_config)

        return {
            "success": True,
            "message": "CAN 配置保存成功",
        }
    except Exception as e:
        logger.error(f"保存 CAN 配置失败: {e}")
        return {
            "success": False,
            "error": str(e),
        }


@router.get("/can/latest_config")
async def api_get_latest_can_config():
    """获取最新保存的 CAN 配置"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(CanConfig)
                .order_by(CanConfig.created_at.desc())
                .limit(1)
            )
            config = result.scalar_one_or_none()

            if not config:
                return {
                    "success": True,
                    "config": None,
                }

            return {
                "success": True,
                "config": {
                    "id": config.id,
                    "name": config.name,
                    "description": config.description,
                    "data": config.data,  # SQLAlchemy 自动返回 dict
                    "created_at": config.created_at.isoformat() if config.created_at else None,
                    "updated_at": config.updated_at.isoformat() if config.updated_at else None,
                },
            }
    except Exception as e:
        logger.error(f"获取最新 CAN 配置失败: {e}")
        return {
            "success": False,
            "error": str(e),
        }
