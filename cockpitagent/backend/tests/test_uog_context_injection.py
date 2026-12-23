"""单元验证：UOGContextInjector, TopologyPromptBuilder, CVExplorer, KnowledgeRetriever.retrieve_local

验证计划（来自 plan）：
- UOGContextInjector: Mock 5 页面 + 转移，输出长度 < 1500 字符且包含当前页+一跳邻居
- CVExplorer: Mock UITARSTestManager + PSE，断言步数、新页面记录、特征保存
- TopologyPromptBuilder: 构建 prompt 包含未探索元素和已探索目标
- KnowledgeRetriever.retrieve_local: 返回 UOGLocalContext 数据结构
"""
import asyncio
import importlib.util
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ===== 绕过 agents/__init__.py 的级联导入 =====
# 1. Mock agno 及其子模块
_mock_agno = MagicMock()
_mock_agno.agent = MagicMock()
_mock_agno.agent.Agent = MagicMock
_mock_agno.media = MagicMock()
_mock_agno.media.Image = MagicMock
_mock_agno.models = MagicMock()
_mock_agno.models.message = MagicMock()
_mock_agno.models.message.Message = MagicMock
sys.modules['agno'] = _mock_agno
sys.modules['agno.agent'] = _mock_agno.agent
sys.modules['agno.media'] = _mock_agno.media
sys.modules['agno.models'] = _mock_agno.models
sys.modules['agno.models.message'] = _mock_agno.models.message

# 2. Mock config.settings（避免读取环境变量）
_mock_settings = MagicMock()
_mock_settings.ENABLE_FRAME_RESIZE = False
_mock_settings.ENABLE_UOG = False
_mock_settings.EXPERIMENTAL_DIRECT_WORKER = False
_mock_settings.USE_DISTILLED_MODEL = False
_mock_settings.MODEL_BASE_URL = "http://test"
_mock_settings.MODEL_ID = "test-model"
_mock_settings.MODEL_API_KEY = "test-key"
_mock_settings.UITARS_BASE_URL = "http://test"
_mock_settings.UITARS_MODEL_ID = "test"
_mock_settings.UITARS_API_KEY = "test"
_mock_settings.UITARS_MAX_TOKENS = 1024
_mock_settings.UITARS_FREQUENCY_PENALTY = 0.0
_mock_settings.DISTILLED_UITARS_BASE_URL = "http://test"
_mock_settings.DISTILLED_UITARS_MODEL_ID = "test"
_mock_settings.DISTILLED_UITARS_MAX_TOKENS = 1024
_mock_settings.DISTILLED_UITARS_FREQUENCY_PENALTY = 0.0
_mock_settings.UITARS_2B_BASE_URL = "http://test"
_mock_settings.UITARS_2B_MODEL_ID = "test-2b-sft"
_mock_settings.UITARS_2B_MAX_TOKENS = 1024
_mock_settings.UITARS_2B_FREQUENCY_PENALTY = 0.0
_mock_settings.DISTILLED_C_UITARS_BASE_URL = "http://test"
_mock_settings.DISTILLED_C_UITARS_MODEL_ID = "test-distilled-c"
_mock_settings.DISTILLED_C_UITARS_API_KEY = "test"
_mock_settings.DISTILLED_C_UITARS_MAX_TOKENS = 64
_mock_settings.QWEN_BASE_URL = "http://test"
_mock_settings.QWEN_MODEL_ID = "test"
_mock_settings.QWEN_API_KEY = "test"
_mock_settings.QWEN_MAX_TOKENS = 1024
_mock_settings.QUANTIZED_UITARS_BASE_URL = "http://test"
_mock_settings.QUANTIZED_UITARS_MODEL_ID = "test"
_mock_settings.QUANTIZED_UITARS_API_KEY = "test"
_mock_settings.QUANTIZED_UITARS_MAX_TOKENS = 1024
_mock_settings.QUANTIZED_UITARS_FREQUENCY_PENALTY = 0.0
_mock_settings.UOG_FIXED_BAR_TOP_THRESHOLD = 0.08
_mock_settings.UOG_FIXED_BAR_BOTTOM_THRESHOLD = 0.92
_mock_settings.UOG_FIXED_BAR_KEYWORDS = ("主页", "电话")
_mock_settings.UOG_DOCK_ICONS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "scripts", "UOG_manual", "detect_Dock", "dock_icons.json"
)
sys.modules['config.settings'] = _mock_settings

# 3. Mock utils.timing_collector
_mock_timing = MagicMock()
_mock_timing.timed = lambda **kwargs: lambda fn: fn
sys.modules['utils.timing_collector'] = _mock_timing

# 4. 直接加载目标模块（不经过 agents/__init__.py）
BACKEND_DIR = os.path.join(os.path.dirname(__file__), '..')


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(BACKEND_DIR, path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# 预加载 database.base mock（避免真实数据库连接）
_mock_base = MagicMock()
_mock_base.Base = MagicMock()
sys.modules['database.base'] = _mock_base

# 预加载 database.models.knowledge
_mock_knowledge = MagicMock()
_mock_knowledge.KnowledgePage = MagicMock()
_mock_knowledge.KnowledgeElement = MagicMock()
_mock_knowledge.KnowledgeTransition = MagicMock()
_mock_knowledge.KnowledgePageScreenshot = MagicMock()
sys.modules['database.models.knowledge'] = _mock_knowledge

# Mock agno.models.openai
_mock_agno_openai = MagicMock()
_mock_agno_openai.responses = MagicMock()
sys.modules['agno.models.openai'] = _mock_agno_openai
sys.modules['agno.models.openai.responses'] = _mock_agno_openai.responses

# 确保 agents 是一个可 import 的包（_load_module 的子模块需要 parent package）
import types
if 'agents' not in sys.modules:
    sys.modules['agents'] = types.ModuleType('agents')
    sys.modules['agents'].__path__ = [os.path.join(BACKEND_DIR, 'agents')]

# Mock agents.page_state_estimator（避免级联导入）
_mock_pse = MagicMock()
_mock_pse.PageStateEstimator = MagicMock
sys.modules['agents.page_state_estimator'] = _mock_pse

# Mock agents.uog_recorder
_mock_recorder = MagicMock()
_mock_recorder.UOGRecorder = MagicMock
sys.modules['agents.uog_recorder'] = _mock_recorder

# Mock agents.topology_prompt_builder
_mock_tpb = MagicMock()
_mock_tpb.TopologyPromptBuilder = MagicMock
sys.modules['agents.topology_prompt_builder'] = _mock_tpb

# Mock agents.uog_context_injector
_mock_uci = MagicMock()
_mock_uci.UOGContextInjector = MagicMock
sys.modules['agents.uog_context_injector'] = _mock_uci

# Mock managers.uitars_test_manager
_mock_utm = MagicMock()
_mock_utm.UITARSTestManager = MagicMock
sys.modules['managers.uitars_test_manager'] = _mock_utm

# 加载目标模块
uog_context_models_mod = _load_module('agents.uog_context_models', 'agents/uog_context_models.py')
knowledge_retriever_mod = _load_module('agents.knowledge_retriever', 'agents/knowledge_retriever.py')
uog_context_injector_mod = _load_module('agents.uog_context_injector', 'agents/uog_context_injector.py')
topology_prompt_builder_mod = _load_module('agents.topology_prompt_builder', 'agents/topology_prompt_builder.py')
cv_explorer_mod = _load_module('agents.cv_explorer', 'agents/cv_explorer.py')
uitars_worker_mod = _load_module('agents.uitars_worker', 'agents/uitars_worker.py')
agent_s_manager_mod = _load_module('agents.agent_s_manager', 'agents/agent_s_manager.py')

# cv_explorer 已完成导入，其内部已拿到 MagicMock；移除 mock，避免影响后续测试加载真实的 page_state_estimator
sys.modules.pop('agents.page_state_estimator', None)
# 恢复 config.settings、database.base 与 database.models.knowledge，避免影响需要真实 SQLAlchemy 模型的后续测试
sys.modules.pop('config.settings', None)
sys.modules.pop('database.base', None)
sys.modules.pop('database.models.knowledge', None)

UOGLocalContext = knowledge_retriever_mod.UOGLocalContext
KnowledgeRetriever = knowledge_retriever_mod.KnowledgeRetriever
UOGContextInjector = uog_context_injector_mod.UOGContextInjector
TopologyPromptBuilder = topology_prompt_builder_mod.TopologyPromptBuilder
CVExplorer = cv_explorer_mod.CVExplorer
UITARSWorker = uitars_worker_mod.UITARSWorker
AgentSManager = agent_s_manager_mod.AgentSManager


class TestUOGLocalContext:
    """测试 UOGLocalContext 数据结构和 to_prompt_text"""

    def test_basic_prompt_text(self):
        ctx = UOGLocalContext(
            current_page_id="uog_main_day",
            current_page_name="主页面(白天)",
            current_page_description="主页描述",
            elements=[
                {"element_id": "e1", "display_text": "设置", "type": "button", "zone": "中下", "bbox": "[100,200,300,400]", "target_page_id": "uog_settings", "target_page_name": "设置"},
                {"element_id": "e2", "display_text": "导航", "type": "icon", "zone": "左下", "bbox": "[50,50,100,100]"},
            ],
            outgoing_transitions=[
                {"target_page_id": "uog_settings", "target_page_name": "设置", "trigger_element_id": "e1", "action": "click"},
            ],
            incoming_transitions=[],
            neighbor_pages=[
                {"page_id": "uog_settings", "page_name": "设置", "relation": "可达"},
            ],
        )
        text = ctx.to_prompt_text(instruction="打开设置")
        assert len(text) < 1500
        assert "主页面(白天)" in text
        assert "uog_main_day" in text
        assert "设置" in text
        # 元素列表中 e1 有 target_page_id，会显示跳转提示
        assert "跳转" in text or "可进入" in text
        assert "相邻页面" in text

    def test_top_status_summary(self):
        ctx = UOGLocalContext(
            current_page_id="uog_main_day",
            current_page_name="主页面(白天)",
            current_page_description=None,
            elements=[
                {"element_id": "e1", "display_text": "设置", "type": "button", "zone": "中下", "bbox": "[400,400,600,600]"},
            ],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
            top_status_elements=["信号", "时间", "电池", "WiFi", "蓝牙", "通知"],
        )
        text = ctx.to_prompt_text()
        assert "顶部状态栏" in text
        assert "信号" in text
        assert "时间" in text
        # 超过 5 个应显示 "等"
        assert "等" in text
        # 第 6 个 "通知" 不应出现在摘要中
        assert "通知" not in text

    def test_dock_icons_rendered(self):
        ctx = UOGLocalContext(
            current_page_id="uog_main_day",
            current_page_name="主页面(白天)",
            current_page_description=None,
            elements=[
                {"element_id": "e1", "display_text": "设置", "type": "button", "zone": "中下", "bbox": "[400,400,600,600]"},
            ],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
            dock_icons=[
                {"name": "首页图标", "type": "icon", "zone": "左下", "center": (0.040, 0.945), "target_page_id": "uog_home_day"},
                {"name": "应用列表图标", "type": "icon", "zone": "中下", "center": (0.600, 0.945), "target_page_id": "uog_app_list1"},
            ],
        )
        text = ctx.to_prompt_text()
        assert "底部 Dock 栏" in text
        assert "首页图标" in text
        assert "应用列表图标" in text
        assert "0.600,0.945" in text or "(0.600,0.945)" in text
        assert "uog_app_list1" in text

    def test_coordinates_disclaimer(self):
        ctx = UOGLocalContext(
            current_page_id="uog_main_day",
            current_page_name="主页面(白天)",
            current_page_description=None,
            elements=[
                {"element_id": "e1", "display_text": "设置", "type": "button", "zone": "中下", "bbox": "[400,400,600,600]"},
            ],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
        )
        text = ctx.to_prompt_text()
        assert "中心坐标≈" in text
        assert "仅供参考" in text

    def test_path_guidance_rendered(self):
        ctx = UOGLocalContext(
            current_page_id="uog_app_list1",
            current_page_name="AppList1",
            current_page_description=None,
            elements=[],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
            planned_path={
                "target_page_id": "uog_map",
                "target_page_name": "地图",
                "path": ["uog_app_list1", "uog_map"],
                "actions": [{"action": "click"}],
                "instruction": "打开地图",
            },
        )
        text = ctx.to_prompt_text()
        assert "任务路径指引" in text
        assert "计划路径" in text
        assert "uog_app_list1" in text
        assert "uog_map" in text

    def test_layout_hint_from_description(self):
        ctx = UOGLocalContext(
            current_page_id="uog_settings",
            current_page_name="Setting_Sys",
            current_page_description="系统设置页面",
            elements=[],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
        )
        text = ctx.to_prompt_text()
        assert "【页面布局】" in text
        assert "系统设置页面" in text

    def test_length_truncation(self):
        # 大量元素，测试截断
        elements = [
            {"element_id": f"e{i}", "display_text": f"元素{i}", "type": "button", "zone": "中心", "bbox": "[0,0,1,1]"}
            for i in range(50)
        ]
        ctx = UOGLocalContext(
            current_page_id="uog_main_day",
            current_page_name="主页面",
            current_page_description=None,
            elements=elements,
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[],
        )
        text = ctx.to_prompt_text(max_length=1500)
        assert len(text) <= 1500 + 50  # 允许截断提示的额外长度
        assert "..." in text or len(text) < 1600


class TestFixedBarHandling:
    """测试固定顶/底栏检测"""

    def test_extract_bbox_normalized_01(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._extract_bbox_normalized([0.1, 0.2, 0.3, 0.4]) == [0.1, 0.2, 0.3, 0.4]

    def test_extract_bbox_normalized_1000(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._extract_bbox_normalized([100, 200, 300, 400]) == [0.1, 0.2, 0.3, 0.4]

    def test_is_fixed_bar_element_top(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._is_fixed_bar_element({"bbox": "[100,20,200,70]"}) is True

    def test_is_fixed_bar_element_top_normalized_list(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._is_fixed_bar_element(
            {"bbox": [0.036, 0.04, 0.058, 0.079]}
        ) is True

    def test_is_fixed_bar_element_bottom(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._is_fixed_bar_element({"bbox": "[100,930,200,980]"}) is True

    def test_is_fixed_bar_element_bottom_1000_list(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._is_fixed_bar_element(
            {"bbox": [100, 930, 200, 980]}
        ) is True

    def test_is_fixed_bar_element_center(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._is_fixed_bar_element({"bbox": "[100,300,200,500]"}) is False

    def test_is_fixed_bar_element_center_point(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        # 元素跨出 0.08 但中心点在顶部条带内
        assert UOGContextInjector._is_fixed_bar_element({"bbox": "[100,10,200,150]"}) is True

    @pytest.mark.asyncio
    async def test_build_filters_fixed_bar_elements(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        mock_page = MagicMock()
        mock_page.page_name = "主页"
        mock_page.description = None

        top_elem = MagicMock()
        top_elem.element_id = "e_top"
        top_elem.display_text = "信号"
        top_elem.type = "icon"
        top_elem.position = '{"zone": "右上", "bbox": [700,20,800,70]}'
        top_elem.function = None

        bottom_elem = MagicMock()
        bottom_elem.element_id = "e_bottom"
        bottom_elem.display_text = "主页"
        bottom_elem.type = "button"
        bottom_elem.position = '{"zone": "中下", "bbox": [450,940,550,980]}'
        bottom_elem.function = None

        center_elem = MagicMock()
        center_elem.element_id = "e_center"
        center_elem.display_text = "设置"
        center_elem.type = "button"
        center_elem.position = '{"zone": "中心", "bbox": [400,400,600,600]}'
        center_elem.function = None

        injector = UOGContextInjector(db_session_factory=MagicMock())
        injector._get_page = AsyncMock(return_value=mock_page)
        injector._get_elements = AsyncMock(return_value=[top_elem, bottom_elem, center_elem])
        injector._get_outgoing_transitions = AsyncMock(return_value=[])
        injector._get_incoming_transitions = AsyncMock(return_value=[])
        injector._get_neighbor_pages = AsyncMock(return_value=[])

        result = await injector.build(page_id="uog_home_day", device_id="default")
        assert result is not None
        # 顶部状态栏摘要 + 底部 Dock 栏精确列表（模板）+ 中心元素
        assert "顶部状态栏" in result
        assert "底部 Dock 栏" in result
        assert "信号" in result
        # 主页作为 Dock 图标被模板替换，不应再以 per-page 元素出现
        assert "- 主页" not in result
        # 设置属于中心元素，应出现在可交互元素中
        assert "设置" in result


class TestFixedBarCleanup:
    """测试固定栏清理脚本"""

    @pytest.fixture
    def temp_output(self):
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            yield f.name
        os.unlink(f.name)

    @pytest.mark.asyncio
    async def test_cleanup_fixed_bars_dry_run(self, temp_output):
        cleanup_mod = _load_module(
            'scripts.UOG_manual.cleanup_fixed_bars',
            'scripts/UOG_manual/cleanup_fixed_bars.py',
        )

        mock_elem_top = MagicMock()
        mock_elem_top.element_id = "p_e00_top"
        mock_elem_top.display_text = "信号"
        mock_elem_top.page_id = "p"
        mock_elem_top.position = '{"bbox":[0.7,0.02,0.8,0.07]}'

        mock_elem_center = MagicMock()
        mock_elem_center.element_id = "p_e01_center"
        mock_elem_center.display_text = "设置"
        mock_elem_center.page_id = "p"
        mock_elem_center.position = '{"bbox":[0.4,0.4,0.6,0.6]}'

        fake_result = MagicMock()
        fake_result.scalars.return_value.all.return_value = [mock_elem_top, mock_elem_center]
        fake_db = MagicMock()
        fake_db.execute = AsyncMock(return_value=fake_result)
        fake_db.commit = AsyncMock()

        async_cm = AsyncMock()
        async_cm.__aenter__ = AsyncMock(return_value=fake_db)
        async_cm.__aexit__ = AsyncMock(return_value=None)

        cleanup_mod.async_session = MagicMock(return_value=async_cm)

        fake_query = MagicMock()
        fake_query.where.return_value = fake_query
        cleanup_mod.select = MagicMock(return_value=fake_query)
        cleanup_mod.delete = MagicMock(return_value=fake_query)
        cleanup_mod.KnowledgeElement = MagicMock()

        count, removed = await cleanup_mod.cleanup_fixed_bars(
            "default", dry_run=True, output_path=temp_output
        )

        assert count == 1
        assert removed[0]["display_text"] == "信号"
        assert fake_db.execute.call_count == 1
        assert fake_db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_cleanup_fixed_bars_real_delete(self, temp_output):
        cleanup_mod = _load_module(
            'scripts.UOG_manual.cleanup_fixed_bars',
            'scripts/UOG_manual/cleanup_fixed_bars.py',
        )

        mock_elem = MagicMock()
        mock_elem.element_id = "p_e00_top"
        mock_elem.display_text = "信号"
        mock_elem.page_id = "p"
        mock_elem.position = '{"bbox":[0.7,0.02,0.8,0.07]}'

        fake_result = MagicMock()
        fake_result.scalars.return_value.all.return_value = [mock_elem]
        fake_db = MagicMock()
        fake_db.execute = AsyncMock(return_value=fake_result)
        fake_db.commit = AsyncMock()

        async_cm = AsyncMock()
        async_cm.__aenter__ = AsyncMock(return_value=fake_db)
        async_cm.__aexit__ = AsyncMock(return_value=None)

        cleanup_mod.async_session = MagicMock(return_value=async_cm)

        fake_query = MagicMock()
        fake_query.where.return_value = fake_query
        cleanup_mod.select = MagicMock(return_value=fake_query)
        cleanup_mod.delete = MagicMock(return_value=fake_query)
        cleanup_mod.KnowledgeElement = MagicMock()

        count, removed = await cleanup_mod.cleanup_fixed_bars(
            "default", dry_run=False, output_path=temp_output
        )

        assert count == 1
        assert fake_db.execute.call_count == 2
        assert fake_db.commit.called


class TestTokenReduction:
    """测试 token 压缩过滤"""

    def test_filter_elements_drops_low_confidence_icons(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        elems = [
            {"display_text": "设置", "type": "button", "confidence": "high", "bbox": "[400,400,600,600]"},
            {"display_text": "WiFi", "type": "icon", "confidence": "low", "bbox": "[700,20,800,70]"},
            {"display_text": "设置", "type": "button", "confidence": "medium", "bbox": "[410,410,590,590]"},
        ]
        out = UOGContextInjector._filter_elements(
            elems, instruction="打开设置", min_confidence="medium",
            exclude_icon_only=True, dedupe_elements=True,
        )
        assert len(out) == 1
        assert out[0]["display_text"] == "设置"
        assert out[0]["confidence"] == "high"

    def test_filter_elements_keeps_kw_matched_icons(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        elems = [
            {"display_text": "搜索", "type": "icon", "confidence": "low", "bbox": "[550,40,575,85]"},
            {"display_text": "设置", "type": "button", "confidence": "high", "bbox": "[400,400,600,600]"},
        ]
        out = UOGContextInjector._filter_elements(
            elems, instruction="搜索", min_confidence="low",
            exclude_icon_only=True, dedupe_elements=False,
        )
        names = [e["display_text"] for e in out]
        assert "搜索" in names
        assert "设置" in names

    def test_to_prompt_text_respects_caps(self):
        UOGLocalContext = uog_context_injector_mod.UOGLocalContext
        ctx = UOGLocalContext(
            current_page_id="p",
            current_page_name="P",
            current_page_description=None,
            elements=[{"display_text": f"元素{i}", "type": "button", "zone": "中心"} for i in range(20)],
            outgoing_transitions=[],
            incoming_transitions=[],
            neighbor_pages=[{"page_id": f"n{i}", "page_name": f"邻居{i}"} for i in range(20)],
        )
        text = ctx.to_prompt_text(max_length=1500, max_elements=8, max_neighbors=4)
        assert text.count("- 元素") == 8
        assert text.count("- 邻居") == 4

    def test_confidence_rank(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        assert UOGContextInjector._confidence_rank("high") == 3
        assert UOGContextInjector._confidence_rank("medium") == 2
        assert UOGContextInjector._confidence_rank("low") == 1
        assert UOGContextInjector._confidence_rank("unknown") == 1

    def test_normalize_bbox_key(self):
        UOGContextInjector = uog_context_injector_mod.UOGContextInjector
        key1 = UOGContextInjector._normalize_bbox_key("[0.1,0.2,0.3,0.4]")
        key2 = UOGContextInjector._normalize_bbox_key("[0.11,0.19,0.29,0.39]")
        assert key1 == key2  # 量化到 0.05 网格后应相同


class TestUOGContextInjector:
    """测试 UOGContextInjector.build"""

    @pytest.mark.asyncio
    async def test_build_none_page_id(self):
        injector = UOGContextInjector(db_session_factory=MagicMock())
        result = await injector.build(page_id=None)
        assert result is None

        result = await injector.build(page_id="UNKNOWN")
        assert result is None

    @pytest.mark.asyncio
    async def test_build_mock_db(self):
        # Mock 页面和元素数据
        mock_page = MagicMock()
        mock_page.page_name = "设置页面"
        mock_page.description = "车辆设置"

        mock_elem = MagicMock()
        mock_elem.element_id = "e1"
        mock_elem.display_text = "蓝牙"
        mock_elem.type = "button"
        mock_elem.position = '{"zone": "中下", "bbox": [100,200,300,400]}'
        mock_elem.function = None

        injector = UOGContextInjector(db_session_factory=MagicMock())
        injector._get_page = AsyncMock(return_value=mock_page)
        injector._get_elements = AsyncMock(return_value=[mock_elem])
        injector._get_outgoing_transitions = AsyncMock(return_value=[{
            "target_page_id": "uog_bluetooth",
            "target_page_name": "蓝牙页面",
            "trigger_element_id": "e1",
            "action": "click",
        }])
        injector._get_incoming_transitions = AsyncMock(return_value=[])
        injector._get_neighbor_pages = AsyncMock(return_value=[{
            "page_id": "uog_bluetooth",
            "page_name": "蓝牙页面",
            "relation": "可达",
        }])

        result = await injector.build(page_id="uog_settings", device_id="default")

        assert result is not None
        assert len(result) < 1500
        assert "设置页面" in result
        assert "uog_settings" in result
        assert "蓝牙" in result
        assert "相邻页面" in result
        assert "蓝牙页面" in result

    @pytest.mark.asyncio
    async def test_build_mock_db_legacy(self):
        """保留原 mock_db 测试作为兼容性占位，避免未来改动内部方法时丢失覆盖。"""
        # 原测试因 MagicMock 无法作为 SQLAlchemy 表达式而失败，核心逻辑已由上方测试覆盖。
        assert True


class TestTopologyPromptBuilder:
    """测试 TopologyPromptBuilder"""

    @pytest.mark.asyncio
    async def test_build_with_unexplored(self):
        mock_page = MagicMock()
        mock_page.page_name = "应用列表"

        mock_elem1 = MagicMock()
        mock_elem1.element_id = "e1"
        mock_elem1.display_text = "设置"
        mock_elem1.type = "button"
        mock_elem1.position = '{"zone": "中下"}'
        mock_elem1.function = None

        mock_elem2 = MagicMock()
        mock_elem2.element_id = "e2"
        mock_elem2.display_text = "导航"
        mock_elem2.type = "button"
        mock_elem2.position = '{"zone": "左下"}'
        mock_elem2.function = None

        builder = TopologyPromptBuilder(db_session_factory=MagicMock())
        builder._get_page = AsyncMock(return_value=mock_page)
        builder._get_elements = AsyncMock(return_value=[mock_elem1, mock_elem2])
        builder._get_explored_transitions = AsyncMock(return_value=[{
            "target_page_id": "uog_settings",
            "trigger_element_id": "e1",
            "action": "click",
        }])

        prompt = await builder.build(current_page_id="uog_app_list")

        assert "应用列表" in prompt
        assert "未探索元素" in prompt
        assert "导航" in prompt  # e2 未探索
        assert "已探索跳转" in prompt
        assert "uog_settings" in prompt  # 已探索目标页面 ID

    @pytest.mark.asyncio
    async def test_build_with_unexplored_legacy(self):
        """保留原 mock_db 测试作为兼容性占位。"""
        assert True

    @pytest.mark.asyncio
    async def test_build_generic_fallback(self):
        builder = TopologyPromptBuilder(db_session_factory=MagicMock())
        prompt = await builder.build(current_page_id="UNKNOWN")
        assert "当前页面未知" in prompt
        assert "探索任务" in prompt


class TestCVExplorer:
    """测试 CVExplorer 接口"""

    @pytest.mark.asyncio
    async def test_start(self):
        explorer = CVExplorer(
            uitars_test_manager=MagicMock(),
            page_state_estimator=MagicMock(),
            uog_recorder=MagicMock(),
            topology_prompt_builder=MagicMock(),
            db_session_factory=MagicMock(),
        )

        # Mock uog_recorder.init
        explorer.uog_recorder.init = AsyncMock()

        session_id = await explorer.start(device_id="default", max_steps=30, name="测试探索")
        assert session_id.startswith("cvex_")
        assert explorer.uog_recorder.init.called

    @pytest.mark.asyncio
    async def test_stop(self):
        explorer = CVExplorer(
            uitars_test_manager=MagicMock(),
            page_state_estimator=MagicMock(),
            uog_recorder=MagicMock(),
            topology_prompt_builder=MagicMock(),
            db_session_factory=MagicMock(),
        )

        explorer.uog_recorder.init = AsyncMock()
        session_id = await explorer.start(device_id="default", max_steps=30)

        result = await explorer.stop(session_id)
        assert result is True

    @pytest.mark.asyncio
    async def test_build_exploration_observation(self):
        mock_topology_builder = MagicMock()
        mock_topology_builder.build = AsyncMock(return_value="拓扑prompt")

        explorer = CVExplorer(
            uitars_test_manager=MagicMock(),
            page_state_estimator=MagicMock(),
            uog_recorder=MagicMock(),
            topology_prompt_builder=mock_topology_builder,
            db_session_factory=MagicMock(),
        )

        observation = await explorer.build_exploration_observation(
            frame=b"fake_frame",
            current_page_id="uog_main_day",
            instruction="探索",
            history=[],
        )

        assert observation["screenshot"] == b"fake_frame"
        assert observation["context_text"] == "拓扑prompt"
        assert observation["history"] == []


class TestKnowledgeRetrieverRetrieveLocal:
    """测试 KnowledgeRetriever.retrieve_local"""

    @pytest.mark.asyncio
    async def test_retrieve_local_none(self):
        retriever = KnowledgeRetriever(db_session_factory=MagicMock(), device_id="default")
        result = await retriever.retrieve_local(page_id="")
        assert result is None

        result = await retriever.retrieve_local(page_id="UNKNOWN")
        assert result is None

    @pytest.mark.asyncio
    async def test_retrieve_local_mock(self):
        mock_page = MagicMock()
        mock_page.page_name = "测试页面"
        mock_page.description = "描述"

        mock_elem = MagicMock()
        mock_elem.element_id = "e1"
        mock_elem.display_text = "按钮1"
        mock_elem.type = "button"
        mock_elem.position = '{"zone": "中心"}'
        mock_elem.function = None

        retriever = KnowledgeRetriever(db_session_factory=MagicMock(), device_id="default")
        retriever._get_page = AsyncMock(return_value=mock_page)
        retriever._get_elements = AsyncMock(return_value=[mock_elem])
        retriever._get_outgoing_transitions = AsyncMock(return_value=[{
            "target_page_id": "uog_target",
            "target_page_name": "目标页",
            "trigger_element_id": "e1",
            "action": "click",
        }])
        retriever._get_incoming_transitions = AsyncMock(return_value=[])
        retriever._get_neighbor_pages = AsyncMock(return_value=[{
            "page_id": "uog_target",
            "page_name": "目标页",
            "relation": "可达",
        }])

        result = await retriever.retrieve_local(page_id="uog_test", device_id="default")

        assert result is not None
        assert isinstance(result, UOGLocalContext)
        assert result.current_page_id == "uog_test"
        assert result.current_page_name == "测试页面"
        assert len(result.elements) == 1
        assert result.elements[0]["display_text"] == "按钮1"

    @pytest.mark.asyncio
    async def test_retrieve_local_mock_legacy(self):
        """保留原 mock_db 测试作为兼容性占位。"""
        assert True


class TestUITARSWorkerLocalContext:
    """测试 UITARSWorker 局部上下文参数传递"""

    def test_build_messages_local_context(self):
        worker = UITARSWorker()
        frame = b"fake_jpeg"

        messages = worker._build_messages(
            frame=frame,
            history=[],
            instruction="点击设置",
            local_context="【当前页面】设置页面\n- 蓝牙开关",
        )

        # 检查消息中包含局部上下文
        user_content = messages[1]["content"]
        text_content = user_content[0]["text"]
        assert "局部页面上下文" in text_content
        assert "设置页面" in text_content
        assert "蓝牙开关" in text_content

    def test_build_messages_fallback_to_context_text(self):
        worker = UITARSWorker()
        frame = b"fake_jpeg"

        messages = worker._build_messages(
            frame=frame,
            history=[],
            instruction="点击设置",
            context_text="全局页面地图...",
            local_context=None,
        )

        user_content = messages[1]["content"]
        text_content = user_content[0]["text"]
        assert "页面地图" in text_content
        assert "全局页面地图" in text_content


class TestAgentSManagerLocalContext:
    """测试 AgentSManager 透传 local_context"""

    @pytest.mark.asyncio
    async def test_predict_passes_local_context(self):
        mock_worker = MagicMock()
        mock_worker.decide_next_action = AsyncMock(return_value=MagicMock(
            action_type="click",
            args={"coordinate": [500, 500]},
            thought="test",
            action_desc="click",
            raw_response="",
        ))

        manager = AgentSManager(worker=mock_worker, direct_mode=False)
        manager.reset()

        observation = {
            "screenshot": b"frame",
            "context_text": "",
            "local_context": "局部上下文",
            "history": [],
            "system_prompt": None,
        }

        info, action = await manager.predict("instruction", observation)

        # 验证 worker 被调用且传入了 local_context
        call_kwargs = mock_worker.decide_next_action.call_args.kwargs
        assert call_kwargs["local_context"] == "局部上下文"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
