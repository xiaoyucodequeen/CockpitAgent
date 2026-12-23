"""总线协议相关模型"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Integer, String, Text, ForeignKey, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class BusMessage(Base):
    """总线消息表"""

    __tablename__ = "bus_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    is_extended_frame: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_fd: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<BusMessage(id={self.id}, name={self.name})>"


class BusSignal(Base):
    """总线信号表"""

    __tablename__ = "bus_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("bus_messages.id", ondelete="CASCADE"), nullable=False
    )
    bit_length: Mapped[int] = mapped_column(Integer, nullable=False)
    factor: Mapped[str] = mapped_column(String(50), nullable=False)
    is_big_endian: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    offset: Mapped[str] = mapped_column(String(50), nullable=False)
    start_bit: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<BusSignal(id={self.id}, message_id={self.message_id}, name={self.name})>"
