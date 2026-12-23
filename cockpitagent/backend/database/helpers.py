"""数据库操作辅助函数

提供常用的 CRUD 操作和类型转换
"""
from datetime import datetime
from typing import TypeVar, Generic, Type, Optional, List, Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select, update, delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase

from database.base import get_db

T = TypeVar("T", bound=DeclarativeBase)
SchemaT = TypeVar("SchemaT", bound=BaseModel)


class ORMCrud(Generic[T]):
    """通用 ORM CRUD 操作类

    用法:
        # 创建一个针对 User 模型的 CRUD 助手
        user_crud = ORMCrud(User)

        # 查询
        user = await user_crud.get_by_id(db, 1)
        users = await user_crud.get_all(db, limit=10)

        # 创建
        new_user = await user_crud.create(db, UserSchema(name="Alice"))
    """

    def __init__(self, model: Type[T]):
        """
        Args:
            model: SQLAlchemy ORM 模型类
        """
        self.model = model

    async def get_by_id(self, db: AsyncSession, id_value: Any) -> Optional[T]:
        """根据主键查询单条记录

        Args:
            db: 数据库会话
            id_value: 主键值

        Returns:
            模型实例或 None
        """
        # 获取主键列名
        pk_name = self.model.__table__.primary_key.columns.keys()[0]
        result = await db.execute(
            select(self.model).where(getattr(self.model, pk_name) == id_value)
        )
        return result.scalar_one_or_none()

    async def get_all(
        self,
        db: AsyncSession,
        limit: int = None,
        offset: int = None,
        order_by: Any = None,
        **filters
    ) -> List[T]:
        """查询多条记录

        Args:
            db: 数据库会话
            limit: 限制返回数量
            offset: 偏移量
            order_by: 排序字段
            **filters: 过滤条件（如 name="Alice"）

        Returns:
            模型实例列表
        """
        query = select(self.model)

        # 应用过滤条件
        for key, value in filters.items():
            if hasattr(self.model, key):
                query = query.where(getattr(self.model, key) == value)

        # 应用排序
        if order_by is not None:
            query = query.order_by(order_by)

        # 应用分页
        if offset is not None:
            query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)

        result = await db.execute(query)
        return list(result.scalars().all())

    async def create(self, db: AsyncSession, obj: T) -> T:
        """创建新记录

        Args:
            db: 数据库会话
            obj: 模型实例

        Returns:
            创建的模型实例
        """
        db.add(obj)
        await db.flush()
        await db.refresh(obj)
        return obj

    async def update(self, db: AsyncSession, id_value: Any, **kwargs) -> Optional[T]:
        """更新记录

        Args:
            db: 数据库会话
            id_value: 主键值
            **kwargs: 要更新的字段

        Returns:
            更新后的模型实例或 None
        """
        obj = await self.get_by_id(db, id_value)
        if not obj:
            return None

        for key, value in kwargs.items():
            if hasattr(obj, key):
                setattr(obj, key, value)

        await db.flush()
        await db.refresh(obj)
        return obj

    async def delete(self, db: AsyncSession, id_value: Any) -> bool:
        """删除记录

        Args:
            db: 数据库会话
            id_value: 主键值

        Returns:
            是否删除成功
        """
        pk_name = self.model.__table__.primary_key.columns.keys()[0]
        result = await db.execute(
            delete(self.model).where(getattr(self.model, pk_name) == id_value)
        )
        return result.rowcount > 0

    async def count(self, db: AsyncSession, **filters) -> int:
        """统计记录数

        Args:
            db: 数据库会话
            **filters: 过滤条件

        Returns:
            记录数量
        """
        query = select(func.count(getattr(self.model, self.model.__table__.primary_key.columns.keys()[0])))

        for key, value in filters.items():
            if hasattr(self.model, key):
                query = query.where(getattr(self.model, key) == value)

        result = await db.execute(query)
        return result.scalar() or 0

    async def exists(self, db: AsyncSession, **filters) -> bool:
        """检查记录是否存在

        Args:
            db: 数据库会话
            **filters: 过滤条件

        Returns:
            是否存在
        """
        return await self.count(db, **filters) > 0

    async def get_or_create(
        self, db: AsyncSession, defaults: dict = None, **kwargs
    ) -> tuple[T, bool]:
        """获取记录，不存在则创建

        Args:
            db: 数据库会话
            defaults: 创建时的默认字段
            **kwargs: 查询条件

        Returns:
            (模型实例, 是否创建)
        """
        # 先尝试查询
        result = await db.execute(select(self.model).filter_by(**kwargs))
        obj = result.scalar_one_or_none()

        if obj:
            return obj, False

        # 不存在则创建
        create_data = {**kwargs, **(defaults or {})}
        obj = self.model(**create_data)
        db.add(obj)
        await db.flush()
        await db.refresh(obj)
        return obj, True


def model_to_dict(model: Optional[T], exclude: set = None) -> Optional[dict]:
    """将 ORM 模型转换为字典

    Args:
        model: SQLAlchemy 模型实例
        exclude: 要排除的字段集合

    Returns:
        序列化后的字典或 None
    """
    if model is None:
        return None

    exclude = exclude or set()
    result = {}

    for column in model.__table__.columns:
        col_name = column.name
        if col_name in exclude:
            continue

        value = getattr(model, col_name)
        # 将 datetime 转换为 ISO 格式字符串
        if isinstance(value, datetime):
            result[col_name] = value.isoformat()
        else:
            result[col_name] = value

    return result
