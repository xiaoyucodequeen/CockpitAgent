"""单元测试：PageFeatureStore, CVPageMatcher, HybridObservationEvaluator, PageStateEstimator

使用 SQLite 内存数据库测试数据层，mock 图像数据测试 CV 匹配器。
"""
import asyncio
import hashlib
import importlib.util
import io
import sys
from pathlib import Path
from typing import Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

# 确保 backend 在路径中
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 避免 agents/__init__.py 中导入 agno 等未安装依赖，直接导入目标模块
from database.base import Base
from database.models.knowledge import KnowledgePageScreenshot

# 直接文件导入，绕过 agents/__init__.py
_agents_dir = Path(__file__).resolve().parent.parent / "agents"
_spec = importlib.util.spec_from_file_location("page_feature_store", str(_agents_dir / "page_feature_store.py"))
_page_feature_store_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_page_feature_store_mod)
PageFeatureRecord = _page_feature_store_mod.PageFeatureRecord
PageFeatureStore = _page_feature_store_mod.PageFeatureStore

_spec2 = importlib.util.spec_from_file_location("cv_page_matcher", str(_agents_dir / "cv_page_matcher.py"))
_cv_page_matcher_mod = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(_cv_page_matcher_mod)
CVPageMatcher = _cv_page_matcher_mod.CVPageMatcher
_decode_frame_to_gray = _cv_page_matcher_mod._decode_frame_to_gray
_hamming_distance = _cv_page_matcher_mod._hamming_distance

_spec3 = importlib.util.spec_from_file_location("hybrid_observation_evaluator", str(_agents_dir / "hybrid_observation_evaluator.py"))
_hybrid_mod = importlib.util.module_from_spec(_spec3)
_spec3.loader.exec_module(_hybrid_mod)
HybridObservationEvaluator = _hybrid_mod.HybridObservationEvaluator

_spec4 = importlib.util.spec_from_file_location("page_state_estimator", str(_agents_dir / "page_state_estimator.py"))
_pse_mod = importlib.util.module_from_spec(_spec4)
_spec4.loader.exec_module(_pse_mod)
PageStateEstimator = _pse_mod.PageStateEstimator
CandidateGenerator = _pse_mod.CandidateGenerator
BeliefUpdater = _pse_mod.BeliefUpdater
StateMemory = _pse_mod.StateMemory
BeliefState = _pse_mod.BeliefState


# ========== Fixtures ==========

@pytest.fixture
def async_db():
    """Build tables on the same async in-memory database used by the tests."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
    asyncio.run(create_tables())
    factory = async_sessionmaker(engine, expire_on_commit=False, autocommit=False, autoflush=False)
    yield factory
    asyncio.run(engine.dispose())


@pytest.fixture
def fake_jpeg() -> bytes:
    """生成一张假的 640x360 JPEG 图片"""
    img = Image.new("RGB", (640, 360), color=(128, 128, 128))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture
def fake_jpeg_variants() -> List[bytes]:
    """生成几张颜色不同的假 JPEG"""
    variants = []
    for color in [(100, 100, 100), (130, 130, 130), (160, 160, 160)]:
        img = Image.new("RGB", (640, 360), color=color)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        variants.append(buf.getvalue())
    return variants


# ========== PageFeatureStore Tests ==========

@pytest.mark.asyncio
async def test_save_and_load_all(async_db, fake_jpeg):
    store = PageFeatureStore(async_db)
    features = {
        "phash": 123456789,
        "dhash": 987654321,
        "orb_descriptor": np.random.randint(0, 255, (50, 32), dtype=np.uint8),
    }
    await store.save(
        page_id="page_1",
        device_id="default",
        frame=fake_jpeg,
        features=features,
        tags=["day"],
        is_reference=True,
        source="manual",
    )

    records = await store.load_all("default")
    assert len(records) == 1
    rec = records[0]
    assert rec.page_id == "page_1"
    assert rec.device_id == "default"
    assert rec.phash == 123456789
    assert rec.dhash == 987654321
    assert rec.tags == "day"
    assert rec.is_reference is True
    assert rec.source == "manual"
    assert rec.screenshot_bytes == fake_jpeg
    # ORB 反序列化验证
    desc = PageFeatureStore._deserialize_orb_descriptor(rec.orb_descriptor)
    assert desc is not None
    assert desc.shape == (50, 32)


@pytest.mark.asyncio
async def test_load_by_page_ids(async_db, fake_jpeg):
    store = PageFeatureStore(async_db)
    features = {"phash": 1, "dhash": 2, "orb_descriptor": None}
    await store.save("page_a", "default", fake_jpeg, features)
    await store.save("page_b", "default", fake_jpeg, features)
    await store.save("page_c", "default", fake_jpeg, features)

    records = await store.load_by_page_ids(["page_a", "page_c"], "default")
    assert len(records) == 2
    ids = {r.page_id for r in records}
    assert ids == {"page_a", "page_c"}


@pytest.mark.asyncio
async def test_duplicate_save_updates(async_db, fake_jpeg):
    store = PageFeatureStore(async_db)
    features = {"phash": 1, "dhash": 2, "orb_descriptor": None}
    await store.save("page_1", "default", fake_jpeg, features, is_reference=False)
    # 再次保存相同 (device_id, page_id, image_hash) 应更新
    await store.save("page_1", "default", fake_jpeg, features, is_reference=True)

    records = await store.load_all("default")
    assert len(records) == 1
    assert records[0].is_reference is True


@pytest.mark.asyncio
async def test_image_hash_size(async_db, fake_jpeg):
    store = PageFeatureStore(async_db)
    h = store._compute_image_hash(fake_jpeg)
    assert len(h) == 32  # SHA-256 前 16 字节 hex


# ========== CVPageMatcher Tests ==========

@pytest.mark.asyncio
async def test_cv_match_empty_store():
    mock_store = MagicMock()
    mock_store.load_all = AsyncMock(return_value=[])
    matcher = CVPageMatcher(mock_store)
    result = await matcher.match(b"fake", device_id="default")
    assert result == {}


@pytest.mark.asyncio
async def test_cv_match_with_candidates(async_db, fake_jpeg_variants):
    store = PageFeatureStore(async_db)
    # 插入 3 张不同页面
    for i, frame in enumerate(fake_jpeg_variants):
        gray = np.array(Image.open(io.BytesIO(frame)).convert("L"))
        # 计算真实特征
        phash = CVPageMatcher._phash_from_gray(gray)
        dhash = CVPageMatcher._dhash_from_gray(gray)
        desc = CVPageMatcher._compute_orb_from_gray(gray)
        features = {"phash": phash, "dhash": dhash, "orb_descriptor": desc}
        await store.save(f"page_{i}", "default", frame, features)

    matcher = CVPageMatcher(store, topk_coarse=10)
    # 用 page_1 的图查询自己
    query_frame = fake_jpeg_variants[1]
    result = await matcher.match(query_frame, candidate_page_ids=["page_0", "page_1", "page_2"], device_id="default")
    assert len(result) > 0
    top1 = list(result.keys())[0]
    assert top1 == "page_1"
    assert result[top1] > 0.5


@pytest.mark.asyncio
async def test_cv_match_full_db(async_db, fake_jpeg_variants):
    store = PageFeatureStore(async_db)
    for i, frame in enumerate(fake_jpeg_variants):
        gray = np.array(Image.open(io.BytesIO(frame)).convert("L"))
        phash = CVPageMatcher._phash_from_gray(gray)
        dhash = CVPageMatcher._dhash_from_gray(gray)
        desc = CVPageMatcher._compute_orb_from_gray(gray)
        features = {"phash": phash, "dhash": dhash, "orb_descriptor": desc}
        await store.save(f"page_{i}", "default", frame, features)

    matcher = CVPageMatcher(store, topk_coarse=10)
    result = await matcher.match(fake_jpeg_variants[0], candidate_page_ids=None, device_id="default")
    assert len(result) == 3
    top1 = list(result.keys())[0]
    assert top1 == "page_0"


@pytest.mark.asyncio
async def test_cv_match_coarse_filter_keeps_distinct_pages(fake_jpeg):
    """Many references from one page must not crowd out other pages."""
    records = [
        PageFeatureRecord(
            page_id=page_id,
            device_id="default",
            phash=phash,
            dhash=0,
            orb_descriptor=None,
            screenshot_bytes=fake_jpeg,
            tags=None,
            is_reference=True,
            source="test",
        )
        for page_id, phash in (
            ("page_a", 0),
            ("page_a", 1),
            ("page_b", 2),
        )
    ]
    store = MagicMock()
    store.load_all = AsyncMock(return_value=records)
    matcher = CVPageMatcher(store, topk_coarse=2, refs_per_page=1)

    with patch.object(matcher, "_phash_from_gray", return_value=0), patch.object(
        matcher, "_dhash_from_gray", return_value=0
    ), patch.object(matcher, "_compute_orb_from_gray", return_value=None):
        result = await matcher.match(fake_jpeg, device_id="default")

    assert set(result) == {"page_a", "page_b"}


@pytest.mark.asyncio
async def test_cv_match_uses_best_reference_score_per_page(fake_jpeg):
    """A weak reference cannot overwrite a stronger match for the same page."""
    records = [
        PageFeatureRecord(
            page_id="page_a",
            device_id="default",
            phash=phash,
            dhash=0,
            orb_descriptor=None,
            screenshot_bytes=fake_jpeg,
            tags=None,
            is_reference=True,
            source="test",
        )
        for phash in (0, 1)
    ]
    store = MagicMock()
    store.load_all = AsyncMock(return_value=records)
    matcher = CVPageMatcher(store, topk_coarse=1, refs_per_page=2)

    with patch.object(matcher, "_phash_from_gray", return_value=0), patch.object(
        matcher, "_dhash_from_gray", return_value=0
    ), patch.object(
        matcher, "_compute_orb_from_gray", return_value=None
    ), patch.object(
        _cv_page_matcher_mod, "_compute_ssim", side_effect=[0.9, 0.2]
    ):
        result = await matcher.match(fake_jpeg, device_id="default")

    # dHash contributes 0.25; the best SSIM contributes 0.9 * 0.40.
    assert result["page_a"] == pytest.approx(0.61)


@pytest.mark.asyncio
async def test_candidate_generator_exposes_readable_page_names():
    generator = CandidateGenerator(
        {},
        {"uog_manual_abc"},
        page_names={"uog_manual_abc": "副驾座椅设置"},
    )

    candidates = await generator.generate(None, {"action_type": "wait"})

    assert candidates == [
        {"page_id": "uog_manual_abc", "page_name": "副驾座椅设置"}
    ]
    assert generator.format_page("uog_manual_abc") == (
        "副驾座椅设置 (uog_manual_abc)"
    )


@pytest.mark.asyncio
async def test_cv_matcher_reuses_feature_and_decode_cache(fake_jpeg_variants):
    frame = fake_jpeg_variants[0]
    gray = np.array(Image.open(io.BytesIO(frame)).convert("L"))
    desc = CVPageMatcher._compute_orb_from_gray(gray)
    record = PageFeatureRecord(
        page_id="page_0",
        device_id="default",
        phash=CVPageMatcher._phash_from_gray(gray),
        dhash=CVPageMatcher._dhash_from_gray(gray),
        orb_descriptor=PageFeatureStore._serialize_orb_descriptor(desc),
        screenshot_bytes=frame,
        tags=None,
        is_reference=True,
        source="test",
    )
    store = MagicMock()
    store.load_by_page_ids = AsyncMock(return_value=[record])
    matcher = CVPageMatcher(store, topk_coarse=1)

    first = await matcher.match(
        frame,
        candidate_page_ids=["page_0"],
        device_id="default",
    )
    second = await matcher.match(
        frame,
        candidate_page_ids=["page_0"],
        device_id="default",
    )

    assert list(first) == ["page_0"]
    assert list(second) == ["page_0"]
    store.load_by_page_ids.assert_awaited_once()
    assert len(matcher._gray_cache) == 1
    assert len(matcher._orb_cache) == 1


@pytest.mark.asyncio
async def test_cv_match_latency(async_db, fake_jpeg_variants):
    store = PageFeatureStore(async_db)
    for i, frame in enumerate(fake_jpeg_variants):
        gray = np.array(Image.open(io.BytesIO(frame)).convert("L"))
        phash = CVPageMatcher._phash_from_gray(gray)
        dhash = CVPageMatcher._dhash_from_gray(gray)
        desc = CVPageMatcher._compute_orb_from_gray(gray)
        features = {"phash": phash, "dhash": dhash, "orb_descriptor": desc}
        await store.save(f"page_{i}", "default", frame, features)

    matcher = CVPageMatcher(store, topk_coarse=10)
    import time
    t0 = time.perf_counter()
    result = await matcher.match(fake_jpeg_variants[0], device_id="default")
    latency = (time.perf_counter() - t0) * 1000
    assert latency < 500  # 目标 < 500ms


# ========== HybridObservationEvaluator Tests ==========

@pytest.mark.asyncio
async def test_hybrid_cv_high_confidence():
    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.95, "page_b": 0.3})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 80.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    candidates = [{"page_id": "page_a"}, {"page_id": "page_b"}]
    result = await hybrid.evaluate(b"fake", candidates)
    assert result["page_a"] == 0.95
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hybrid_low_confidence_returns_cv_without_llm():
    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.5, "page_b": 0.4})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 85.0, "page_b": 60.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    candidates = [{"page_id": "page_a"}, {"page_id": "page_b"}]
    result = await hybrid.evaluate(b"fake", candidates)
    # Low CV confidence returns raw CV scores; no LLM normalization.
    assert result["page_a"] == 0.5
    assert result["page_b"] == 0.4
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hybrid_cv_failure_fallback():
    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(side_effect=Exception("cv error"))
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 90.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    candidates = [{"page_id": "page_a"}]
    result = await hybrid.evaluate(b"fake", candidates)
    assert result == {}
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hybrid_cv_failure_returns_empty_without_llm():
    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(side_effect=Exception("cv error"))
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(side_effect=Exception("llm error"))

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    candidates = [{"page_id": "page_a"}, {"page_id": "page_b"}]
    result = await hybrid.evaluate(b"fake", candidates)
    # CV failure returns no visual evidence; PSE decides unknown upstream.
    assert result == {}
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_hybrid_stats():
    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.95})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 80.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    candidates = [{"page_id": "page_a"}]
    await hybrid.evaluate(b"fake", candidates)
    stats = hybrid.get_fallback_stats()
    assert stats["total_calls"] == 1
    assert stats["fallback_calls"] == 0
    assert stats["fallback_rate"] == 0.0


# ========== PageStateEstimator Integration Tests ==========

@pytest.mark.asyncio
async def test_pse_init_signature_unchanged():
    """验证 PageStateEstimator.__init__ 签名未变"""
    cg = CandidateGenerator({}, set())
    bu = BeliefUpdater({})
    sm = StateMemory()

    # observation_evaluator 可以是任何 callable，包括 HybridObservationEvaluator
    mock_eval = AsyncMock(return_value={"page_a": 0.9})
    sc = lambda scores: {k: v / sum(scores.values()) for k, v in scores.items()}

    pse = PageStateEstimator(
        candidate_generator=cg,
        observation_evaluator=mock_eval,
        score_calibrator=sc,
        belief_updater=bu,
        state_memory=sm,
    )
    assert pse is not None


@pytest.mark.asyncio
async def test_pse_estimate_with_hybrid():
    cg = CandidateGenerator({("page_a", "click"): ["page_b"]}, {"page_a", "page_b"})
    bu = BeliefUpdater({("page_a", "click"): ["page_b"]})
    sm = StateMemory()

    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.95, "page_b": 0.3})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 80.0, "page_b": 60.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    sc = lambda scores: {k: v / sum(scores.values()) for k, v in scores.items()}

    pse = PageStateEstimator(
        candidate_generator=cg,
        observation_evaluator=hybrid.evaluate,
        score_calibrator=sc,
        belief_updater=bu,
        state_memory=sm,
    )

    belief = await pse.estimate(b"fake_frame", {"action_type": "click"})
    assert isinstance(belief, BeliefState)
    top = pse.get_most_likely_page()
    assert top == "page_a"
    # CV 高置信，不应触发 LLM
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_pse_estimate_fallback():
    cg = CandidateGenerator({("page_a", "click"): ["page_b"]}, {"page_a", "page_b"})
    bu = BeliefUpdater({("page_a", "click"): ["page_b"]})
    sm = StateMemory()

    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.5, "page_b": 0.4})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 85.0, "page_b": 60.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    sc = lambda scores: {k: v / sum(scores.values()) for k, v in scores.items()}

    pse = PageStateEstimator(
        candidate_generator=cg,
        observation_evaluator=hybrid.evaluate,
        score_calibrator=sc,
        belief_updater=bu,
        state_memory=sm,
    )

    belief = await pse.estimate(b"fake_frame", {"action_type": "click"})
    top = pse.get_most_likely_page()
    assert top is None
    assert belief.probabilities == {}
    # Low CV confidence is rejected by raw CV threshold without LLM.
    mock_llm.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_pse_cold_start():
    cg = CandidateGenerator({}, {"page_a", "page_b", "page_c"})
    bu = BeliefUpdater({})
    sm = StateMemory()

    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.9, "page_b": 0.2, "page_c": 0.1})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 80.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    sc = lambda scores: {k: v / sum(scores.values()) for k, v in scores.items()}

    pse = PageStateEstimator(
        candidate_generator=cg,
        observation_evaluator=hybrid.evaluate,
        score_calibrator=sc,
        belief_updater=bu,
        state_memory=sm,
    )

    belief = await pse.estimate(b"fake_frame", {"action_type": "click"})
    top = pse.get_most_likely_page()
    assert top == "page_a"


@pytest.mark.asyncio
async def test_pse_uncertainty():
    cg = CandidateGenerator({}, {"page_a", "page_b"})
    bu = BeliefUpdater({})
    sm = StateMemory(confidence_threshold=0.8)

    mock_cv = MagicMock()
    mock_cv.match = AsyncMock(return_value={"page_a": 0.5, "page_b": 0.5})
    mock_llm = MagicMock()
    mock_llm.evaluate = AsyncMock(return_value={"page_a": 50.0, "page_b": 50.0})

    hybrid = HybridObservationEvaluator(mock_cv, mock_llm, confidence_threshold=0.7)
    sc = lambda scores: {k: v / sum(scores.values()) for k, v in scores.items()}

    pse = PageStateEstimator(
        candidate_generator=cg,
        observation_evaluator=hybrid.evaluate,
        score_calibrator=sc,
        belief_updater=bu,
        state_memory=sm,
    )

    belief = await pse.estimate(b"fake_frame", {"action_type": "click"})
    top = pse.get_most_likely_page(threshold=0.8)
    # 置信度不足，返回 None
    assert top is None
    assert pse.is_uncertain() is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
