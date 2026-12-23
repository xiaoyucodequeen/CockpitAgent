"""提示词模板模型

用于存储可自定义的 AI Agent 提示词模板
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, Integer, String, Text, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from database.base import Base


class PromptTemplate(Base):
    """提示词模板表

    存储所有 AI Agent 的系统提示词模板，支持用户自定义修改。
    """

    __tablename__ = "prompt_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True,
        comment="唯一标识，如 screen_state_agent, llm_test_system"
    )
    display_name: Mapped[str] = mapped_column(
        String(200), nullable=False,
        comment="前端显示名称，如 屏幕状态分析系统提示词"
    )
    description: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True,
        comment="用途说明"
    )
    category: Mapped[str] = mapped_column(
        String(50), nullable=False, default="system",
        comment="分类: system/测试提示词/标注提示词"
    )
    template_content: Mapped[str] = mapped_column(
        Text, nullable=False,
        comment="提示词模板内容，支持 {variable} 占位符"
    )
    variables: Mapped[list] = mapped_column(
        JSON, default=list,
        comment="模板变量列表，如 ['tool_json', 'context_text']"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False,
        comment="是否启用"
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<PromptTemplate(name={self.name}, category={self.category})>"
