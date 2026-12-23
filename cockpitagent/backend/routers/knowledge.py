"""知识库相关路由 - 使用 SQLAlchemy ORM 重构版

展示如何将 asyncpg 原生查询迁移到 SQLAlchemy 2.0 async
"""
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from config.settings import CONTEXT_FILE
from database import get_db
from database.models.knowledge import (KnowledgeElement, KnowledgePage,
                                       KnowledgeSystemInfo,
                                       KnowledgeTransition)
from fastapi import APIRouter, HTTPException
from models.schemas import (KnowledgeElementRequest, KnowledgeElementResponse,
                            KnowledgePageRequest, KnowledgePageResponse,
                            KnowledgeSystemInfoRequest,
                            KnowledgeSystemInfoResponse,
                            KnowledgeTransitionRequest,
                            KnowledgeTransitionResponse)
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
logger = logging.getLogger(__name__)


# ===== 辅助函数 =====

def _model_to_dict(model, exclude: set = None) -> dict:
    """将 ORM 模型转换为字典（用于 API 响应）

    Args:
        model: SQLAlchemy 模型实例
        exclude: 要排除的字段集合

    Returns:
        dict: 序列化后的字典
    """
    if model is None:
        return None

    exclude = exclude or set()
    result = {}
    for column in model.__table__.columns:
        col_name = column.name
        if col_name in exclude:
            continue

        value = getattr(model, col_name)
        # 将 datetime 转换为 ISO 格式字符串
        if isinstance(value, datetime):
            result[col_name] = value.isoformat()
        else:
            result[col_name] = value

    return result


# ===== 系统信息相关 API =====

@router.get("/system_info", response_model=KnowledgeSystemInfoResponse)
async def get_system_info():
    """获取系统信息"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgeSystemInfo).order_by(KnowledgeSystemInfo.id.desc()).limit(1)
            )
            system_info = result.scalar_one_or_none()

            if system_info:
                return KnowledgeSystemInfoResponse(**_model_to_dict(system_info))
            else:
                raise HTTPException(status_code=404, detail="系统信息不存在")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取系统信息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/system_info", response_model=dict)
async def create_or_update_system_info(request: KnowledgeSystemInfoRequest):
    """创建或更新系统信息"""
    try:
        async with get_db() as db:
            # 检查是否已存在
            result = await db.execute(
                select(KnowledgeSystemInfo).where(
                    KnowledgeSystemInfo.system_name == request.system_name,
                    KnowledgeSystemInfo.version == request.version,
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                # 更新
                existing.description = request.description
                # updated_at 会自动更新（通过 server_default=func.now() + onupdate=func.now()）
            else:
                # 插入
                new_info = KnowledgeSystemInfo(
                    system_name=request.system_name,
                    version=request.version,
                    description=request.description,
                )
                db.add(new_info)

            # commit 由 context manager 自动处理
            return {"success": True, "message": "系统信息保存成功"}
    except Exception as e:
        logger.error(f"保存系统信息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ===== 页面相关 API =====

@router.get("/pages", response_model=List[KnowledgePageResponse])
async def get_pages(device_id: str = "default"):
    """获取所有页面"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgePage).order_by(KnowledgePage.page_id)
                .where(KnowledgePage.device_id == device_id)
            )
            pages = result.scalars().all()

            return [KnowledgePageResponse(**_model_to_dict(page)) for page in pages]
    except Exception as e:
        logger.error(f"获取页面列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/pages/{page_id}", response_model=KnowledgePageResponse)
async def get_page(page_id: str, device_id: str = "default"):
    """获取单个页面"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgePage).where(
                    KnowledgePage.page_id == page_id,
                    KnowledgePage.device_id == device_id,
                )
            )
            page = result.scalar_one_or_none()

            if page:
                return KnowledgePageResponse(**_model_to_dict(page))
            else:
                raise HTTPException(status_code=404, detail="页面不存在")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取页面失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/pages", response_model=dict)
async def create_page(request: KnowledgePageRequest):
    """创建页面（如果存在则更新）"""
    try:
        async with get_db() as db:
            # 先检查是否存在
            result = await db.execute(
                select(KnowledgePage).where(
                    KnowledgePage.page_id == request.page_id,
                    KnowledgePage.device_id == request.device_id,
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                # 更新
                existing.page_name = request.page_name
                existing.description = request.description
            else:
                # 创建新页面
                new_page = KnowledgePage(
                    page_id=request.page_id,
                    device_id=request.device_id,
                    page_name=request.page_name,
                    description=request.description,
                )
                db.add(new_page)

            return {"success": True, "message": "页面保存成功"}
    except Exception as e:
        logger.error(f"保存页面失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/pages/{page_id}", response_model=dict)
async def update_page(page_id: str, request: KnowledgePageRequest, device_id: str = "default"):
    """更新页面"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgePage).where(
                    KnowledgePage.page_id == page_id,
                    KnowledgePage.device_id == device_id,
                )
            )
            page = result.scalar_one_or_none()

            if not page:
                raise HTTPException(status_code=404, detail="页面不存在")

            page.page_name = request.page_name
            page.description = request.description

            return {"success": True, "message": "页面更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新页面失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/pages/{page_id}", response_model=dict)
async def delete_page(page_id: str, device_id: str = "default"):
    """删除页面（会级联删除相关元素和转换）"""
    try:
        async with get_db() as db:
            result = await db.execute(
                delete(KnowledgePage).where(
                    KnowledgePage.page_id == page_id,
                    KnowledgePage.device_id == device_id,
                )
            )

            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="页面不存在")

            return {"success": True, "message": "页面删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除页面失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ===== 元素相关 API =====

@router.get("/elements", response_model=List[KnowledgeElementResponse])
async def get_elements(page_id: Optional[str] = None, device_id: str = "default"):
    """获取元素列表（可选按页面过滤）"""
    try:
        async with get_db() as db:
            query = select(KnowledgeElement).order_by(
                KnowledgeElement.page_id, KnowledgeElement.element_id
            ).where(
                KnowledgeElement.device_id == device_id
            )

            if page_id:
                query = query.where(KnowledgeElement.page_id == page_id)

            result = await db.execute(query)
            elements = result.scalars().all()

            return [KnowledgeElementResponse(**_model_to_dict(element)) for element in elements]
    except Exception as e:
        logger.error(f"获取元素列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/elements", response_model=dict)
async def create_element(request: KnowledgeElementRequest):
    """创建元素（如果存在则更新）"""
    try:
        async with get_db() as db:
            # 先检查是否存在
            result = await db.execute(
                select(KnowledgeElement).where(
                    KnowledgeElement.element_id == request.element_id,
                    KnowledgeElement.device_id == request.device_id,
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                # 更新
                existing.page_id = request.page_id
                existing.device_id = request.device_id
                existing.type = request.type
                existing.display_text = request.display_text
                existing.position = request.position
                existing.function = request.function
            else:
                # 创建新元素
                new_element = KnowledgeElement(
                    element_id=request.element_id,
                    device_id=request.device_id,
                    page_id=request.page_id,
                    type=request.type,
                    display_text=request.display_text,
                    position=request.position,
                    function=request.function,
                )
                db.add(new_element)

            return {"success": True, "message": "元素保存成功"}
    except Exception as e:
        logger.error(f"保存元素失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/elements/{element_id}", response_model=dict)
async def update_element(element_id: str, request: KnowledgeElementRequest, device_id: str = "default"):
    """更新元素"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgeElement).where(
                    KnowledgeElement.element_id == element_id,
                    KnowledgeElement.device_id == device_id,
                )
            )
            element = result.scalar_one_or_none()

            if not element:
                raise HTTPException(status_code=404, detail="元素不存在")

            element.page_id = request.page_id
            element.device_id = request.device_id
            element.type = request.type
            element.display_text = request.display_text
            element.position = request.position
            element.function = request.function

            return {"success": True, "message": "元素更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新元素失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/elements/{element_id}", response_model=dict)
async def delete_element(element_id: str, device_id: str = "default"):
    """删除元素"""
    try:
        async with get_db() as db:
            result = await db.execute(
                delete(KnowledgeElement).where(
                    KnowledgeElement.element_id == element_id,
                    KnowledgeElement.device_id == device_id,
                )
            )

            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="元素不存在")

            return {"success": True, "message": "元素删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除元素失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ===== 转换相关 API =====

@router.get("/transitions", response_model=List[KnowledgeTransitionResponse])
async def get_transitions(device_id: str = "default"):
    """获取所有转换"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgeTransition).order_by(KnowledgeTransition.transition_id)
                .where(KnowledgeTransition.device_id == device_id)
            )
            transitions = result.scalars().all()

            return [KnowledgeTransitionResponse(**_model_to_dict(t)) for t in transitions]
    except Exception as e:
        logger.error(f"获取转换列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/transitions", response_model=dict)
async def create_transition(request: KnowledgeTransitionRequest):
    """创建转换（如果存在则更新）"""
    try:
        async with get_db() as db:
            # 先检查是否存在
            result = await db.execute(
                select(KnowledgeTransition).where(
                    KnowledgeTransition.transition_id == request.transition_id,
                    KnowledgeTransition.device_id == request.device_id,
                )
            )
            existing = result.scalar_one_or_none()

            if existing:
                # 更新
                existing.source_page_id = request.source_page_id
                existing.trigger_element_id = request.trigger_element_id
                existing.action = request.action
                existing.target_page_id = request.target_page_id
                existing.condition = request.condition
                existing.feedback = request.feedback
            else:
                # 创建新转换
                new_transition = KnowledgeTransition(
                    transition_id=request.transition_id,
                    device_id=request.device_id,
                    source_page_id=request.source_page_id,
                    trigger_element_id=request.trigger_element_id,
                    action=request.action,
                    target_page_id=request.target_page_id,
                    condition=request.condition,
                    feedback=request.feedback,
                )
                db.add(new_transition)

            return {"success": True, "message": "转换保存成功"}
    except Exception as e:
        logger.error(f"保存转换失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/transitions/{transition_id}", response_model=dict)
async def update_transition(transition_id: str, request: KnowledgeTransitionRequest, device_id: str = "default"):
    """更新转换"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(KnowledgeTransition).where(
                    KnowledgeTransition.transition_id == transition_id,
                    KnowledgeTransition.device_id == device_id,
                )
            )
            transition = result.scalar_one_or_none()

            if not transition:
                raise HTTPException(status_code=404, detail="转换不存在")

            transition.source_page_id = request.source_page_id
            transition.device_id = request.device_id
            transition.trigger_element_id = request.trigger_element_id
            transition.action = request.action
            transition.target_page_id = request.target_page_id
            transition.condition = request.condition
            transition.feedback = request.feedback

            return {"success": True, "message": "转换更新成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新转换失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/transitions/{transition_id}", response_model=dict)
async def delete_transition(transition_id: str, device_id: str = "default"):
    """删除转换"""
    try:
        async with get_db() as db:
            result = await db.execute(
                delete(KnowledgeTransition).where(
                    KnowledgeTransition.transition_id == transition_id,
                    KnowledgeTransition.device_id == device_id,
                )
            )

            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="转换不存在")

            return {"success": True, "message": "转换删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除转换失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ===== 数据导入 API =====

@router.post("/import_from_context", response_model=dict)
async def import_from_context(device_id: str = "default"):
    """从context.json文件导入数据到数据库"""
    try:
        # 读取context.json文件
        context_path = Path(CONTEXT_FILE)
        if not context_path.exists():
            raise HTTPException(status_code=404, detail=f"context.json文件不存在: {context_path}")

        with open(context_path, "r", encoding="utf-8") as f:
            context_data = json.load(f)

        async with get_db() as db:
            # 导入系统信息
            if "system_info" in context_data:
                sys_info = context_data["system_info"]
                # 检查是否已存在
                result = await db.execute(
                    select(KnowledgeSystemInfo).where(
                        KnowledgeSystemInfo.system_name == sys_info.get("system_name", ""),
                        KnowledgeSystemInfo.version == sys_info.get("version", ""),
                    )
                )
                existing = result.scalar_one_or_none()

                if existing:
                    existing.description = sys_info.get("description", "")
                else:
                    new_info = KnowledgeSystemInfo(
                        system_name=sys_info.get("system_name", ""),
                        version=sys_info.get("version", ""),
                        description=sys_info.get("description", ""),
                    )
                    db.add(new_info)

            # 导入页面和元素
            if "pages" in context_data:
                for page in context_data["pages"]:
                    page_device_id = page.get("device_id", device_id)
                    page_id = page.get("page_id", "")
                    # 导入页面
                    page_result = await db.execute(
                        select(KnowledgePage).where(
                            KnowledgePage.page_id == page_id,
                            KnowledgePage.device_id == page_device_id,
                        )
                    )
                    existing_page = page_result.scalar_one_or_none()

                    if existing_page:
                        existing_page.page_name = page.get("page_name", "")
                        existing_page.description = page.get("description", "")
                    else:
                        new_page = KnowledgePage(
                            page_id=page_id,
                            device_id=page_device_id,
                            page_name=page.get("page_name", ""),
                            description=page.get("description", ""),
                        )
                        db.add(new_page)

                    # 导入该页面的元素
                    if "elements" in page:
                        for element in page["elements"]:
                            element_device_id = element.get("device_id", page_device_id)
                            element_page_id = element.get("page_id", page_id)
                            elem_result = await db.execute(
                                select(KnowledgeElement).where(
                                    KnowledgeElement.element_id == element.get("element_id", ""),
                                    KnowledgeElement.device_id == element_device_id,
                                )
                            )
                            existing_elem = elem_result.scalar_one_or_none()

                            if existing_elem:
                                existing_elem.page_id = element_page_id
                                existing_elem.device_id = element_device_id
                                existing_elem.type = element.get("type", "")
                                existing_elem.display_text = element.get("display_text", "")
                                existing_elem.position = element.get("position", "")
                                existing_elem.function = element.get("function", "")
                            else:
                                new_element = KnowledgeElement(
                                    element_id=element.get("element_id", ""),
                                    device_id=element_device_id,
                                    page_id=element_page_id,
                                    type=element.get("type", ""),
                                    display_text=element.get("display_text", ""),
                                    position=element.get("position", ""),
                                    function=element.get("function", ""),
                                )
                                db.add(new_element)

            # 导入转换
            if "transitions" in context_data:
                for transition in context_data["transitions"]:
                    transition_device_id = transition.get("device_id", device_id)
                    source_page_id = transition.get("source_page_id", "")
                    target_page_id = transition.get("target_page_id", "")
                    if not source_page_id or not target_page_id:
                        logger.warning(
                            "跳过缺少 source_page_id/target_page_id 的 transition: %s",
                            transition.get("transition_id", ""),
                        )
                        continue
                    trans_result = await db.execute(
                        select(KnowledgeTransition).where(
                            KnowledgeTransition.transition_id == transition.get("transition_id", ""),
                            KnowledgeTransition.device_id == transition_device_id,
                        )
                    )
                    existing_trans = trans_result.scalar_one_or_none()

                    if existing_trans:
                        existing_trans.source_page_id = source_page_id
                        existing_trans.device_id = transition_device_id
                        existing_trans.trigger_element_id = transition.get("trigger_element_id", "")
                        existing_trans.action = transition.get("action", "")
                        existing_trans.target_page_id = target_page_id
                        existing_trans.condition = transition.get("condition", "")
                        existing_trans.feedback = transition.get("feedback", "")
                    else:
                        new_transition = KnowledgeTransition(
                            transition_id=transition.get("transition_id", ""),
                            device_id=transition_device_id,
                            source_page_id=source_page_id,
                            trigger_element_id=transition.get("trigger_element_id", ""),
                            action=transition.get("action", ""),
                            target_page_id=target_page_id,
                            condition=transition.get("condition", ""),
                            feedback=transition.get("feedback", ""),
                        )
                        db.add(new_transition)

            # commit 由 context manager 自动处理
            return {"success": True, "message": "数据导入成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"导入数据失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
