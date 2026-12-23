"""UOGManualBuilder 集成测试：in-memory aiosqlite 真实建表，mock 检测器避免真实 API。"""
import io, json, sys
from pathlib import Path
import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database.base import Base
from database.models.knowledge import (
    KnowledgePage, KnowledgeElement, KnowledgeTransition, KnowledgePageScreenshot)
from agents.uog_manual_builder import UOGManualBuilder

import pytest_asyncio

@pytest_asyncio.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autocommit=False, autoflush=False)
    yield factory
    await engine.dispose()

@pytest.fixture
def fake_jpeg() -> bytes:
    buf = io.BytesIO(); Image.new("RGB", (640, 360), (128,128,128)).save(buf, "JPEG", quality=85)
    return buf.getvalue()

@pytest.fixture
def mock_detector():
    async def _d(frame, *, client=None, model_id=None):
        return [
            {"name":"设置","type":"button","bbox":[100,200,300,400],"zone":"左中","confidence":"high"},
            {"name":"导航","type":"icon","bbox":[500,600,550,650],"zone":"右下","confidence":"medium"},
        ]
    return _d

@pytest.mark.asyncio
async def test_count_and_clear_device_isolation(async_db, fake_jpeg):
    async with async_db() as db:
        db.add(KnowledgePage(page_id="p1", device_id="default", page_name="P1"))
        db.add(KnowledgePage(page_id="p2", device_id="other", page_name="P2"))
        db.add(KnowledgePageScreenshot(page_id="p1", device_id="default", image_hash="a",
                                       screenshot_bytes=fake_jpeg, phash=1, dhash=2))
        db.add(KnowledgePageScreenshot(page_id="p2", device_id="other", image_hash="b",
                                       screenshot_bytes=fake_jpeg, phash=3, dhash=4))
        await db.commit()
    b = UOGManualBuilder(async_db, device_id="default")
    assert (await b.count())["pages"] == 1
    deleted = await b.clear()
    assert deleted["pages"] == 1 and deleted["screenshots"] == 1
    async with async_db() as db:
        assert len((await db.execute(select(KnowledgePage).where(KnowledgePage.device_id=="other"))).scalars().all()) == 1
        assert len((await db.execute(select(KnowledgePageScreenshot).where(KnowledgePageScreenshot.device_id=="other"))).scalars().all()) == 1

@pytest.mark.asyncio
async def test_clear_empty_returns_zeros(async_db):
    assert await UOGManualBuilder(async_db).clear() == {"screenshots":0,"transitions":0,"elements":0,"pages":0}

@pytest.mark.asyncio
async def test_ingest_page_writes_all(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    rep = await b.ingest_page("/x.jpg", "uog_main", "主页面", description="d")
    assert rep["elements_inserted"] == 2 and rep["screenshot_saved"] is True
    async with async_db() as db:
        page = (await db.execute(select(KnowledgePage).where(KnowledgePage.page_id=="uog_main"))).scalar_one()
        assert page.page_name == "主页面"
        elems = (await db.execute(select(KnowledgeElement).where(KnowledgeElement.page_id=="uog_main"))).scalars().all()
        assert {e.element_id for e in elems} == {"uog_main_e00_设置","uog_main_e01_导航"}
        s = next(e for e in elems if e.display_text=="设置")
        pos = json.loads(s.position)
        assert pos["bbox"]==[0.1,0.2,0.3,0.4] and pos["zone"]=="左中" and s.function=="位于屏幕左中"
        ss = (await db.execute(select(KnowledgePageScreenshot).where(KnowledgePageScreenshot.page_id=="uog_main"))).scalar_one()
        assert ss.phash is not None and ss.dhash is not None and ss.source=="manual" and ss.is_reference is True

@pytest.mark.asyncio
async def test_ingest_page_upsert_replaces_elements(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_main", "V1")
    async def d2(frame, *, client=None, model_id=None):
        return [{"name":"新设置","type":"switch","bbox":[10,20,30,40],"zone":"左上","confidence":"high"}]
    b.detector = d2
    await b.ingest_page("/b.jpg", "uog_main", "V2")
    async with async_db() as db:
        assert (await db.execute(select(KnowledgePage).where(KnowledgePage.page_id=="uog_main"))).scalar_one().page_name == "V2"
        elems = (await db.execute(select(KnowledgeElement).where(KnowledgeElement.page_id=="uog_main"))).scalars().all()
        assert len(elems)==1 and elems[0].display_text=="新设置"

@pytest.mark.asyncio
async def test_ingest_page_no_detect(async_db, fake_jpeg):
    b = UOGManualBuilder(async_db, device_id="default", detector=None)
    b._read_image_file = lambda path: fake_jpeg
    rep = await b.ingest_page("/a.jpg", "uog_main", "主页面", detect=False)
    assert rep["elements_inserted"] == 0
    async with async_db() as db:
        assert (await db.execute(select(KnowledgePageScreenshot).where(KnowledgePageScreenshot.page_id=="uog_main"))).scalar_one_or_none() is not None

@pytest.mark.asyncio
async def test_resolve_trigger_variants(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_main", "主页面")
    assert await b.resolve_trigger("uog_main", "设置") == "uog_main_e00_设置"
    assert await b.resolve_trigger("uog_main", "置") == "uog_main_e00_设置"
    assert await b.resolve_trigger("uog_main", "uog_main_e01_导航") == "uog_main_e01_导航"
    assert await b.resolve_trigger("uog_main", [200,300,250,350]) == "uog_main_e00_设置"

@pytest.mark.asyncio
async def test_resolve_trigger_miss_synthesizes(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_main", "主页面")
    rid = await b.resolve_trigger("uog_main", "不存在按钮")
    assert "不存在按钮" in rid
    async with async_db() as db:
        e = (await db.execute(select(KnowledgeElement).where(KnowledgeElement.element_id==rid))).scalar_one()
        pos = json.loads(e.position)
        assert pos["zone"]=="中心" and pos["confidence"]=="synthetic"

@pytest.mark.asyncio
async def test_ingest_transition_deterministic_idempotent(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_main", "主页面")
    await b.ingest_page("/b.jpg", "uog_settings", "设置页")
    r1 = await b.ingest_transition("uog_main", "设置", "click", "uog_settings")
    assert r1["transition_id"] == "uog_main_to_uog_settings_via_uog_main_e00_设置"
    r2 = await b.ingest_transition("uog_main", "设置", "click", "uog_settings")
    assert r1["transition_id"] == r2["transition_id"]
    async with async_db() as db:
        assert len((await db.execute(select(KnowledgeTransition))).scalars().all()) == 1

@pytest.mark.asyncio
async def test_build_from_manifest_end_to_end(async_db, fake_jpeg):
    async def d(frame, *, client=None, model_id=None):
        return [{"name":"设置","type":"button","bbox":[100,200,300,400],"zone":"左中","confidence":"high"}]
    b = UOGManualBuilder(async_db, device_id="default", detector=d)
    b._read_image_file = lambda path: fake_jpeg
    async with async_db() as db:
        db.add(KnowledgePage(page_id="old", device_id="default", page_name="Old")); await db.commit()
    manifest = {"device_id":"default",
        "pages":[{"page_id":"uog_main","page_name":"主页面","image":"images/m.jpg"},
                 {"page_id":"uog_settings","page_name":"设置页","image":"images/s.jpg"}],
        "transitions":[{"source":"uog_main","trigger":"设置","action":"click","target":"uog_settings"}]}
    rep = await b.build_from_manifest(manifest, clear_first=True)
    assert rep["pages_processed"]==2 and rep["transitions_processed"]==1 and rep["errors"]==[]
    async with async_db() as db:
        assert (await db.execute(select(KnowledgePage).where(KnowledgePage.page_id=="old"))).scalar_one_or_none() is None
        assert len((await db.execute(select(KnowledgePage))).scalars().all()) == 2
        assert len((await db.execute(select(KnowledgeTransition))).scalars().all()) == 1

@pytest.mark.asyncio
async def test_ingest_gesture_transition(async_db, fake_jpeg, mock_detector):
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_app_list1", "应用列表1")
    r = await b.ingest_transition("uog_app_list1", "", "swipe_right", "uog_app_list2")
    assert r["transition_id"] == "uog_app_list1_to_uog_app_list2_via_swipe_right"
    assert r["resolved_trigger"] == ""
    async with async_db() as db:
        t = (await db.execute(select(KnowledgeTransition))).scalar_one()
        assert t.action == "swipe_right" and t.trigger_element_id == ""

@pytest.mark.asyncio
async def test_resolve_trigger_empty_does_not_match_real_element(async_db, fake_jpeg, mock_detector):
    """空 trigger 不应子串匹配到第一个真实元素，而应合成占位。"""
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    b._read_image_file = lambda path: fake_jpeg
    await b.ingest_page("/a.jpg", "uog_main", "主页面")
    rid = await b.resolve_trigger("uog_main", "")
    assert rid == "uog_main_e99_empty"
    async with async_db() as db:
        elems = (await db.execute(select(KnowledgeElement).where(
            KnowledgeElement.page_id == "uog_main"))).scalars().all()
        assert len(elems) == 3
        synthetic = [e for e in elems if e.element_id == rid]
        real = [e for e in elems if e.element_id != rid]
        assert len(synthetic) == 1
        assert len(real) == 2
        assert all("e99" not in e.element_id for e in real)
        assert synthetic[0].display_text == "synthetic"

@pytest.mark.asyncio
async def test_build_from_manifest_detect_runs_parallel(async_db, fake_jpeg):
    """检测调用应并发：用信号量记录峰值并发数，验证 >1。"""
    import asyncio
    state = {"cur": 0, "peak": 0}
    async def slow_detector(frame, *, client=None, model_id=None):
        state["cur"] += 1
        state["peak"] = max(state["peak"], state["cur"])
        await asyncio.sleep(0.05)
        state["cur"] -= 1
        return []
    b = UOGManualBuilder(async_db, device_id="default", detector=slow_detector)
    b._read_image_file = lambda path: fake_jpeg
    manifest = {"device_id": "default", "transitions": [],
                "pages": [{"page_id": f"uog_p{i}", "page_name": f"P{i}", "image": "x.jpg"} for i in range(4)]}
    rep = await b.build_from_manifest(manifest, page_concurrency=3)
    assert rep["pages_processed"] == 4 and rep["errors"] == []
    assert state["peak"] >= 2  # 确实并行（非串行）

@pytest.mark.asyncio
async def test_build_from_manifest_collects_page_errors(async_db, fake_jpeg, mock_detector):
    """单页失败不应中断其余页面，错误进 report.errors。"""
    b = UOGManualBuilder(async_db, device_id="default", detector=mock_detector)
    real_read = lambda path: fake_jpeg
    def read_or_fail(path):
        if "bad" in str(path):
            raise FileNotFoundError(path)
        return fake_jpeg
    b._read_image_file = read_or_fail
    manifest = {"device_id": "default", "transitions": [],
                "pages": [{"page_id": "uog_ok", "page_name": "OK", "image": "ok.jpg"},
                          {"page_id": "uog_bad", "page_name": "BAD", "image": "bad.jpg"}]}
    rep = await b.build_from_manifest(manifest, page_concurrency=2)
    assert rep["pages_processed"] == 1 and len(rep["errors"]) == 1 and "uog_bad" in rep["errors"][0]
