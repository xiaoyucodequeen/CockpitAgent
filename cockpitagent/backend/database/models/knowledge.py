"""知识库相关模型"""
from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    ARRAY,
    BigInteger,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    String,
    Text,
    TIMESTAMP,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class KnowledgeDevice(Base):
    """设备表（物理车机隔离）

    每辆被测车机作为一个独立 device，UOG 数据按 device_id 隔离。
    """

    __tablename__ = "knowledge_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgeDevice(id={self.id}, device_id={self.device_id}, device_name={self.device_name})>"


class KnowledgeSystemInfo(Base):
    """系统信息表"""

    __tablename__ = "knowledge_system_info"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    system_name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgeSystemInfo(id={self.id}, system_name={self.system_name}, version={self.version})>"


class KnowledgePage(Base):
    """页面表"""

    __tablename__ = "knowledge_pages"
    __table_args__ = (
        UniqueConstraint("page_id", "device_id", name="uq_knowledge_pages_page_device"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(255), nullable=False, default="default", index=True
    )
    page_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    page_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    screenshot_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgePage(id={self.id}, page_id={self.page_id}, page_name={self.page_name})>"


class KnowledgeElement(Base):
    """元素表"""

    __tablename__ = "knowledge_elements"
    __table_args__ = (
        UniqueConstraint("element_id", "device_id", name="uq_knowledge_elements_element_device"),
        ForeignKeyConstraint(
            ["page_id", "device_id"],
            ["knowledge_pages.page_id", "knowledge_pages.device_id"],
            name="fk_knowledge_elements_page_device",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(255), nullable=False, default="default", index=True
    )
    element_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    page_id: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    display_text: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    position: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    function: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgeElement(id={self.id}, element_id={self.element_id}, page_id={self.page_id}, type={self.type})>"


class KnowledgeTransition(Base):
    """转换表"""

    __tablename__ = "knowledge_transitions"
    __table_args__ = (
        UniqueConstraint("transition_id", "device_id", name="uq_knowledge_transitions_transition_device"),
        UniqueConstraint("device_id", "source_page_id", "target_page_id", "trigger_element_id", name="uq_knowledge_transitions_device_src_tgt_elem"),
        ForeignKeyConstraint(
            ["source_page_id", "device_id"],
            ["knowledge_pages.page_id", "knowledge_pages.device_id"],
            name="fk_knowledge_transitions_source_page_device",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["target_page_id", "device_id"],
            ["knowledge_pages.page_id", "knowledge_pages.device_id"],
            name="fk_knowledge_transitions_target_page_device",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(255), nullable=False, default="default", index=True
    )
    transition_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_page_id: Mapped[str] = mapped_column(String(255), nullable=False)
    trigger_element_id: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    target_page_id: Mapped[str] = mapped_column(String(255), nullable=False)
    condition: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    feedback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgeTransition(id={self.id}, source_page_id={self.source_page_id}, target_page_id={self.target_page_id})>"


class KnowledgePageScreenshot(Base):
    """页面截图与预计算特征表

    一个页面可有多张截图（白天/夜间/弹窗等变体）。
    screenshot_bytes 存原图 JPEG (~90-100KB)。
    gray_thumbnail 不存 DB，运行时从 screenshot_bytes decode + resize 生成。
    """

    __tablename__ = "knowledge_page_screenshots"
    __table_args__ = (
        UniqueConstraint("device_id", "page_id", "image_hash", name="uq_kps_page_image"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(100), index=True, default="default")
    page_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    image_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    screenshot_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    phash: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    dhash: Mapped[str] = mapped_column(Text, index=True, nullable=False)
    orb_descriptor: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)

    tags: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_reference: Mapped[bool] = mapped_column(default=False)
    source: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # exploration/manual/fallback
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<KnowledgePageScreenshot(id={self.id}, page_id={self.page_id}, image_hash={self.image_hash[:16]}...)>"
