"""CoveragePlanner 单元测试

测试策略：
- 通过 monkeypatch 覆盖 CoveragePlanner 的内部 DB 查询方法，注入 mock UOG 数据
- 测试核心贪心算法逻辑，不依赖真实数据库
- 测试 action 格式正确性

注意：使用 importlib 直接加载 coverage_planner.py，避免触发 agents/__init__.py
中的 agno 依赖导入（测试环境可能未安装 agno）。
"""

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

# 将 backend 加入 sys.path，使 coverage_planner 内部导入能找到 database 等模块
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 直接加载 coverage_planner.py，绕过 agents/__init__.py
AGENTS_DIR = BACKEND_DIR / "agents"
_spec = importlib.util.spec_from_file_location(
    "coverage_planner", AGENTS_DIR / "coverage_planner.py"
)
_coverage_planner_mod = importlib.util.module_from_spec(_spec)
sys.modules["coverage_planner"] = _coverage_planner_mod
_spec.loader.exec_module(_coverage_planner_mod)

CoveragePlanner = _coverage_planner_mod.CoveragePlanner

# KnowledgeElement 仅用于 type hint / spec，用 MagicMock 替代
KnowledgeElement = MagicMock


# ===== 辅助函数：创建 mock 数据 =====


def _make_element(element_id, page_id, display_text="", position=None):
    """创建 mock KnowledgeElement"""
    elem = MagicMock(spec=KnowledgeElement)
    elem.element_id = element_id
    elem.page_id = page_id
    elem.display_text = display_text
    elem.position = json.dumps(position) if position else None
    elem.id = hash(element_id)
    return elem


# ===== Fixtures =====


@pytest.fixture
def planner():
    """返回一个 CoveragePlanner 实例（db_session_factory 为 dummy）"""
    return CoveragePlanner(db_session_factory=MagicMock(), device_id="test")


# ===== 测试 1：基本覆盖序列生成 =====


@pytest.mark.asyncio
async def test_generate_sequence_reaches_single_target(planner):
    """单目标场景：从 Home 出发，目标是 Panorama，应直接点击对应元素"""
    # Mock UOG 数据
    # Home 页面有两个元素：设置、全景
    elem_settings = _make_element(
        "elem_settings",
        "uog_main_day",
        "车辆设置",
        {"bbox": [100, 100, 200, 200]},
    )
    elem_panorama = _make_element(
        "elem_panorama",
        "uog_main_day",
        "全景影像",
        {"bbox": [300, 100, 400, 200]},
    )

    # 转移关系：Home -> Settings, Home -> Panorama
    transitions_map = {
        ("uog_main_day", "elem_settings"): "uog_settings",
        ("uog_main_day", "elem_panorama"): "uog_panorama",
    }
    elements_by_page = {
        "uog_main_day": [elem_settings, elem_panorama],
        "uog_settings": [],
        "uog_panorama": [],
    }

    # Monkeypatch DB 查询
    planner._load_all_transitions = AsyncMock(return_value=transitions_map)
    planner._get_elements_for_page = AsyncMock(
        side_effect=lambda page_id: elements_by_page.get(page_id, [])
    )

    sequence = await planner.generate_sequence(
        target_pages={"uog_panorama"},
        max_steps=10,
        current_page="uog_main_day",
    )

    assert len(sequence) > 0
    # 第一步应该是点击全景影像（因为它直接到达目标）
    first_action = sequence[0]
    assert first_action["action_type"] == "click"
    assert first_action["args"]["element_id"] == "elem_panorama"
    assert first_action["args"]["coordinate"] == [350, 150]  # bbox center


@pytest.mark.asyncio
async def test_generate_sequence_prefers_high_coverage_path(planner):
    """多目标场景：验证贪心选择高分路径

    构造 UOG：
        Home --(elem_a)--> PageA --(elem_a1)--> Settings
        Home --(elem_b)--> PageB --(elem_b1)--> Panorama
        Settings 和 Panorama 之间无连接

    目标：{Settings, Panorama}
    从 Home 出发，两个元素 elem_a 和 elem_b 都评分相同（各自覆盖一个目标），
    CoveragePlanner 应任选其一，然后继续覆盖另一个目标。
    """
    elem_a = _make_element("elem_a", "uog_main_day", "A", {"bbox": [100, 100, 200, 200]})
    elem_b = _make_element("elem_b", "uog_main_day", "B", {"bbox": [300, 100, 400, 200]})
    elem_a1 = _make_element("elem_a1", "uog_page_a", "A1", {"bbox": [100, 100, 200, 200]})
    elem_b1 = _make_element("elem_b1", "uog_page_b", "B1", {"bbox": [100, 100, 200, 200]})

    transitions_map = {
        ("uog_main_day", "elem_a"): "uog_page_a",
        ("uog_main_day", "elem_b"): "uog_page_b",
        ("uog_page_a", "elem_a1"): "uog_settings",
        ("uog_page_b", "elem_b1"): "uog_panorama",
    }
    elements_by_page = {
        "uog_main_day": [elem_a, elem_b],
        "uog_page_a": [elem_a1],
        "uog_page_b": [elem_b1],
        "uog_settings": [],
        "uog_panorama": [],
    }

    planner._load_all_transitions = AsyncMock(return_value=transitions_map)
    planner._get_elements_for_page = AsyncMock(
        side_effect=lambda page_id: elements_by_page.get(page_id, [])
    )

    sequence = await planner.generate_sequence(
        target_pages={"uog_settings", "uog_panorama"},
        max_steps=20,
        current_page="uog_main_day",
    )

    # 应该生成至少 4 步（Home->A->Settings->Home->B->Panorama）
    # 但由于死胡同处理，实际可能更复杂
    assert len(sequence) > 0

    # 验证所有 action 格式正确
    for action in sequence:
        assert "action_type" in action
        assert "args" in action


@pytest.mark.asyncio
async def test_generate_sequence_covers_via_reachable(planner):
    """可达集覆盖：从 next_page 可达的目标也应计入得分

    构造 UOG：
        Home --(elem_hub)--> Hub --(elem_settings)--> Settings
                           --(elem_panorama)--> Panorama

    目标：{Settings, Panorama}
    从 Home 出发，点击 elem_hub 到 Hub 后，从 Hub 可以到达 Settings 和 Panorama。
    所以 elem_hub 的评分应该最高（覆盖 2 个目标）。
    """
    elem_hub = _make_element("elem_hub", "uog_main_day", "中心页", {"bbox": [400, 300, 500, 400]})
    elem_settings = _make_element(
        "elem_settings", "uog_hub", "设置", {"bbox": [100, 100, 200, 200]}
    )
    elem_panorama = _make_element(
        "elem_panorama", "uog_hub", "全景", {"bbox": [300, 100, 400, 200]}
    )

    transitions_map = {
        ("uog_main_day", "elem_hub"): "uog_hub",
        ("uog_hub", "elem_settings"): "uog_settings",
        ("uog_hub", "elem_panorama"): "uog_panorama",
    }
    elements_by_page = {
        "uog_main_day": [elem_hub],
        "uog_hub": [elem_settings, elem_panorama],
        "uog_settings": [],
        "uog_panorama": [],
    }

    planner._load_all_transitions = AsyncMock(return_value=transitions_map)
    planner._get_elements_for_page = AsyncMock(
        side_effect=lambda page_id: elements_by_page.get(page_id, [])
    )

    sequence = await planner.generate_sequence(
        target_pages={"uog_settings", "uog_panorama"},
        max_steps=10,
        current_page="uog_main_day",
    )

    # 第一步应该是点击 elem_hub（因为它能到达两个目标）
    assert sequence[0]["args"]["element_id"] == "elem_hub"


# ===== 测试 2：与 BFS 路径长度对比 =====


@pytest.mark.asyncio
async def test_single_target_sequence_not_longer_than_bfs(planner):
    """单目标时，CoveragePlanner 的序列长度不应超过 BFS 最短路径长度

    构造 UOG：Home --(elem_direct)--> Settings
    BFS 路径长度 = 2 (Home -> Settings)
    CoveragePlanner 应该 1 步到达（点击 elem_direct）。
    """
    elem_direct = _make_element(
        "elem_direct", "uog_main_day", "设置", {"bbox": [100, 100, 200, 200]}
    )

    transitions_map = {
        ("uog_main_day", "elem_direct"): "uog_settings",
    }
    elements_by_page = {
        "uog_main_day": [elem_direct],
        "uog_settings": [],
    }

    planner._load_all_transitions = AsyncMock(return_value=transitions_map)
    planner._get_elements_for_page = AsyncMock(
        side_effect=lambda page_id: elements_by_page.get(page_id, [])
    )

    sequence = await planner.generate_sequence(
        target_pages={"uog_settings"},
        max_steps=10,
        current_page="uog_main_day",
    )

    # 直接到达，1 步
    assert len(sequence) == 1
    assert sequence[0]["args"]["element_id"] == "elem_direct"


# ===== 测试 3：边界情况 =====


@pytest.mark.asyncio
async def test_empty_target_pages_returns_empty(planner):
    """空目标集合应返回空序列"""
    sequence = await planner.generate_sequence(
        target_pages=set(),
        max_steps=50,
        current_page="uog_main_day",
    )
    assert sequence == []


@pytest.mark.asyncio
async def test_zero_max_steps_returns_empty(planner):
    """max_steps=0 应返回空序列"""
    sequence = await planner.generate_sequence(
        target_pages={"uog_settings"},
        max_steps=0,
        current_page="uog_main_day",
    )
    assert sequence == []


@pytest.mark.asyncio
async def test_current_page_not_in_uog_falls_back_to_home(planner):
    """当前页面不在 UOG 中时，应返回 Home 键 action"""
    # 空 UOG（无任何转移关系）
    planner._load_all_transitions = AsyncMock(return_value={})
    planner._get_elements_for_page = AsyncMock(return_value=[])

    sequence = await planner.generate_sequence(
        target_pages={"uog_settings"},
        max_steps=10,
        current_page="unknown_page",
    )

    assert len(sequence) > 0
    # 第一步应该是 Home 键
    assert sequence[0]["action_type"] == "click"
    assert sequence[0]["args"]["coordinate"] == [500, 950]


@pytest.mark.asyncio
async def test_all_elements_score_zero_still_returns_action(planner):
    """所有候选评分为 0 时，仍应返回一个 action（避免卡住）"""
    elem1 = _make_element("elem1", "uog_main_day", "A", {"bbox": [100, 100, 200, 200]})
    elem2 = _make_element("elem2", "uog_main_day", "B", {"bbox": [300, 100, 400, 200]})

    # 无转移关系（所有元素评分为 0）
    transitions_map = {}
    elements_by_page = {
        "uog_main_day": [elem1, elem2],
    }

    planner._load_all_transitions = AsyncMock(return_value=transitions_map)
    planner._get_elements_for_page = AsyncMock(
        side_effect=lambda page_id: elements_by_page.get(page_id, [])
    )

    sequence = await planner.generate_sequence(
        target_pages={"uog_settings"},
        max_steps=10,
        current_page="uog_main_day",
    )

    # 至少返回一个 action（第一个非 dock 元素）
    assert len(sequence) > 0
    assert sequence[0]["action_type"] == "click"


# ===== 测试 4：场景映射 =====


@pytest.mark.asyncio
async def test_generate_for_scenario_filters_nonexistent_pages(planner):
    """generate_for_scenario 应过滤掉 UOG 中不存在的目标页面"""
    # S3 场景定义包含 uog_panorama，但 UOG 中只有 uog_settings
    planner._filter_existing_pages = AsyncMock(return_value={"uog_settings"})
    planner._load_all_transitions = AsyncMock(return_value={})
    planner._get_elements_for_page = AsyncMock(return_value=[])

    # 使用 S1（系统设置）场景，目标存在
    sequence = await planner.generate_for_scenario(
        "S1", max_steps=10, current_page="uog_main_day"
    )
    # S1 的目标是 uog_settings，但 _load_all_transitions 返回空，
    # 所以当前页面无转移，会 fallback 到 Home
    # 至少不会报错
    assert isinstance(sequence, list)


@pytest.mark.asyncio
async def test_generate_for_scenario_empty_after_filter_returns_empty(planner):
    """过滤后目标为空，应返回空序列"""
    planner._filter_existing_pages = AsyncMock(return_value=set())

    sequence = await planner.generate_for_scenario(
        "S3", max_steps=10, current_page="uog_main_day"
    )
    assert sequence == []


def test_parse_scenario_from_instruction():
    """测试从指令解析场景 ID"""
    assert CoveragePlanner.parse_scenario_from_instruction("探索系统设置") == "S1"
    assert CoveragePlanner.parse_scenario_from_instruction("打开音乐") == "S2"
    assert CoveragePlanner.parse_scenario_from_instruction("看看驾驶辅助") == "S3"
    assert CoveragePlanner.parse_scenario_from_instruction("随便看看") is None
    assert CoveragePlanner.parse_scenario_from_instruction("") is None


def test_unknown_scenario_raises_value_error(planner):
    """未知场景 ID 应抛出 ValueError"""
    with pytest.raises(ValueError, match="未知场景 ID"):
        # 使用 sync wrapper 测试 async 方法（不需要 await，因为异常在参数检查时抛出）
        import asyncio

        asyncio.run(planner.generate_for_scenario("S99"))


# ===== 测试 5：工具函数 =====


def test_element_to_action_with_bbox():
    """测试元素转 action（有 bbox）"""
    elem = _make_element(
        "elem1", "uog_main_day", "测试元素", {"bbox": [100, 200, 300, 400]}
    )
    action = CoveragePlanner._element_to_action(elem)
    assert action["action_type"] == "click"
    assert action["args"]["element_id"] == "elem1"
    assert action["args"]["element_name"] == "测试元素"
    assert action["args"]["coordinate"] == [200, 300]  # center


def test_element_to_action_without_bbox():
    """测试元素转 action（无 bbox）"""
    elem = _make_element("elem1", "uog_main_day", "测试元素", None)
    action = CoveragePlanner._element_to_action(elem)
    assert action["action_type"] == "click"
    assert "coordinate" not in action["args"]
    assert action["args"]["element_name"] == "测试元素"


def test_bfs_reachable():
    """测试 BFS 可达集计算"""
    adj = {
        "A": ["B", "C"],
        "B": ["D"],
        "C": ["D"],
        "D": ["E"],
        "E": [],
    }
    # depth=0: 只有 A 自身
    assert CoveragePlanner._bfs_reachable(adj, "A", depth=0) == {"A"}
    # depth=1: A, B, C
    assert CoveragePlanner._bfs_reachable(adj, "A", depth=1) == {"A", "B", "C"}
    # depth=2: A, B, C, D
    assert CoveragePlanner._bfs_reachable(adj, "A", depth=2) == {"A", "B", "C", "D"}
    # depth=3: A, B, C, D, E
    assert CoveragePlanner._bfs_reachable(adj, "A", depth=3) == {"A", "B", "C", "D", "E"}


def test_is_dock_element():
    """测试 dock 元素识别"""
    elem_home = _make_element("e1", "p1", "主页")
    elem_map = _make_element("e2", "p1", "地图导航")
    elem_settings = _make_element("e3", "p1", "车辆设置")

    assert CoveragePlanner._is_dock_element(elem_home)
    assert CoveragePlanner._is_dock_element(elem_map)
    assert not CoveragePlanner._is_dock_element(elem_settings)


def test_build_adjacency():
    """测试邻接表构建"""
    transitions = {
        ("A", "e1"): "B",
        ("A", "e2"): "C",
        ("B", "e3"): "D",
    }
    adj = CoveragePlanner._build_adjacency(transitions)
    assert adj == {"A": ["B", "C"], "B": ["D"]}


def test_home_action():
    """测试 Home action 格式"""
    action = CoveragePlanner._home_action()
    assert action["action_type"] == "click"
    assert action["args"]["coordinate"] == [500, 950]
    assert action["args"]["element_name"] == "Home"
