"""屏幕 Bbox 相关模型"""
from datetime import datetime

from sqlalchemy import Integer, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class ScreenBbox(Base):
    """屏幕边界框表

    存储不同分辨率下的屏幕边界框坐标
    """

    __tablename__ = "screen_bbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # 960x720 分辨率坐标
    x_960: Mapped[int] = mapped_column(Integer, nullable=False)
    y_720: Mapped[int] = mapped_column(Integer, nullable=False)
    width_960: Mapped[int] = mapped_column(Integer, nullable=False)
    height_720: Mapped[int] = mapped_column(Integer, nullable=False)

    # 4000x3000 分辨率坐标
    x_4000: Mapped[int] = mapped_column(Integer, nullable=False)
    y_3000: Mapped[int] = mapped_column(Integer, nullable=False)
    width_4000: Mapped[int] = mapped_column(Integer, nullable=False)
    height_3000: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<ScreenBbox(id={self.id}, x_960={self.x_960}, y_720={self.y_720})>"
