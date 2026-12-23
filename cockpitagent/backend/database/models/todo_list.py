"""TODO LIST相关模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Integer, String, Text, TIMESTAMP, ForeignKey, Boolean, JSON
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class TodoListSession(Base):
    """TODO LIST会话表 - 存储每次用户指令创建的TODO会话"""

    __tablename__ = "todo_list_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    user_instruction: Mapped[str] = mapped_column(Text, nullable=False)
    current_page: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="in_progress",  # in_progress, completed, failed, cancelled
    )
    current_step_index: Mapped[int] = mapped_column(Integer, default=0)
    total_steps: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)

    def __repr__(self) -> str:
        return f"<TodoListSession(id={self.id}, session_id={self.session_id}, status={self.status})>"


class TodoListStep(Base):
    """TODO LIST步骤表 - 存储每个步骤的详细信息"""

    __tablename__ = "todo_list_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    step_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("todo_list_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)  # 执行顺序，从1开始
    step_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )  # page_recognition, task_planning, click_component, wait, verify, test_step, etc.
    description: Mapped[str] = mapped_column(Text, nullable=False)  # 步骤描述（用于显示）
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)  # 步骤详细信息（JSON格式）
    sub_steps: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)  # 子步骤列表（用于test_step类型）
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="pending",  # pending, in_progress, completed, failed, skipped
    )
    result: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # 执行结果
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<TodoListStep(id={self.id}, step_id={self.step_id}, step_order={self.step_order}, status={self.status})>"
