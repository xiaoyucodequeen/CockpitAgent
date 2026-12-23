"""提示词模板管理器

支持数据库加载 + 内存缓存 + 热加载
"""
import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select

from database import get_db
from database.models.prompt_template import PromptTemplate
from prompt_defaults import DEFAULT_PROMPT_TEMPLATES

logger = logging.getLogger(__name__)


class PromptTemplateManager:
    """提示词模板管理器

    支持从数据库加载用户自定义模板，自动回退到硬编码默认值。
    使用内存缓存减少数据库查询，支持热加载。
    """

    def __init__(self, refresh_interval: int = 60):
        self._cache: dict[str, str] = {}
        self._last_refresh: Optional[datetime] = None
        self._refresh_interval = refresh_interval

    def get_template_sync(self, name: str) -> Optional[str]:
        """同步获取模板内容（用于 Agent 创建等同步上下文）

        从同步缓存读取，如果缓存中没有则回退到默认值。
        在 lifespan 启动时会预加载所有模板到缓存。

        Args:
            name: 模板唯一标识名

        Returns:
            模板内容字符串，如果不存在返回 None
        """
        # 1. 尝试从同步缓存获取
        if name in self._cache:
            return self._cache[name]

        # 2. 回退到默认值
        default = DEFAULT_PROMPT_TEMPLATES.get(name)
        if default:
            logger.debug(f"模板 {name} 未在缓存中，使用默认值")
            return default["content"]

        logger.error(f"模板 {name} 未找到，且无默认值")
        return None

    def _needs_refresh(self) -> bool:
        """检查缓存是否需要刷新"""
        if not self._last_refresh:
            return True
        return datetime.now() - self._last_refresh > timedelta(seconds=self._refresh_interval)

    async def _refresh_cache(self):
        """从数据库刷新缓存"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PromptTemplate).where(PromptTemplate.is_active == True)
                )
                templates = result.scalars().all()
                self._cache = {t.name: t.template_content for t in templates}
                self._last_refresh = datetime.now()
                logger.info(f"提示词模板缓存已刷新，共 {len(self._cache)} 个模板")
        except Exception as e:
            logger.error(f"刷新提示词模板缓存失败: {e}")

    async def get_template(self, name: str) -> Optional[str]:
        """获取模板内容

        优先从缓存加载，缓存过期则刷新。如果数据库中不存在，回退到默认值。

        Args:
            name: 模板唯一标识名

        Returns:
            模板内容字符串，如果不存在返回 None
        """
        if self._needs_refresh():
            await self._refresh_cache()

        # 1. 尝试从缓存获取
        if name in self._cache:
            return self._cache[name]

        # 2. 尝试从数据库直接获取（可能缓存刷新时漏掉）
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PromptTemplate).where(
                        PromptTemplate.name == name,
                        PromptTemplate.is_active == True
                    )
                )
                template = result.scalar_one_or_none()
                if template:
                    self._cache[name] = template.template_content
                    return template.template_content
        except Exception as e:
            logger.error(f"从数据库获取模板 {name} 失败: {e}")

        # 3. 回退到默认值
        default = DEFAULT_PROMPT_TEMPLATES.get(name)
        if default:
            logger.warning(f"模板 {name} 未在数据库中找到，使用默认值")
            return default["content"]

        logger.error(f"模板 {name} 未找到，且无默认值")
        return None

    async def get_all_templates(self, category: Optional[str] = None) -> list[dict]:
        """获取所有模板列表（用于前端展示）

        Args:
            category: 可选的分类筛选

        Returns:
            模板列表，每个模板包含 id, name, display_name, description, category, is_active, updated_at
        """
        try:
            async with get_db() as db:
                query = select(PromptTemplate)
                if category:
                    query = query.where(PromptTemplate.category == category)
                result = await db.execute(query.order_by(PromptTemplate.category, PromptTemplate.name))
                templates = result.scalars().all()
                return [
                    {
                        "id": t.id,
                        "name": t.name,
                        "display_name": t.display_name,
                        "description": t.description,
                        "category": t.category,
                        "variables": t.variables,
                        "is_active": t.is_active,
                        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                    }
                    for t in templates
                ]
        except Exception as e:
            logger.error(f"获取模板列表失败: {e}")
            return []

    async def get_template_detail(self, name: str) -> Optional[dict]:
        """获取单个模板的完整详情"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PromptTemplate).where(PromptTemplate.name == name)
                )
                template = result.scalar_one_or_none()
                if template:
                    return {
                        "id": template.id,
                        "name": template.name,
                        "display_name": template.display_name,
                        "description": template.description,
                        "category": template.category,
                        "template_content": template.template_content,
                        "variables": template.variables,
                        "is_active": template.is_active,
                        "created_at": template.created_at.isoformat() if template.created_at else None,
                        "updated_at": template.updated_at.isoformat() if template.updated_at else None,
                    }

                # 数据库中没有，返回默认值信息
                default = DEFAULT_PROMPT_TEMPLATES.get(name)
                if default:
                    return {
                        "name": name,
                        "display_name": default["display_name"],
                        "description": default["description"],
                        "category": default["category"],
                        "template_content": default["content"],
                        "variables": default["variables"],
                        "is_active": True,
                        "is_default": True,
                    }
                return None
        except Exception as e:
            logger.error(f"获取模板详情 {name} 失败: {e}")
            return None

    async def update_template(self, name: str, content: str) -> bool:
        """更新模板内容

        Args:
            name: 模板唯一标识名
            content: 新的模板内容

        Returns:
            是否更新成功
        """
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PromptTemplate).where(PromptTemplate.name == name)
                )
                template = result.scalar_one_or_none()

                if template:
                    template.template_content = content
                else:
                    # 不存在则创建，使用默认值中的元数据
                    default = DEFAULT_PROMPT_TEMPLATES.get(name)
                    if not default:
                        logger.error(f"无法创建模板 {name}：无默认值信息")
                        return False

                    template = PromptTemplate(
                        name=name,
                        display_name=default["display_name"],
                        description=default["description"],
                        category=default["category"],
                        template_content=content,
                        variables=default["variables"],
                        is_active=True,
                    )
                    db.add(template)

                await db.commit()
                # 立即失效缓存
                self._cache.pop(name, None)
                logger.info(f"模板 {name} 已更新")
                return True
        except Exception as e:
            logger.error(f"更新模板 {name} 失败: {e}")
            return False

    async def reset_to_default(self, name: str) -> bool:
        """重置模板为默认值

        Args:
            name: 模板唯一标识名

        Returns:
            是否重置成功
        """
        default = DEFAULT_PROMPT_TEMPLATES.get(name)
        if not default:
            logger.error(f"无法重置模板 {name}：无默认值")
            return False

        return await self.update_template(name, default["content"])

    async def invalidate_cache(self, name: Optional[str] = None):
        """使缓存失效

        Args:
            name: 特定模板名，如果为 None 则清空全部缓存
        """
        if name:
            self._cache.pop(name, None)
            logger.debug(f"模板缓存已失效: {name}")
        else:
            self._cache.clear()
            self._last_refresh = None
            logger.debug("全部模板缓存已清空")

    async def initialize_defaults(self):
        """首次运行：将默认模板写入数据库

        如果数据库中已存在同名模板，则跳过（保留用户自定义）。
        """
        try:
            async with get_db() as db:
                created_count = 0
                for name, data in DEFAULT_PROMPT_TEMPLATES.items():
                    result = await db.execute(
                        select(PromptTemplate).where(PromptTemplate.name == name)
                    )
                    if not result.scalar_one_or_none():
                        template = PromptTemplate(
                            name=name,
                            display_name=data["display_name"],
                            description=data["description"],
                            category=data["category"],
                            template_content=data["content"],
                            variables=data["variables"],
                            is_active=True,
                        )
                        db.add(template)
                        created_count += 1

                await db.commit()
                if created_count > 0:
                    logger.info(f"已初始化 {created_count} 个默认提示词模板")
                else:
                    logger.info("所有默认提示词模板已存在，跳过初始化")
        except Exception as e:
            logger.error(f"初始化默认提示词模板失败: {e}")

    def get_categories(self) -> list[str]:
        """获取所有分类列表"""
        categories = set()
        for data in DEFAULT_PROMPT_TEMPLATES.values():
            categories.add(data["category"])
        return sorted(categories)


# 全局单例
_template_manager: Optional[PromptTemplateManager] = None


def get_prompt_template_manager() -> PromptTemplateManager:
    """获取提示词模板管理器单例"""
    global _template_manager
    if _template_manager is None:
        _template_manager = PromptTemplateManager()
    return _template_manager
