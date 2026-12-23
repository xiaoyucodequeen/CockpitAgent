"""Robot lock database model"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, String, Index, JSON
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class RobotLock(Base):
    """Robot resource lock state for persistence and stale lock detection"""
    __tablename__ = "robot_locks"

    id: Mapped[datetime] = mapped_column(
        DateTime, primary_key=True, server_default=func.now()
    )
    lock_holder: Mapped[str] = mapped_column(String(255), nullable=False)
    lock_type: Mapped[str] = mapped_column(String(50), nullable=False)
    task_info: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    acquired_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("idx_robot_locks_expires_at", "expires_at"),
        Index("idx_robot_locks_holder_type", "lock_holder", "lock_type"),
    )

    def __repr__(self) -> str:
        return f"<RobotLock(id={self.id}, holder={self.lock_holder}, type={self.lock_type})>"

    def to_dict(self):
        """Convert to dictionary for API responses"""
        return {
            "id": self.id.isoformat() if self.id else None,
            "lock_holder": self.lock_holder,
            "lock_type": self.lock_type,
            "acquired_at": self.acquired_at.isoformat() if self.acquired_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "task_info": self.task_info or {}
        }
