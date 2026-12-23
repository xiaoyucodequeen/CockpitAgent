"""页面特征存储 (Page Feature Store)

提供 KnowledgePageScreenshot 的异步读写接口，供 CVPageMatcher 和 UOGRecorder 使用。
"""
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.knowledge import KnowledgePageScreenshot

logger = logging.getLogger(__name__)


@dataclass
class PageFeatureRecord:
    """内存中的页面特征记录"""

    page_id: str
    device_id: str
    phash: int
    dhash: int
    orb_descriptor: Optional[bytes]  # np.ndarray serialized
    screenshot_bytes: bytes  # JPEG, ~90-100KB
    tags: Optional[str]
    is_reference: bool
    source: Optional[str]
    created_at: Optional[datetime] = None

    def get_tags_list(self) -> Optional[List[str]]:
        """将逗号分隔的 tags 字符串解析为列表"""
        if not self.tags:
            return None
        return [t.strip() for t in self.tags.split(",") if t.strip()]


class PageFeatureStore:
    """异步页面特征存储

    职责：
    - 保存截图 + 预计算特征到 PostgreSQL
    - 按 device_id / page_id 加载特征
    - 支持冷启动全库加载和候选集过滤加载
    """

    def __init__(self, db_session_factory):
        self.db_session_factory = db_session_factory

    @staticmethod
    def _compute_image_hash(frame: bytes) -> str:
        """计算图片内容哈希（SHA-256 前 16 字节 hex）"""
        return hashlib.sha256(frame).hexdigest()[:32]

    @staticmethod
    def _serialize_orb_descriptor(desc) -> Optional[bytes]:
        """将 ORB 描述子序列化为 bytes（使用 np.save）"""
        if desc is None or len(desc) == 0:
            return None
        import io

        buf = io.BytesIO()
        np.save(buf, desc)
        return buf.getvalue()

    @staticmethod
    def _deserialize_orb_descriptor(data: Optional[bytes]):
        """从 bytes 反序列化 ORB 描述子"""
        if data is None or len(data) == 0:
            return None
        import io

        buf = io.BytesIO(data)
        return np.load(buf, allow_pickle=False)

    async def save(
        self,
        page_id: str,
        device_id: str,
        frame: bytes,
        features: dict,
        tags: Optional[List[str]] = None,
        is_reference: bool = False,
        source: Optional[str] = None,
    ) -> None:
        """保存截图和预计算特征

        Args:
            page_id: 页面 ID
            device_id: 设备 ID
            frame: 原始截图 JPEG bytes
            features: {"phash": int, "dhash": int, "orb_descriptor": np.ndarray|None}
            tags: 标签列表
            is_reference: 是否作为参考图
            source: 来源（exploration/manual/fallback）
        """
        image_hash = self._compute_image_hash(frame)
        phash = int(features.get("phash", 0))
        dhash = str(int(features.get("dhash", 0)))
        orb_desc = features.get("orb_descriptor")
        orb_bytes = self._serialize_orb_descriptor(orb_desc)
        # tags 列表序列化为逗号分隔字符串，兼容 Text 列
        tags_str = ",".join(tags) if tags else None

        async with self.db_session_factory() as db:
            # 检查是否已存在（device_id, page_id, image_hash 联合唯一）
            result = await db.execute(
                select(KnowledgePageScreenshot).where(
                    KnowledgePageScreenshot.device_id == device_id,
                    KnowledgePageScreenshot.page_id == page_id,
                    KnowledgePageScreenshot.image_hash == image_hash,
                )
            )
            existing = result.scalar_one_or_none()
            if existing:
                # 更新现有记录（覆盖特征和截图）
                existing.screenshot_bytes = frame
                existing.phash = phash
                existing.dhash = dhash
                existing.orb_descriptor = orb_bytes
                existing.tags = tags_str if tags_str is not None else existing.tags
                existing.is_reference = is_reference
                existing.source = source or existing.source
                logger.info(
                    f"[PageFeatureStore] 更新截图 {page_id}/{image_hash[:8]}"
                )
            else:
                db.add(
                    KnowledgePageScreenshot(
                        device_id=device_id,
                        page_id=page_id,
                        image_hash=image_hash,
                        screenshot_bytes=frame,
                        phash=phash,
                        dhash=dhash,
                        orb_descriptor=orb_bytes,
                        tags=tags_str,
                        is_reference=is_reference,
                        source=source,
                    )
                )
                logger.info(
                    f"[PageFeatureStore] 新增截图 {page_id}/{image_hash[:8]}"
                )
            await db.commit()

    async def load_all(self, device_id: str) -> List[PageFeatureRecord]:
        """加载指定设备的所有页面特征（冷启动全库匹配）"""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePageScreenshot).where(
                    KnowledgePageScreenshot.device_id == device_id
                )
            )
            rows = result.scalars().all()
            return [self._row_to_record(row) for row in rows]

    async def load_by_page_ids(
        self, page_ids: List[str], device_id: str
    ) -> List[PageFeatureRecord]:
        """按页面 ID 列表加载特征（候选集过滤匹配）"""
        if not page_ids:
            return []
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePageScreenshot).where(
                    KnowledgePageScreenshot.device_id == device_id,
                    KnowledgePageScreenshot.page_id.in_(page_ids),
                )
            )
            rows = result.scalars().all()
            return [self._row_to_record(row) for row in rows]

    async def load_by_reference(
        self, device_id: str, is_reference: bool = True
    ) -> List[PageFeatureRecord]:
        """加载参考图（is_reference=True）或非参考图"""
        async with self.db_session_factory() as db:
            result = await db.execute(
                select(KnowledgePageScreenshot).where(
                    KnowledgePageScreenshot.device_id == device_id,
                    KnowledgePageScreenshot.is_reference == is_reference,
                )
            )
            rows = result.scalars().all()
            return [self._row_to_record(row) for row in rows]

    def _row_to_record(self, row: KnowledgePageScreenshot) -> PageFeatureRecord:
        return PageFeatureRecord(
            page_id=row.page_id,
            device_id=row.device_id,
            phash=int(row.phash) if row.phash is not None else 0,
            dhash=int(row.dhash) if row.dhash is not None else 0,
            orb_descriptor=row.orb_descriptor,
            screenshot_bytes=row.screenshot_bytes,
            tags=row.tags,
            is_reference=row.is_reference,
            source=row.source,
            created_at=row.created_at,
        )
