"""测试设置相关模型"""
from datetime import datetime

from sqlalchemy import Boolean, Integer, String, TIMESTAMP, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class TestSettings(Base):
    """测试设置表

    单行表，只存储一条记录（id=1）
    """

    __tablename__ = "test_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1, autoincrement=False)
    exit_on_error: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    debug_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bus_verification_on_teaching: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    brake_duration: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    check_black_screen_each_step: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )  # 是否每步检查黑屏
    use_roi_for_ai_test: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )  # AI测试是否使用ROI裁剪
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="single_row_check"),
    )

    def __repr__(self) -> str:
        return f"<TestSettings(id={self.id}, exit_on_error={self.exit_on_error}, debug_mode={self.debug_mode})>"
