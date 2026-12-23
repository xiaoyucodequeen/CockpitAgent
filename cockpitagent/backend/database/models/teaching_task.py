"""示教录制任务数据模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import String, Integer, Text, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class TeachingTask(Base):
    """示教录制任务表"""

    __tablename__ = "teaching_tasks"

    id: Mapped[str] = mapped_column(String(255), primary_key=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    initial_screen_state: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    steps: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    total_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_execution_task_id: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<TeachingTask(id={self.id}, name={self.name}, total_steps={self.total_steps})>"
