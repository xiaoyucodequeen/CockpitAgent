"""标注相关模型"""
from datetime import datetime
from typing import List, Any

from sqlalchemy import Integer, TIMESTAMP, String, Text, JSON
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class AnnotationBbox(Base):
    """可交互元素标注表

    存储图片中所有可交互元素的bbox标注信息
    """

    __tablename__ = "annotation_bbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # 图片信息（base64编码或路径）
    image_data: Mapped[str] = mapped_column(Text, nullable=False, comment="图片数据（base64编码）")

    # 标注数据（JSON格式存储多个bbox）
    # 格式: [{"x1": int, "y1": int, "x2": int, "y2": int, "component_name": str}, ...]
    bboxes: Mapped[List[dict[str, Any]]] = mapped_column(JSON, nullable=False, comment="bbox标注列表（JSON格式）")

    # 页面名称
    page_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="页面名称")

    # 页面特征描述（不超过100个字）
    page_description: Mapped[str] = mapped_column(String(200), nullable=True, comment="页面特征描述（不超过100个字）")

    # 图片尺寸（用于坐标转换）
    image_width: Mapped[int] = mapped_column(Integer, nullable=False, default=1280, comment="图片宽度")
    image_height: Mapped[int] = mapped_column(Integer, nullable=False, default=960, comment="图片高度")

    # 备注信息
    notes: Mapped[str] = mapped_column(String(500), nullable=True, comment="备注信息")

    # 环境标识
    environment: Mapped[str] = mapped_column(
        String(20), nullable=False, default="prod", comment="环境标识: dev 或 prod"
    )

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<AnnotationBbox(id={self.id}, bboxes_count={len(self.bboxes) if isinstance(self.bboxes, list) else 0})>"
