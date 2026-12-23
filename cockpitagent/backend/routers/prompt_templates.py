"""提示词模板管理路由"""
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from database import get_db
from database.models.prompt_template import PromptTemplate
from managers.prompt_template_manager import get_prompt_template_manager
from prompt_defaults import DEFAULT_PROMPT_TEMPLATES

router = APIRouter(prefix="/api/prompt-templates", tags=["prompt-templates"])
logger = logging.getLogger(__name__)


# ===== Pydantic 请求/响应模型 =====

class PromptTemplateUpdateRequest(BaseModel):
    """更新模板请求"""
    template_content: str = Field(..., description="模板内容")


class PromptTemplateDetailResponse(BaseModel):
    """模板详情响应"""
    success: bool = Field(...)
    id: Optional[int] = Field(None)
    name: str = Field(...)
    display_name: str = Field(...)
    description: Optional[str] = Field(None)
    category: str = Field(...)
    template_content: str = Field(...)
    variables: list = Field(default_factory=list)
    is_active: bool = Field(True)
    is_default: bool = Field(False)
    created_at: Optional[str] = Field(None)
    updated_at: Optional[str] = Field(None)


class PromptTemplateListItem(BaseModel):
    """模板列表项"""
    id: Optional[int] = Field(None)
    name: str = Field(...)
    display_name: str = Field(...)
    description: Optional[str] = Field(None)
    category: str = Field(...)
    variables: list = Field(default_factory=list)
    is_active: bool = Field(True)
    updated_at: Optional[str] = Field(None)


class PromptTemplateListResponse(BaseModel):
    """模板列表响应"""
    success: bool = Field(...)
    templates: list[PromptTemplateListItem] = Field(default_factory=list)
    message: Optional[str] = Field(None)


class PromptTemplateCategoriesResponse(BaseModel):
    """分类列表响应"""
    success: bool = Field(...)
    categories: list[str] = Field(default_factory=list)


class SimpleResponse(BaseModel):
    """简单响应"""
    success: bool = Field(...)
    message: Optional[str] = Field(None)


# ===== API 端点 =====

@router.get("/", response_model=PromptTemplateListResponse)
async def list_prompt_templates(category: Optional[str] = None):
    """列出所有提示词模板

    Args:
        category: 可选的分类筛选参数
    """
    try:
        manager = get_prompt_template_manager()
        templates = await manager.get_all_templates(category=category)
        return PromptTemplateListResponse(
            success=True,
            templates=[
                PromptTemplateListItem(
                    id=t.get("id"),
                    name=t["name"],
                    display_name=t["display_name"],
                    description=t.get("description"),
                    category=t["category"],
                    variables=t.get("variables", []),
                    is_active=t.get("is_active", True),
                    updated_at=t.get("updated_at"),
                )
                for t in templates
            ]
        )
    except Exception as e:
        logger.error(f"获取模板列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/categories", response_model=PromptTemplateCategoriesResponse)
async def list_categories():
    """获取所有分类列表"""
    try:
        manager = get_prompt_template_manager()
        categories = manager.get_categories()
        return PromptTemplateCategoriesResponse(success=True, categories=categories)
    except Exception as e:
        logger.error(f"获取分类列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{name}", response_model=PromptTemplateDetailResponse)
async def get_prompt_template(name: str):
    """获取单个模板详情

    Args:
        name: 模板唯一标识名
    """
    try:
        manager = get_prompt_template_manager()
        detail = await manager.get_template_detail(name)

        if not detail:
            raise HTTPException(status_code=404, detail=f"模板 {name} 不存在")

        return PromptTemplateDetailResponse(
            success=True,
            id=detail.get("id"),
            name=detail["name"],
            display_name=detail["display_name"],
            description=detail.get("description"),
            category=detail["category"],
            template_content=detail["template_content"],
            variables=detail.get("variables", []),
            is_active=detail.get("is_active", True),
            is_default=detail.get("is_default", False),
            created_at=detail.get("created_at"),
            updated_at=detail.get("updated_at"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取模板 {name} 失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{name}", response_model=SimpleResponse)
async def update_prompt_template(name: str, request: PromptTemplateUpdateRequest):
    """更新模板内容

    Args:
        name: 模板唯一标识名
        request: 更新请求
    """
    try:
        # 验证模板名是否存在于默认值中（防止随意创建）
        if name not in DEFAULT_PROMPT_TEMPLATES:
            raise HTTPException(status_code=400, detail=f"未知的模板名: {name}")

        manager = get_prompt_template_manager()
        success = await manager.update_template(name, request.template_content)

        if success:
            return SimpleResponse(success=True, message="模板已更新")
        else:
            raise HTTPException(status_code=500, detail="更新失败")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新模板 {name} 失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{name}/reset", response_model=SimpleResponse)
async def reset_prompt_template(name: str):
    """重置模板为默认值

    Args:
        name: 模板唯一标识名
    """
    try:
        if name not in DEFAULT_PROMPT_TEMPLATES:
            raise HTTPException(status_code=400, detail=f"未知的模板名: {name}")

        manager = get_prompt_template_manager()
        success = await manager.reset_to_default(name)

        if success:
            return SimpleResponse(success=True, message="模板已重置为默认值")
        else:
            raise HTTPException(status_code=500, detail="重置失败")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"重置模板 {name} 失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
