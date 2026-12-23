"""TODO LIST管理器 - 处理TODO LIST的创建、执行和状态管理"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import List, Optional, Dict, Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from database.models.todo_list import TodoListSession, TodoListStep
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from models.schemas import (
    TodoListStepResponse,
    TodoListSessionResponse,
    TodoListStatusResponse,
    PageRecognitionResult,
    TodoListPlanResult,
)

logger = logging.getLogger(__name__)


class TodoListManager:
    """TODO LIST管理器"""

    def __init__(
        self,
        connection_manager: ConnectionManager = None,
        operation_manager: OperationManager = None,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self._active_sessions: Dict[str, asyncio.Task] = {}

    async def create_session(self, user_instruction: str) -> TodoListSessionResponse:
        """创建新的TODO LIST会话

        Args:
            user_instruction: 用户指令

        Returns:
            TodoListSessionResponse: 创建的会话信息
        """
        session_id = str(uuid.uuid4())

        async with get_db() as db:
            # 创建会话记录
            session = TodoListSession(
                session_id=session_id,
                user_instruction=user_instruction,
                status="in_progress",
                current_step_index=0,
                total_steps=0,
            )
            db.add(session)
            await db.commit()
            await db.refresh(session)

            logger.info(f"创建TODO LIST会话: {session_id}, 指令: {user_instruction}")

            return await self._session_to_response(db, session)

    async def get_session(self, session_id: str) -> Optional[TodoListSessionResponse]:
        """获取TODO LIST会话信息

        Args:
            session_id: 会话ID

        Returns:
            TodoListSessionResponse: 会话信息,如果不存在返回None
        """
        async with get_db() as db:
            result = await db.execute(
                select(TodoListSession).where(TodoListSession.session_id == session_id)
            )
            session = result.scalar_one_or_none()

            if not session:
                return None

            return await self._session_to_response(db, session)

    async def update_session_status(
        self,
        session_id: str,
        status: str,
        current_page: str = None,
        error_message: str = None,
    ):
        """更新会话状态

        Args:
            session_id: 会话ID
            status: 新状态
            current_page: 当前页面
            error_message: 错误消息
        """
        async with get_db() as db:
            update_values = {"status": status}
            if current_page is not None:
                update_values["current_page"] = current_page
            if error_message is not None:
                update_values["error_message"] = error_message
            if status == "completed":
                update_values["completed_at"] = datetime.now()

            await db.execute(
                update(TodoListSession)
                .where(TodoListSession.session_id == session_id)
                .values(**update_values)
            )
            await db.commit()

            logger.info(f"更新会话状态: {session_id} -> {status}")

    async def add_step(
        self,
        session_id: str,
        step_order: int,
        step_type: str,
        description: str,
        details: dict = None,
        sub_steps: list = None,
    ) -> TodoListStepResponse:
        """添加TODO LIST步骤

        Args:
            session_id: 会话ID
            step_order: 步骤顺序
            step_type: 步骤类型
            description: 步骤描述
            details: 步骤详细信息
            sub_steps: 子步骤列表（用于test_step类型）

        Returns:
            TodoListStepResponse: 创建的步骤信息
        """
        step_id = str(uuid.uuid4())

        async with get_db() as db:
            step = TodoListStep(
                step_id=step_id,
                session_id=session_id,
                step_order=step_order,
                step_type=step_type,
                description=description,
                details=details,
                sub_steps=sub_steps,
                status="pending",
            )
            db.add(step)

            # 更新会话的总步骤数
            await db.execute(
                update(TodoListSession)
                .where(TodoListSession.session_id == session_id)
                .values(total_steps=step_order)
            )

            await db.commit()
            await db.refresh(step)

            logger.info(f"添加TODO步骤: {step_id}, 顺序: {step_order}, 类型: {step_type}")

            return await self._step_to_response(step)

    async def update_step_status(
        self,
        step_id: str,
        status: str,
        result: str = None,
        error_message: str = None,
    ):
        """更新步骤状态

        Args:
            step_id: 步骤ID
            status: 新状态
            result: 执行结果
            error_message: 错误消息
        """
        async with get_db() as db:
            update_values = {"status": status}
            if result is not None:
                update_values["result"] = result
            if error_message is not None:
                update_values["error_message"] = error_message
            if status == "in_progress":
                update_values["started_at"] = datetime.now()
            if status in ["completed", "failed", "skipped"]:
                update_values["completed_at"] = datetime.now()

            await db.execute(
                update(TodoListStep).where(TodoListStep.step_id == step_id).values(**update_values)
            )
            await db.commit()

            logger.info(f"更新步骤状态: {step_id} -> {status}")

    async def update_step_sub_steps(
        self,
        step_id: str,
        sub_steps: list
    ):
        """更新步骤的子步骤列表

        Args:
            step_id: 步骤ID
            sub_steps: 更新后的子步骤列表（包含执行状态）
        """
        async with get_db() as db:
            await db.execute(
                update(TodoListStep).where(TodoListStep.step_id == step_id).values(sub_steps=sub_steps)
            )
            await db.commit()

            logger.info(f"更新步骤子步骤: {step_id}, 子步骤数: {len(sub_steps)}")

    async def get_session_steps(self, session_id: str) -> List[TodoListStepResponse]:
        """获取会话的所有步骤

        Args:
            session_id: 会话ID

        Returns:
            List[TodoListStepResponse]: 步骤列表
        """
        async with get_db() as db:
            result = await db.execute(
                select(TodoListStep)
                .where(TodoListStep.session_id == session_id)
                .order_by(TodoListStep.step_order)
            )
            steps = result.scalars().all()

            return [await self._step_to_response(step) for step in steps]

    async def get_next_pending_step(self, session_id: str) -> Optional[TodoListStepResponse]:
        """获取下一个待执行的步骤

        Args:
            session_id: 会话ID

        Returns:
            TodoListStepResponse: 下一个待执行步骤,如果没有则返回None
        """
        async with get_db() as db:
            result = await db.execute(
                select(TodoListStep)
                .where(TodoListStep.session_id == session_id, TodoListStep.status == "pending")
                .order_by(TodoListStep.step_order)
                .limit(1)
            )
            step = result.scalar_one_or_none()

            if not step:
                return None

            return await self._step_to_response(step)

    async def get_step_by_order(
        self, session_id: str, step_order: int
    ) -> Optional[TodoListStepResponse]:
        """根据顺序获取步骤

        Args:
            session_id: 会话ID
            step_order: 步骤顺序

        Returns:
            TodoListStepResponse: 步骤信息,如果不存在返回None
        """
        async with get_db() as db:
            result = await db.execute(
                select(TodoListStep).where(
                    TodoListStep.session_id == session_id,
                    TodoListStep.step_order == step_order,
                )
            )
            step = result.scalar_one_or_none()

            if not step:
                return None

            return await self._step_to_response(step)

    async def _session_to_response(
        self, db: AsyncSession, session: TodoListSession
    ) -> TodoListSessionResponse:
        """将数据库会话对象转换为响应模型"""
        steps_result = await db.execute(
            select(TodoListStep)
            .where(TodoListStep.session_id == session.session_id)
            .order_by(TodoListStep.step_order)
        )
        steps = steps_result.scalars().all()

        return TodoListSessionResponse(
            id=session.id,
            session_id=session.session_id,
            user_instruction=session.user_instruction,
            current_page=session.current_page,
            status=session.status,
            current_step_index=session.current_step_index,
            total_steps=session.total_steps,
            error_message=session.error_message,
            created_at=session.created_at.isoformat(),
            updated_at=session.updated_at.isoformat(),
            completed_at=session.completed_at.isoformat() if session.completed_at else None,
            steps=[await self._step_to_response(step) for step in steps],
        )

    async def _step_to_response(self, step: TodoListStep) -> TodoListStepResponse:
        """将数据库步骤对象转换为响应模型"""
        return TodoListStepResponse(
            id=step.id,
            step_id=step.step_id,
            step_order=step.step_order,
            step_type=step.step_type,
            description=step.description,
            details=step.details,
            sub_steps=step.sub_steps,
            status=step.status,
            result=step.result,
            error_message=step.error_message,
            started_at=step.started_at.isoformat() if step.started_at else None,
            completed_at=step.completed_at.isoformat() if step.completed_at else None,
            created_at=step.created_at.isoformat(),
            updated_at=step.updated_at.isoformat(),
        )


# 全局管理器实例（将在main.py中注入）
todo_list_manager: TodoListManager = None  # type: ignore


def set_todo_list_manager(manager: TodoListManager):
    """设置TODO LIST管理器实例"""
    global todo_list_manager
    todo_list_manager = manager
