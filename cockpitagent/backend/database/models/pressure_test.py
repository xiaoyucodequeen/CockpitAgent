"""压力测试相关模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Integer, String, Text, TIMESTAMP, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class PressureTestTask(Base):
    """压力测试任务表"""

    __tablename__ = "pressure_test_tasks"

    task_id: Mapped[str] = mapped_column(String(255), primary_key=True, nullable=False)
    session_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    loop_count: Mapped[int] = mapped_column(Integer, nullable=False)
    verification_strategy: Mapped[str] = mapped_column(String(50), nullable=False)
    async_verification: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(50), default="pending", nullable=False
    )  # pending, running, completed, failed
    current_loop: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_loops: Mapped[int] = mapped_column(Integer, nullable=False)
    current_step: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_steps: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<PressureTestTask(task_id={self.task_id}, status={self.status}, current_loop={self.current_loop}/{self.total_loons})>"


class PressureTestLog(Base):
    """压力测试日志表"""

    __tablename__ = "pressure_test_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("pressure_test_tasks.task_id", ondelete="CASCADE"), nullable=False, index=True
    )
    log_level: Mapped[str] = mapped_column(String(20), nullable=False)  # INFO, WARNING, ERROR
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("idx_pressure_test_logs_task_id_created", "task_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<PressureTestLog(id={self.id}, task_id={self.task_id}, level={self.log_level})>"
