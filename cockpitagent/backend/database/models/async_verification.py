"""异步验证相关模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Integer, String, Text, TIMESTAMP, JSON
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class AsyncVerificationQueue(Base):
    """异步验证队列表"""

    __tablename__ = "async_verification_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pressure_test_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)
    expected_screen_state: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(
        String(50), default="pending", nullable=False
    )  # pending, processing, completed, failed
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    processed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    verification_result: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<AsyncVerificationQueue(id={self.id}, pressure_test_id={self.pressure_test_id}, step_index={self.step_index}, status={self.status})>"


class PressureTestStatus(Base):
    """压力测试状态表"""

    __tablename__ = "pressure_test_status"

    pressure_test_id: Mapped[str] = mapped_column(
        String(255), primary_key=True, nullable=False
    )
    has_failure: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    failed_step_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    failure_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<PressureTestStatus(pressure_test_id={self.pressure_test_id}, has_failure={self.has_failure})>"
