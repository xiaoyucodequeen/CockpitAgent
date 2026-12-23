"""模拟脚本单元测试"""
import json
import os
import tempfile

import numpy as np
import cv2
import pytest

from simulate.engine.action_visualizer import ActionVisualizer
from simulate.engine.output_saver import OutputSaver
from simulate.engine.frame_processor import FrameProcessor


# ===== ActionVisualizer 测试 =====


class TestActionVisualizer:
    """动作可视化测试"""

    @pytest.fixture
    def visualizer(self):
        return ActionVisualizer()

    @pytest.fixture
    def dummy_roi(self):
        """创建 800x600 的测试 ROI 图像"""
        return np.zeros((600, 800, 3), dtype=np.uint8)

    @pytest.fixture
    def roi_info(self):
        return {"roi_size": (800, 600)}

    def _expected_shape(self, roi):
        """扩展画布后的期望尺寸"""
        h, w = roi.shape[:2]
        return (h + ActionVisualizer.TOP_BAR_H + ActionVisualizer.BOTTOM_PANEL_H, w, 3)

    def test_draw_click(self, visualizer, dummy_roi, roi_info):
        """测试点击动作可视化"""
        action = {
            "action_type": "click",
            "args": {"coordinate": [500, 500], "component": "设置按钮"},
            "thought": "点击设置按钮",
            "action_desc": "click(start_box='(0.500,0.500)')",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)

        # 画布已扩展：高度 = 原高度 + 顶部栏 + 底部栏
        assert result.shape == self._expected_shape(dummy_roi)
        # 检查不是全黑（应该绘制了内容）
        assert not np.array_equal(result, np.zeros(result.shape, dtype=np.uint8))

    def test_draw_swipe(self, visualizer, dummy_roi, roi_info):
        """测试滑动动作可视化"""
        action = {
            "action_type": "swipe",
            "args": {"coordinate": [500, 500], "direction": "right"},
            "thought": "向右滑动",
            "action_desc": "swipe(start_box='(0.500,0.500)', direction='right')",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)
        assert result.shape == self._expected_shape(dummy_roi)
        assert not np.array_equal(result, np.zeros(result.shape, dtype=np.uint8))

    def test_draw_wait(self, visualizer, dummy_roi, roi_info):
        """测试等待动作可视化"""
        action = {
            "action_type": "wait",
            "args": {"time": 2.0},
            "thought": "等待页面加载",
            "action_desc": "wait()",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)
        assert result.shape == self._expected_shape(dummy_roi)

    def test_draw_unknown_action(self, visualizer, dummy_roi, roi_info):
        """测试未知动作类型不崩溃"""
        action = {
            "action_type": "unknown_type",
            "args": {},
            "thought": "未知动作",
            "action_desc": "unknown()",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)
        assert result.shape == self._expected_shape(dummy_roi)

    def test_click_coordinate_conversion(self, visualizer, dummy_roi, roi_info):
        """测试点击坐标从归一化到像素的转换（考虑顶部偏移）"""
        # 归一化坐标 [500, 500] → ROI 像素坐标 (400, 300) for 800x600
        action = {
            "action_type": "click",
            "args": {"coordinate": [500, 500], "component": "test"},
            "thought": "",
            "action_desc": "click(start_box='(0.500,0.500)')",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)
        roi_w, roi_h = roi_info["roi_size"]
        expected_x = int(500 / 1000 * roi_w)
        expected_y = int(500 / 1000 * roi_h)
        # 检查该位置（加上顶部偏移后）不是黑色
        pixel = result[expected_y + ActionVisualizer.TOP_BAR_H, expected_x]
        assert not np.array_equal(pixel, [0, 0, 0])

    def test_swipe_arrow_direction(self, visualizer, dummy_roi, roi_info):
        """测试滑动箭头方向"""
        for direction in ["up", "down", "left", "right"]:
            action = {
                "action_type": "swipe",
                "args": {"coordinate": [500, 500], "direction": direction},
                "thought": "",
                "action_desc": f"swipe(direction='{direction}')",
            }
            result = visualizer.draw(dummy_roi.copy(), action, roi_info)
            assert result.shape == self._expected_shape(dummy_roi)

    def test_image_region_not_covered(self, visualizer, dummy_roi, roi_info):
        """测试原图区域像素不被文字栏覆盖"""
        # 在 ROI 中填充一个特定颜色
        dummy_roi[:] = (50, 100, 150)
        action = {
            "action_type": "wait",
            "args": {"time": 1.0},
            "thought": "等待",
            "action_desc": "wait()",
        }
        result = visualizer.draw(dummy_roi, action, roi_info)
        # 原图区域应保持一致
        top = ActionVisualizer.TOP_BAR_H
        h, w = dummy_roi.shape[:2]
        np.testing.assert_array_equal(
            result[top:top + h, 0:w], dummy_roi
        )


# ===== FrameProcessor 测试 =====


class TestFrameProcessor:
    """帧处理器测试"""

    @pytest.fixture
    def processor(self):
        return FrameProcessor()

    @pytest.fixture
    def dummy_jpeg(self):
        """创建一张假的 JPEG 图像 bytes"""
        img = np.zeros((600, 800, 3), dtype=np.uint8)
        _, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()

    @pytest.mark.asyncio
    async def test_process_disable_roi(self, processor, dummy_jpeg):
        """禁用 ROI 时返回原图"""
        roi_bytes, roi_info = await processor.process(dummy_jpeg, enable_roi=False)
        assert roi_bytes == dummy_jpeg
        assert roi_info["roi_size"] == (800, 600)
        assert roi_info["bbox_frame"] == (0, 0, 800, 600)


# ===== OutputSaver 测试 =====


class TestOutputSaver:
    """输出保存器测试"""

    @pytest.fixture
    def temp_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            yield tmpdir

    @pytest.fixture
    def saver(self, temp_dir):
        return OutputSaver(output_dir=temp_dir)

    def test_create_session_dir(self, saver):
        """测试创建会话目录"""
        dir_path = saver.create_session_dir("test_session")
        assert os.path.exists(dir_path)
        assert "test_session" in dir_path

    def test_save_step(self, saver):
        """测试保存单步输出"""
        session_dir = saver.create_session_dir("test")

        # 创建测试图像
        original = np.zeros((300, 400, 3), dtype=np.uint8)
        roi = np.zeros((200, 300, 3), dtype=np.uint8)
        annotated = np.zeros((200, 300, 3), dtype=np.uint8)

        step_data = {
            "step": 1,
            "action": {"action_type": "click", "args": {"coordinate": [500, 500]}},
            "success": True,
            "session_id": "test",
        }

        paths = saver.save_step(session_dir, 1, original, roi, annotated, step_data)

        # 检查所有文件是否存在
        assert os.path.exists(paths["original"])
        assert os.path.exists(paths["roi"])
        assert os.path.exists(paths["annotated"])
        assert os.path.exists(paths["log"])

        # 检查 JSON 内容
        with open(paths["log"], "r", encoding="utf-8") as f:
            loaded = json.load(f)
        assert loaded["step"] == 1
        assert loaded["session_id"] == "test"

    def test_save_session_summary(self, saver):
        """测试保存会话汇总"""
        session_dir = saver.create_session_dir("test")
        summary = {
            "session_id": "test",
            "total_steps": 5,
            "history": [{"step": 1, "action_type": "click"}],
        }
        path = saver.save_session_summary(session_dir, summary)
        assert os.path.exists(path)
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        assert loaded["total_steps"] == 5


# ===== PSE + UOG 初始化器测试 =====


class TestPSEUOGInitializer:
    """测试 PSE + UOG 初始化器"""

    @pytest.mark.asyncio
    async def test_initialize_returns_components(self):
        """初始化应返回 PageStateEstimator 和 UOGContextInjector"""
        from unittest.mock import AsyncMock
        from simulate.engine.pse_uog_initializer import PSEUOGInitializer
        from agents.uog_context_injector import UOGContextInjector
        from agents.page_state_estimator import PageStateEstimator

        init = PSEUOGInitializer(
            db_session_factory=AsyncMock(), device_id="default"
        )
        # 绕过真实 DB 查询
        init._load_uog = AsyncMock(return_value=({}, {"uog_home_day"}))
        pse, injector = await init.initialize()

        assert isinstance(pse, PageStateEstimator)
        assert isinstance(injector, UOGContextInjector)


class TestSimulateSessionUOGPSE:
    """测试 SimulateSession 的 PSE + UOG 局部上下文注入"""

    @pytest.fixture
    def fake_jpeg(self):
        """创建一张有效 JPEG 帧"""
        img = np.zeros((600, 800, 3), dtype=np.uint8)
        _, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()

    @pytest.mark.asyncio
    async def test_run_step_passes_local_context(self, fake_jpeg):
        """启用 local_context 时，observation 应包含 UOG 上下文"""
        from unittest.mock import AsyncMock, MagicMock
        from simulate.engine.simulator import SimulateSession

        sess = SimulateSession(
            instruction="打开设置",
            session_id="s1",
            enable_local_context=True,
            enable_pse=True,
            device_id="default",
        )
        # 跳过 init_components，手动注入 manager
        sess.manager_factory = MagicMock()
        manager = sess.manager_factory.get_manager.return_value
        manager.predict = AsyncMock(return_value=(
            {"subtask": ""},
            {"action_type": "click", "args": {"coordinate": [100, 200]}, "thought": "t"},
        ))
        manager.report_action_result = AsyncMock()

        mock_pse = MagicMock()
        mock_pse.estimate = AsyncMock()
        mock_pse.get_most_likely_page = MagicMock(return_value="uog_home_day")
        sess.page_state_estimator = mock_pse

        mock_injector = MagicMock()
        mock_injector.build = AsyncMock(return_value="## 当前页面：主页\n- 设置")
        sess.uog_context_injector = mock_injector

        await sess.run_step(fake_jpeg)

        kw = manager.predict.call_args.kwargs
        assert "observation" in kw
        assert kw["observation"]["local_context"] == "## 当前页面：主页\n- 设置"
        assert kw["observation"]["context_text"] == ""

    @pytest.mark.asyncio
    async def test_run_step_passes_target_and_path(self, fake_jpeg):
        """启用 local_context 且路径可达时，应向 injector 传入 target_page_id 与 planned_path"""
        from unittest.mock import AsyncMock, MagicMock
        from simulate.engine.simulator import SimulateSession

        sess = SimulateSession(
            instruction="打开地图",
            session_id="s1-path",
            enable_local_context=True,
            enable_pse=True,
            device_id="default",
        )
        sess.manager_factory = MagicMock()
        manager = sess.manager_factory.get_manager.return_value
        manager.predict = AsyncMock(return_value=(
            {"subtask": ""},
            {"action_type": "click", "args": {"coordinate": [100, 200]}, "thought": "t"},
        ))
        manager.report_action_result = AsyncMock()

        mock_pse = MagicMock()
        mock_pse.estimate = AsyncMock()
        mock_pse.get_most_likely_page = MagicMock(return_value="uog_home_day")
        sess.page_state_estimator = mock_pse

        mock_injector = MagicMock()
        mock_injector.build = AsyncMock(return_value="## 当前页面上下文\n路径指引")
        sess.uog_context_injector = mock_injector

        sess.target_page_id = "uog_map"
        sess.target_page_name = "地图"
        sess._navigator = MagicMock()
        sess._navigator.find_paths = AsyncMock(return_value=[{
            "target_page_id": "uog_map",
            "target_page_name": "地图",
            "path": ["uog_home_day", "uog_map"],
            "actions": [{"action": "click"}],
        }])

        await sess.run_step(fake_jpeg)

        kw = mock_injector.build.call_args.kwargs
        assert kw.get("target_page_id") == "uog_map"
        planned = kw.get("planned_path")
        assert planned is not None
        assert planned["path"] == ["uog_home_day", "uog_map"]

        """未启用开关时，observation 应保持原有结构"""
        from unittest.mock import AsyncMock, MagicMock
        from simulate.engine.simulator import SimulateSession

        sess = SimulateSession(instruction="打开设置", session_id="s2")
        sess.manager_factory = MagicMock()
        manager = sess.manager_factory.get_manager.return_value
        manager.predict = AsyncMock(return_value=(
            {},
            {"action_type": "click", "args": {"coordinate": [100, 200]}, "thought": "t"},
        ))
        manager.report_action_result = AsyncMock()

        await sess.run_step(fake_jpeg)
        kw = manager.predict.call_args.kwargs
        assert kw["observation"]["local_context"] is None
        assert "context_text" in kw["observation"]


# ===== CLI 参数解析测试 =====


def test_cli_parser_pse_and_local_context_flags():
    """CLI 默认开启 PSE 和 local context，支持 --no-pse / --no-local-context 关闭"""
    from simulate.cli import build_parser

    parser = build_parser()

    # 默认：PSE 和 local context 都开启
    args = parser.parse_args([
        "single", "--image", "x.jpg", "--instruction", "test", "--device-id", "default",
    ])
    assert getattr(args, 'disable_pse', False) is False
    assert getattr(args, 'disable_local_context', False) is False
    assert args.device_id == "default"

    # 显式关闭
    args2 = parser.parse_args([
        "single", "--image", "x.jpg", "--instruction", "test",
        "--no-pse", "--no-local-context",
    ])
    assert args2.disable_pse is True
    assert args2.disable_local_context is True


# ===== SimulateSession 集成测试（mock） =====


class TestSimulateSessionMock:
    """使用 mock 数据测试 SimulateSession"""

    @pytest.mark.asyncio
    async def test_create_session_mock(self):
        """测试创建会话（mock 组件）"""
        from simulate.engine.simulator import SimulateSession

        session = SimulateSession("test_001", "打开设置")
        await session.init_components()

        assert session.session_id == "test_001"
        assert session.instruction == "打开设置"
        assert session.manager_factory is not None
        assert session.safety_gate is not None

    @pytest.mark.asyncio
    async def test_run_step_with_mock_manager(self):
        """测试单步执行（mock Manager）"""
        from simulate.engine.simulator import SimulateSession
        from unittest.mock import AsyncMock

        session = SimulateSession("test_002", "打开设置", enable_safety=False)
        await session.init_components()

        # Mock Manager.predict() 返回固定结果
        mock_info = {"plan": "点击设置"}
        mock_action = {
            "action_type": "click",
            "args": {"coordinate": [500, 500], "component": "设置"},
            "thought": "点击设置按钮",
            "action_desc": "click(start_box='(0.500,0.500)')",
        }

        manager = session.manager_factory.get_manager("test_002")
        manager.predict = AsyncMock(return_value=(mock_info, mock_action))
        manager.report_action_result = AsyncMock()

        # 创建假帧（有效 JPEG）
        img = np.zeros((600, 800, 3), dtype=np.uint8)
        _, buf = cv2.imencode(".jpg", img)
        fake_frame = buf.tobytes()

        result = await session.run_step(fake_frame)

        assert result["step"] == 1
        assert result["action"]["action_type"] == "click"
        assert result["success"] is True
        assert result["manager_info"] == mock_info
        assert len(session.history) == 1

    @pytest.mark.asyncio
    async def test_run_step_returns_timing(self):
        """验证 run_step() 返回结果包含 timing 字段"""
        from simulate.engine.simulator import SimulateSession
        from unittest.mock import AsyncMock

        session = SimulateSession("test_003", "打开设置", enable_safety=False)
        await session.init_components()

        mock_info = {"plan": "点击设置"}
        mock_action = {
            "action_type": "click",
            "args": {"coordinate": [500, 500]},
            "thought": "点击设置按钮",
            "action_desc": "click(start_box='(0.500,0.500)')",
        }

        manager = session.manager_factory.get_manager("test_003")
        manager.predict = AsyncMock(return_value=(mock_info, mock_action))
        manager.report_action_result = AsyncMock()

        img = np.zeros((600, 800, 3), dtype=np.uint8)
        _, buf = cv2.imencode(".jpg", img)
        fake_frame = buf.tobytes()

        result = await session.run_step(fake_frame)

        assert "timing" in result
        timing = result["timing"]
        assert "total_step_ms" in timing
        assert timing["total_step_ms"] >= 0
        assert "manager_predict_ms" in timing
        assert "oracle_execute_ms" in timing
        assert "worker_api_call_ms" in timing
        assert result["success"] is True


@pytest.mark.asyncio
async def test_uog_receives_none_when_current_pse_frame_is_unknown():
    """PSE 本帧 UNKNOWN 时，UOG 不得收到上一帧缓存页面。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from simulate.engine.simulator import SimulateSession

    session = SimulateSession(
        session_id="unknown-page-regression",
        instruction="测试",
        enable_safety=False,
        enable_pse=True,
        enable_uog_controller=True,
        resize_ratio=1.0,
    )
    session.current_page_id = "stale_previous_page"

    pse = MagicMock()
    pse.estimate = AsyncMock()
    pse.get_most_likely_page.return_value = None
    session.page_state_estimator = pse

    decision = SimpleNamespace(
        action_type="wait",
        expected_page_id="expected_target",
        path_step=1,
        to_dict=lambda: {"action_type": "wait"},
    )
    controller = MagicMock()
    controller.started = True
    controller.phase.value = "verifying"
    controller.observe_page = AsyncMock()
    controller.next_action.return_value = decision
    controller.report_action_result = AsyncMock()
    controller.state_summary.return_value = {}
    session.uog_controller = controller

    manager = MagicMock()
    manager.predict = AsyncMock(
        return_value=(
            {},
            {
                "action_type": "wait",
                "args": {"time": 0.1},
                "thought": "wait",
                "action_desc": "wait()",
            },
        )
    )
    manager.report_action_result = AsyncMock()
    manager.worker.model_id = "mock"
    session.manager_factory = MagicMock()
    session.manager_factory.get_manager.return_value = manager

    session.oracle_backend = MagicMock()
    session.oracle_backend.execute = AsyncMock(return_value=(True, None))

    await session.run_step(b"frame")

    controller.observe_page.assert_awaited_once_with(None)
    assert session.current_page_id == "stale_previous_page"


def test_hybrid_model_strategy_forces_uog_and_pse():
    from simulate.engine.simulator import SimulateSession

    session = SimulateSession(
        session_id="hybrid-routing",
        instruction="open settings",
        model_size="doubao-distilled-2b",
        enable_pse=False,
        enable_local_context=True,
        enable_uog_controller=False,
    )

    assert session.is_hybrid_model_strategy is True
    assert session.enable_uog_controller is True
    assert session.enable_pse is True
    assert session.enable_local_context is False


def test_quantized_hybrid_model_strategy_forces_uog_and_pse():
    from simulate.engine.simulator import SimulateSession

    session = SimulateSession(
        session_id="quantized-hybrid-routing",
        instruction="open settings",
        model_size="quantized-distilled-2b",
        enable_pse=False,
        enable_local_context=True,
        enable_uog_controller=False,
    )

    assert session.is_hybrid_model_strategy is True
    assert session.enable_uog_controller is True
    assert session.enable_pse is True
    assert session.enable_local_context is False
