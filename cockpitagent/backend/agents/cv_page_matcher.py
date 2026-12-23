"""CV 页面匹配器 (CV Page Matcher)

基于传统 CV 方法（pHash + dHash + ORB + SSIM）的毫秒级页面视觉匹配。
参考 backend/scripts/run_optimized_recall_640x360.py 的方法，但不照搬硬编码路径、pickle 缓存或 ThreadPool。
"""
import logging
import time
from typing import Dict, List, Optional

import cv2
import numpy as np
from skimage.metrics import structural_similarity as ssim

import sys
from pathlib import Path

# 避免 agents/__init__.py 中未安装依赖的导入问题
try:
    from agents.page_feature_store import PageFeatureRecord, PageFeatureStore
except ImportError:
    # 直接文件导入回退
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "page_feature_store",
        str(Path(__file__).resolve().parent / "page_feature_store.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    PageFeatureRecord = mod.PageFeatureRecord
    PageFeatureStore = mod.PageFeatureStore

logger = logging.getLogger(__name__)

# 固定分辨率
RES_SIZE = (640, 360)

# 精排权重
dHASH_WEIGHT = 0.25
ORB_WEIGHT = 0.35
SSIM_WEIGHT = 0.40

# 默认粗筛 TopK
DEFAULT_TOPK_COARSE = 12

# 每个候选页面最多进入精排的参考图数量。按页面限额可避免某个页面因
# 参考图较多而占满整个粗筛候选集，同时保留对页面视觉变体的覆盖。
DEFAULT_REFS_PER_PAGE = 2

# ORB 特征点数量（平衡精度与速度）
DEFAULT_ORB_NFEATURES = 150


def _hamming_distance(h1: int, h2: int) -> int:
    return bin(h1 ^ h2).count("1")


def _compute_ssim(gray1: np.ndarray, gray2: np.ndarray) -> float:
    h = min(gray1.shape[0], gray2.shape[0])
    w = min(gray1.shape[1], gray2.shape[1])
    if h < 8 or w < 8:
        return 0.0
    img1 = cv2.resize(gray1, (w, h))
    img2 = cv2.resize(gray2, (w, h))
    return ssim(img1, img2, data_range=255)


def _orb_match_score(desc1, desc2, max_matches: int = 100) -> float:
    if desc1 is None or desc2 is None or len(desc1) < 8 or len(desc2) < 8:
        return 0.0
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    matches = bf.match(desc1, desc2)
    good = [m for m in matches if m.distance < 50]
    score = min(len(good), max_matches) / max_matches
    return score


def _decode_frame_to_gray(frame: bytes) -> np.ndarray:
    """将 JPEG bytes 解码为 640x360 灰度图"""
    img_arr = np.frombuffer(frame, dtype=np.uint8)
    img = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Failed to decode frame bytes to image")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, RES_SIZE, interpolation=cv2.INTER_AREA)


class CVPageMatcher:
    """CV 页面匹配器

    职责：
    - 从 PageFeatureStore 加载库图特征
    - 对输入 frame 做 pHash 粗筛 + dHash/ORB/SSIM 精排
    - 返回 {page_id: score}，score 范围 0.0-1.0

    注意：
    - candidate_page_ids=None 时做全库匹配（冷启动）
    - gray_thumbnail 不存 DB，运行时从 screenshot_bytes decode + resize 生成
    """

    def __init__(
        self,
        feature_store: PageFeatureStore,
        topk_coarse: int = DEFAULT_TOPK_COARSE,
        dhash_weight: float = dHASH_WEIGHT,
        orb_weight: float = ORB_WEIGHT,
        ssim_weight: float = SSIM_WEIGHT,
        refs_per_page: int = DEFAULT_REFS_PER_PAGE,
        cache_ttl_sec: float = 300.0,
    ):
        self.feature_store = feature_store
        self.topk_coarse = topk_coarse
        self.dhash_weight = dhash_weight
        self.orb_weight = orb_weight
        self.ssim_weight = ssim_weight
        self.refs_per_page = max(1, int(refs_per_page))
        self.cache_ttl_sec = cache_ttl_sec
        self._record_cache: dict[str, list[PageFeatureRecord]] = {}
        self._cached_page_ids: dict[str, set[str]] = {}
        self._cache_loaded_all: set[str] = set()
        self._cache_loaded_at: dict[str, float] = {}
        self._gray_cache: dict[int, np.ndarray] = {}
        self._orb_cache: dict[int, Optional[np.ndarray]] = {}

    async def match(
        self,
        frame: bytes,
        candidate_page_ids: Optional[List[str]] = None,
        device_id: str = "default",
    ) -> Dict[str, float]:
        """匹配 frame 与库图，返回 {page_id: score}

        Args:
            frame: 当前屏幕截图 JPEG bytes
            candidate_page_ids: 候选页面 ID 列表，None 表示全库匹配
            device_id: 设备 ID

        Returns:
            {page_id: raw_score(0.0~1.0)}，按分数降序排列
        """
        t0 = time.perf_counter()

        # 1. 加载库图特征。任务热路径复用内存记录，避免每一步重新查询
        # 数据库并反序列化完全相同的参考截图。
        db_records = await self._load_records(
            device_id=device_id,
            candidate_page_ids=candidate_page_ids,
        )

        if not db_records:
            logger.warning(f"[CVPageMatcher] 无库图记录 device_id={device_id}")
            return {}

        # 2. 计算查询图特征
        try:
            q_gray = _decode_frame_to_gray(frame)
        except Exception as e:
            logger.error(f"[CVPageMatcher] 解码查询图失败: {e}")
            return {}

        q_phash = self._phash_from_gray(q_gray)
        q_dhash = self._dhash_from_gray(q_gray)
        q_desc = self._compute_orb_from_gray(q_gray)

        # 3. 粗筛：先在每个页面内部按 pHash 选最近参考图，再按页面
        # 选 Top-K。不能直接选全局 Top-K 张图片，否则参考图较多的页面
        # 会挤掉其他页面。
        coarse_by_page: dict[str, list[tuple[PageFeatureRecord, int]]] = {}
        for rec in db_records:
            dist = _hamming_distance(q_phash, rec.phash)
            coarse_by_page.setdefault(rec.page_id, []).append((rec, dist))

        page_candidates = []
        for page_id, references in coarse_by_page.items():
            references.sort(key=lambda item: item[1])
            selected = references[: self.refs_per_page]
            page_candidates.append((page_id, selected[0][1], selected))
        page_candidates.sort(key=lambda item: item[1])
        coarse_pages = page_candidates[: self.topk_coarse]

        # 4. 精排：dHash + ORB + SSIM；同一页面取参考图最高分。
        # 新增一张较差参考图不会再覆盖该页面已有的更高匹配分。
        page_scores: dict[str, float] = {}
        fine_ranked_images = 0
        for page_id, _, references in coarse_pages:
            for rec, _coarse_dist in references:
                try:
                    cache_key = id(rec)
                    db_gray = self._gray_cache.get(cache_key)
                    if db_gray is None:
                        db_gray = _decode_frame_to_gray(rec.screenshot_bytes)
                        self._gray_cache[cache_key] = db_gray
                except Exception as e:
                    logger.warning(
                        f"[CVPageMatcher] 解码库图失败 {rec.page_id}: {e}"
                    )
                    continue

                dhash_dist = _hamming_distance(q_dhash, rec.dhash)
                dhash_norm = 1.0 - dhash_dist / 256.0

                if cache_key not in self._orb_cache:
                    self._orb_cache[cache_key] = (
                        PageFeatureStore._deserialize_orb_descriptor(
                            rec.orb_descriptor
                        )
                    )
                db_desc = self._orb_cache[cache_key]
                orb_score = _orb_match_score(q_desc, db_desc)
                ssim_score = _compute_ssim(q_gray, db_gray)

                combined = (
                    self.dhash_weight * dhash_norm
                    + self.orb_weight * orb_score
                    + self.ssim_weight * ssim_score
                )
                page_scores[page_id] = max(
                    page_scores.get(page_id, 0.0),
                    combined,
                )
                fine_ranked_images += 1

        result = dict(
            sorted(page_scores.items(), key=lambda item: item[1], reverse=True)
        )

        latency = (time.perf_counter() - t0) * 1000
        logger.debug(
            f"[CVPageMatcher] 匹配 {len(db_records)} 张库图，"
            f"粗筛页面={len(coarse_pages)}，精排图片={fine_ranked_images}，"
            f"返回页面={len(result)}，耗时={latency:.1f}ms"
        )
        return result

    async def _load_records(
        self,
        *,
        device_id: str,
        candidate_page_ids: Optional[List[str]],
    ) -> list[PageFeatureRecord]:
        now = time.monotonic()
        loaded_at = self._cache_loaded_at.get(device_id)
        if (
            loaded_at is not None
            and self.cache_ttl_sec > 0
            and now - loaded_at > self.cache_ttl_sec
        ):
            self.invalidate_cache(device_id)

        cached = self._record_cache.setdefault(device_id, [])
        cached_ids = self._cached_page_ids.setdefault(device_id, set())

        if candidate_page_ids is None:
            if device_id not in self._cache_loaded_all:
                for rec in cached:
                    self._gray_cache.pop(id(rec), None)
                    self._orb_cache.pop(id(rec), None)
                cached = await self.feature_store.load_all(device_id)
                self._record_cache[device_id] = cached
                self._cached_page_ids[device_id] = {
                    rec.page_id for rec in cached
                }
                self._cache_loaded_all.add(device_id)
                self._cache_loaded_at[device_id] = now
            return list(self._record_cache.get(device_id, []))

        requested = set(candidate_page_ids)
        if device_id not in self._cache_loaded_all:
            missing = requested - cached_ids
            if missing:
                loaded = await self.feature_store.load_by_page_ids(
                    sorted(missing),
                    device_id,
                )
                cached.extend(loaded)
                # Mark the requested pages as queried even when a page has no
                # reference image, otherwise an empty result would hit the DB
                # again on every PSE step.
                cached_ids.update(missing)
                self._cache_loaded_at[device_id] = now

        return [rec for rec in cached if rec.page_id in requested]

    def invalidate_cache(self, device_id: Optional[str] = None) -> None:
        """Invalidate feature/decoded-image caches after UOG reference updates."""
        if device_id is None:
            self._record_cache.clear()
            self._cached_page_ids.clear()
            self._cache_loaded_all.clear()
            self._cache_loaded_at.clear()
            self._gray_cache.clear()
            self._orb_cache.clear()
            return

        removed = self._record_cache.pop(device_id, [])
        self._cached_page_ids.pop(device_id, None)
        self._cache_loaded_all.discard(device_id)
        self._cache_loaded_at.pop(device_id, None)
        for rec in removed:
            self._gray_cache.pop(id(rec), None)
            self._orb_cache.pop(id(rec), None)

    @staticmethod
    def _phash_from_gray(gray: np.ndarray, hash_size: int = 16) -> int:
        img = cv2.resize(gray, (hash_size, hash_size), interpolation=cv2.INTER_LANCZOS4)
        dct = cv2.dct(np.float32(img))
        dct_low = dct[: hash_size // 4, : hash_size // 4]
        med = np.median(dct_low)
        bits = (dct_low > med).flatten().astype(np.uint8)
        return int("".join(bits.astype(str)), 2)

    @staticmethod
    def _dhash_from_gray(gray: np.ndarray, hash_size: int = 16) -> int:
        img = cv2.resize(gray, (hash_size + 1, hash_size), interpolation=cv2.INTER_LANCZOS4)
        diff = img[:, 1:] > img[:, :-1]
        bits = diff.flatten().astype(np.uint8)
        return int("".join(bits.astype(str)), 2)

    @staticmethod
    def _compute_orb_from_gray(gray: np.ndarray, nfeatures: int = DEFAULT_ORB_NFEATURES):
        orb = cv2.ORB_create(nfeatures=nfeatures)
        _, desc = orb.detectAndCompute(gray, None)
        return desc
