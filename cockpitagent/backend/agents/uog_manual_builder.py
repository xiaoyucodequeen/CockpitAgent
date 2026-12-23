"""UOG 手动录入构建器：把人工挑选的截图+手写 manifest 写入知识图谱。

复用与自动探索相同的存储路径（CVPageMatcher 特征 + PageFeatureStore），
绕开 UOGRecorder 的探索期旧逻辑。本轮 device_id 固定 "default"（参数化便于扩展）。
"""
import json, logging, math, re
import asyncio
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from sqlalchemy import select, delete, func

from database.models.knowledge import (
    KnowledgePage, KnowledgeElement, KnowledgeTransition, KnowledgePageScreenshot)
from agents.cv_page_matcher import CVPageMatcher, RES_SIZE
from agents.page_feature_store import PageFeatureStore
from agents.ui_element_detector import detect_ui_elements, _make_element_id, _compute_zone

logger = logging.getLogger(__name__)


class UOGManualBuilder:
    def __init__(self, db_session_factory, device_id: str = "default",
                 detector=detect_ui_elements, feature_store=None):
        self.db_session_factory = db_session_factory
        self.device_id = device_id
        self.detector = detector
        self.feature_store = feature_store or PageFeatureStore(db_session_factory)

    # ===== 非破坏性计数（清空预览用）=====
    async def count(self) -> dict:
        async with self.db_session_factory() as db:
            async def c(model):
                r = await db.execute(
                    select(func.count()).select_from(model).where(model.device_id == self.device_id))
                return int(r.scalar_one())
            return {
                "pages": await c(KnowledgePage),
                "elements": await c(KnowledgeElement),
                "transitions": await c(KnowledgeTransition),
                "screenshots": await c(KnowledgePageScreenshot),
            }

    # ===== 清空 =====
    async def clear(self) -> dict:
        counts = {"screenshots": 0, "transitions": 0, "elements": 0, "pages": 0}
        async with self.db_session_factory() as db:
            for key, model in (
                ("screenshots", KnowledgePageScreenshot),   # 无 FK，必须先显式删
                ("transitions", KnowledgeTransition),
                ("elements", KnowledgeElement),
                ("pages", KnowledgePage),                    # 最后删父表
            ):
                r = await db.execute(delete(model).where(model.device_id == self.device_id))
                counts[key] = r.rowcount or 0
            await db.commit()
        logger.info(f"[UOGManualBuilder] cleared device={self.device_id}: {counts}")
        return counts

    async def clear_transitions(self) -> int:
        """仅清空本设备的转移边（用于修正 trigger 后重建）。"""
        async with self.db_session_factory() as db:
            r = await db.execute(delete(KnowledgeTransition).where(KnowledgeTransition.device_id == self.device_id))
            await db.commit()
            n = r.rowcount or 0
        logger.info(f"[UOGManualBuilder] cleared {n} transitions for device={self.device_id}")
        return n

    # ===== 录入页面（页面+元素+截图特征）=====
    async def ingest_page(self, image_path, page_id, page_name, description=None,
                          is_reference=True, detect=True) -> dict:
        frame = self._read_image_file(image_path)
        report = {"page_id": page_id, "page_name": page_name,
                  "elements_inserted": 0, "screenshot_saved": False}

        # 1. 先做视觉检测（慢，网络 IO）——不持有 DB 会话，便于多页真正并行
        elements = []
        if detect and self.detector is not None:
            elements = await self.detector(frame)

        # 2. 写页面 + 元素（短事务）
        async with self.db_session_factory() as db:
            existing = (await db.execute(select(KnowledgePage).where(
                KnowledgePage.page_id == page_id,
                KnowledgePage.device_id == self.device_id))).scalar_one_or_none()
            if existing:
                existing.page_name = page_name
                existing.description = description if description is not None else existing.description
                await db.execute(delete(KnowledgeElement).where(
                    KnowledgeElement.page_id == page_id,
                    KnowledgeElement.device_id == self.device_id))
            else:
                db.add(KnowledgePage(page_id=page_id, device_id=self.device_id,
                                     page_name=page_name, description=description or ""))
            await db.flush()
            report["elements_inserted"] = self._add_elements(db, page_id, elements)
            await db.commit()

        # 3. 截图 + CV 特征
        features = self._compute_features(frame)
        await self.feature_store.save(page_id=page_id, device_id=self.device_id, frame=frame,
                                      features=features, is_reference=is_reference, source="manual")
        report["screenshot_saved"] = True
        return report

    # ===== trigger 解析 =====
    async def resolve_trigger(self, source_page_id, trigger) -> str:
        async with self.db_session_factory() as db:
            elements = (await db.execute(select(KnowledgeElement).where(
                KnowledgeElement.page_id == source_page_id,
                KnowledgeElement.device_id == self.device_id))).scalars().all()

        def _to_norm_bbox(bbox):
            """把 0-1000 或 0-1 的 bbox 统一转成 0-1 浮点列表"""
            if not bbox or len(bbox) != 4:
                return []
            try:
                vals = [float(v) for v in bbox]
            except (TypeError, ValueError):
                return []
            scale = 1000.0 if max(vals) > 1.0 else 1.0
            return [round(v / scale, 6) for v in vals]

        if isinstance(trigger, str) and trigger.strip():
            # 1. 显式 element_id
            if "_e" in trigger and source_page_id in trigger:
                m = next((e for e in elements if e.element_id == trigger), None)
                if m: return m.element_id
            # 2/3/4/5. display_text 精确 → 忽略大小写 → 子串 → 反向子串
            for pred in (
                lambda e: e.display_text == trigger,
                lambda e: e.display_text and e.display_text.lower() == trigger.lower(),
                lambda e: e.display_text and trigger in e.display_text,
                lambda e: e.display_text and e.display_text in trigger,
            ):
                m = next((e for e in elements if pred(e)), None)
                if m: return m.element_id

        # 6. bbox 最近中心（trigger 与库存 bbox 都统一到 0-1 比较）
        if isinstance(trigger, (list, tuple)) and len(trigger) == 4:
            t_norm = _to_norm_bbox(trigger)
            if t_norm:
                tcx, tcy = (t_norm[0] + t_norm[2]) / 2, (t_norm[1] + t_norm[3]) / 2
                best, best_d = None, float("inf")
                for e in elements:
                    b = _to_norm_bbox(json.loads(e.position or "{}").get("bbox", []))
                    if len(b) == 4:
                        d = math.hypot(tcx - (b[0] + b[2]) / 2, tcy - (b[1] + b[3]) / 2)
                        if d < best_d:
                            best_d, best = d, e
                if best:
                    return best.element_id

        # 7. 合成占位元素（保证图可导航）
        if not isinstance(trigger, str) or not trigger.strip():
            safe = "empty"
            display_text = "synthetic"
        else:
            safe = re.sub(r"\s+", "_", trigger).strip("_")[:20]
            display_text = trigger
        sid = f"{source_page_id}_e99_{safe}"
        logger.warning(f"[UOGManualBuilder] trigger {trigger!r} 未匹配 {source_page_id}，合成占位 {sid}")
        async with self.db_session_factory() as db:
            if not (await db.execute(select(KnowledgeElement).where(
                    KnowledgeElement.element_id == sid,
                    KnowledgeElement.device_id == self.device_id))).scalar_one_or_none():
                db.add(KnowledgeElement(
                    element_id=sid, device_id=self.device_id, page_id=source_page_id,
                    type="unknown", display_text=display_text,
                    position=json.dumps({"bbox":[0.45,0.45,0.55,0.55],"zone":"中心","confidence":"synthetic"},
                                        ensure_ascii=False),
                    function="位于屏幕中心"))
                await db.commit()
        return sid

    # ===== 录入转移边 =====
    async def ingest_transition(self, source, trigger, action, target,
                                condition=None, feedback=None) -> dict:
        # 手势/滑动转移：trigger_element_id 留空，transition_id 用 action 区分方向
        action = (action or "click").strip().lower()
        is_gesture = action.startswith(("swipe_", "scroll_"))
        if is_gesture:
            teid = ""
            tid = f"{source}_to_{target}_via_{action}"
        else:
            teid = await self.resolve_trigger(source, trigger)
            tid = f"{source}_to_{target}_via_{teid}"
        async with self.db_session_factory() as db:
            existing = (await db.execute(select(KnowledgeTransition).where(
                KnowledgeTransition.device_id == self.device_id,
                KnowledgeTransition.transition_id == tid))).scalar_one_or_none()
            if existing:
                existing.source_page_id = source; existing.target_page_id = target
                existing.trigger_element_id = teid; existing.action = action
                existing.condition = condition; existing.feedback = feedback
                status = "updated"
            else:
                db.add(KnowledgeTransition(
                    device_id=self.device_id, transition_id=tid,
                    source_page_id=source, trigger_element_id=teid, action=action,
                    target_page_id=target, condition=condition, feedback=feedback))
                status = "created"
            await db.commit()
        logger.info(f"[UOGManualBuilder] transition {status}: {tid}")
        return {"transition_id": tid, "resolved_trigger": teid, "status": status}

    # ===== manifest 编排 =====
    async def build_from_manifest(self, manifest: dict, clear_first=False, detect=True,
                                  page_concurrency: int = 5,
                                  on_page_result=None) -> dict:
        report = {"pages_processed": 0, "transitions_processed": 0,
                  "pages_succeeded": [], "pages_failed": [], "errors": []}
        if clear_first:
            await self.clear()

        # 页面并行：豆包检测是网络瓶颈，用信号量限并发（页面互相独立，可安全并发写）
        sem = asyncio.Semaphore(max(1, page_concurrency))

        async def _ingest_one(p):
            page_id = p.get('page_id')
            logger.info(f"[UOGManualBuilder] 开始处理页面 {page_id}: {p.get('page_name')}")
            async with sem:
                try:
                    await self.ingest_page(p["image"], page_id, p["page_name"],
                                           description=p.get("description"), detect=detect)
                    logger.info(f"[UOGManualBuilder] 页面 {page_id} 完成")
                    if on_page_result:
                        await on_page_result(page_id, None)
                    return None
                except Exception as e:
                    import traceback
                    msg = f"{type(e).__name__}: {e}"
                    logger.error(f"[UOGManualBuilder] 页面 {page_id} 失败: {msg}\n{traceback.format_exc()}")
                    if on_page_result:
                        await on_page_result(page_id, msg)
                    return f"page {page_id}: {msg}"

        pages = manifest.get("pages", [])
        results = await asyncio.gather(*[_ingest_one(p) for p in pages])
        for p, r in zip(pages, results):
            if r is None:
                report["pages_processed"] += 1
                report["pages_succeeded"].append(p.get('page_id'))
            else:
                report["pages_failed"].append(p.get('page_id'))
                report["errors"].append(r)

        # 转移边串行（无网络、量小；且合成占位元素/去重需顺序安全，避免并发竞争唯一键）
        for t in manifest.get("transitions", []):
            if "source" not in t or "target" not in t:  # 跳过 _comment 等纯注释项
                continue
            try:
                await self.ingest_transition(t["source"], t["trigger"], t["action"], t["target"],
                                             condition=t.get("condition"), feedback=t.get("feedback"))
                report["transitions_processed"] += 1
            except Exception as e:
                import traceback
                msg = f"transition {t.get('source')}->{t.get('target')}: {type(e).__name__}: {e}"
                report["errors"].append(msg)
                logger.error(f"[UOGManualBuilder] transition 失败: {msg}\n{traceback.format_exc()}")
        logger.info(f"[UOGManualBuilder] manifest done: {report}")
        return report

    # ===== 内部 =====
    def _read_image_file(self, image_path) -> bytes:
        path = Path(image_path)
        if not path.exists():
            raise FileNotFoundError(f"图片不存在: {image_path}")
        return path.read_bytes()

    def _decode_frame_to_gray(self, frame: bytes) -> np.ndarray:
        arr = np.frombuffer(frame, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("无法解码帧")
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, RES_SIZE, interpolation=cv2.INTER_AREA)

    def _compute_features(self, frame: bytes) -> dict:
        gray = self._decode_frame_to_gray(frame)
        return {
            "phash": CVPageMatcher._phash_from_gray(gray),
            "dhash": CVPageMatcher._dhash_from_gray(gray),
            "orb_descriptor": CVPageMatcher._compute_orb_from_gray(gray),
        }

    def _add_elements(self, db, page_id: str, elements: list) -> int:
        n = 0
        for idx, e in enumerate(elements):
            name = (e.get("name") or "").strip()
            bbox = e.get("bbox")
            if not name or not bbox or len(bbox) != 4:
                continue
            # zone 基于 0-1000 的检测坐标计算
            zone = e.get("zone") or _compute_zone(bbox)
            # 入库统一存为 0-1 归一化坐标
            norm_bbox = [round(float(v) / 1000.0, 6) for v in bbox]
            db.add(KnowledgeElement(
                element_id=_make_element_id(page_id, idx, name), device_id=self.device_id,
                page_id=page_id, type=e.get("type", "unknown"), display_text=name,
                position=json.dumps({"bbox": norm_bbox, "zone": zone,
                                     "confidence": e.get("confidence", "medium")}, ensure_ascii=False),
                function=f"位于屏幕{zone}"))
            n += 1
        return n

    # ===== 坐标辅助 =====
    @staticmethod
    def _normalize_bbox_to_01(bbox: list) -> list:
        """把 0-1000 或已经是 0-1 的 bbox 统一为 0-1"""
        if not bbox or len(bbox) != 4:
            return []
        try:
            vals = [float(v) for v in bbox]
        except (TypeError, ValueError):
            return []
        scale = 1000.0 if max(vals) > 1.0 else 1.0
        return [round(v / scale, 6) for v in vals]
