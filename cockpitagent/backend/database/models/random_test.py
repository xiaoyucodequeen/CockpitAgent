"""随机测试相关模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Integer, String, Text, TIMESTAMP, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class RandomTestTask(Base):
    """随机测试任务表"""

    __tablename__ = "random_test_tasks"

    task_id: Mapped[str] = mapped_column(String(255), primary_key=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)  # 任务名称（自动生成）
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # 任务描述
    mode: Mapped[str] = mapped_column(String(50), nullable=False)  # duration, steps
    duration: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 时长模式（分钟）
    steps: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 步数模式
    black_screen_check_interval: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(50), default="saved", nullable=False
    )  # saved, pending, running, completed, failed, cancelled
    current_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_execution_steps: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON格式的步骤记录
    last_execution_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)  # 最后执行时间
    total_executions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 总执行次数
    replay_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # 复现状态：idle, running
    replay_current_step: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 当前复现到第几步
    replay_total_steps: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 复现总步数
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<RandomTestTask(task_id={self.task_id}, name={self.name}, status={self.status}, current_steps={self.current_steps})>"


class RandomTestLog(Base):
    """随机测试日志表"""

    __tablename__ = "random_test_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("random_test_tasks.task_id", ondelete="CASCADE"), nullable=False, index=True
    )
    log_level: Mapped[str] = mapped_column(String(20), nullable=False)  # INFO, WARNING, ERROR
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("idx_random_test_logs_task_id_created", "task_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<RandomTestLog(id={self.id}, task_id={self.task_id}, level={self.log_level})>"
