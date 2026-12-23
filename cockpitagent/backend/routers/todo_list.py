"""TODO LIST相关路由"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from managers.todo_list_manager import TodoListManager, todo_list_manager
from models.schemas import (TodoListSessionResponse, TodoListStatusResponse)
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/todo-list", tags=["todo-list"])


# ===== 类型提示 =====
manager: TodoListManager = None  # type: ignore
connection_manager: ConnectionManager = None  # type: ignore
operation_manager: OperationManager = None  # type: ignore


# ===== 依赖注入函数 =====

def set_managers(
    todo_mgr: TodoListManager,
    conn_mgr: ConnectionManager,
    oper_mgr: OperationManager,
):
    """设置管理器实例（在main.py中调用）"""
    global manager, connection_manager, operation_manager
    manager = todo_mgr
    connection_manager = conn_mgr
    operation_manager = oper_mgr


# ===== API端点 =====

@router.get("/session/{session_id}", response_model=TodoListSessionResponse)
async def get_todo_list_session(session_id: str):
    """获取TODO LIST会话信息

    Args:
        session_id: 会话ID

    Returns:
        TodoListSessionResponse: 会话信息
    """
    if not manager:
        raise HTTPException(status_code=500, detail="TODO LIST管理器未初始化")

    try:
        session = await manager.get_session(session_id)

        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")

        return session

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取TODO LIST会话失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{session_id}", response_model=TodoListStatusResponse)
async def get_todo_list_status(session_id: str):
    """获取TODO LIST执行状态

    Args:
        session_id: 会话ID

    Returns:
        TodoListStatusResponse: 执行状态
    """
    if not manager:
        raise HTTPException(status_code=500, detail="TODO LIST管理器未初始化")

    try:
        session = await manager.get_session(session_id)

        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")

        # 获取当前正在执行的步骤
        current_step = None
        for step in session.steps:
            if step.status == "in_progress":
                current_step = step
                break

        return TodoListStatusResponse(
            session_id=session.session_id,
            status=session.status,
            current_step_index=session.current_step_index,
            total_steps=session.total_steps,
            current_step=current_step,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取TODO LIST状态失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/cancel/{session_id}")
async def cancel_todo_list(session_id: str):
    """取消TODO LIST执行

    Args:
        session_id: 会话ID

    Returns:
        dict: 取消结果
    """
    if not manager:
        raise HTTPException(status_code=500, detail="TODO LIST管理器未初始化")

    try:
        session = await manager.get_session(session_id)

        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")

        if session.status in ["completed", "failed", "cancelled"]:
            return {
                "success": True,
                "message": f"会话已处于{session.status}状态",
            }

        # 更新会话状态为已取消
        await manager.update_session_status(session_id, "cancelled")

        logger.info(f"取消TODO LIST会话: {session_id}")

        return {
            "success": True,
            "message": "TODO LIST已取消",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"取消TODO LIST失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sessions")
async def list_todo_list_sessions(
    limit: int = 10,
    offset: int = 0,
):
    """列出TODO LIST会话

    Args:
        limit: 返回数量限制
        offset: 偏移量

    Returns:
        dict: 会话列表
    """
    if not manager:
        raise HTTPException(status_code=500, detail="TODO LIST管理器未初始化")

    try:
        from database import get_db
        from database.models.todo_list import TodoListSession
        from sqlalchemy import desc, select

        async with get_db() as db:
            # 获取总数
            count_result = await db.execute(
                select(TodoListSession.id)
            )
            total = len(count_result.all())

            # 获取会话列表
            result = await db.execute(
                select(TodoListSession)
                .order_by(desc(TodoListSession.created_at))
                .limit(limit)
                .offset(offset)
            )
            sessions = result.scalars().all()

            sessions_data = []
            for session in sessions:
                session_response = await manager.get_session(session.session_id)
                if session_response:
                    sessions_data.append(session_response.model_dump())

            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "sessions": sessions_data,
            }

    except Exception as e:
        logger.error(f"列出TODO LIST会话失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/session/{session_id}")
async def delete_todo_list_session(session_id: str):
    """删除TODO LIST会话

    Args:
        session_id: 会话ID

    Returns:
        dict: 删除结果
    """
    if not manager:
        raise HTTPException(status_code=500, detail="TODO LIST管理器未初始化")

    try:
        from database import get_db
        from database.models.todo_list import TodoListSession
        from sqlalchemy import delete

        async with get_db() as db:
            # 删除会话（会级联删除相关步骤）
            result = await db.execute(
                delete(TodoListSession).where(
                    TodoListSession.session_id == session_id
                )
            )

            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="会话不存在")

            await db.commit()

            logger.info(f"删除TODO LIST会话: {session_id}")

            return {
                "success": True,
                "message": "TODO LIST会话已删除",
            }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除TODO LIST会话失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
