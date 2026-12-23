"""UI-TARS Worker 单元测试

测试内容：
1. 动作解析器：验证各种 UI-TARS 输出格式能正确解析
2. Worker 构建消息：验证消息格式正确
3. 坐标转换：验证 0~1 → 0~1000 转换正确

注意：这些测试不依赖实际的 UI-TARS vLLM 服务，
可以通过 mock HTTP 响应来测试 Worker 的调用逻辑。

运行方式：
    cd cockpitagent/backend
    python -m pytest tests/test_uitars_worker.py -v
"""
import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.uitars_action_parser import (
    parse_uitars_action,
    _parse_box,
    _compute_direction,
    ParsedAction,
)
from agents.uitars_worker import UITARSWorker


# ===== 测试：动作解析器 =====

class TestActionParser:
    """测试 UI-TARS 动作解析"""

    def test_parse_click(self):
        """测试 click 动作解析"""
        response = """Thought: I need to click on the app list icon.
Action: click(start_box='(0.220,0.800)')"""

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["coordinate"] == [220, 800]
        assert result.thought == "I need to click on the app list icon."
        assert "click" in result.action_desc

    def test_parse_click_without_thought(self):
        """测试只有 Action 没有 Thought 的情况"""
        response = "Action: click(start_box='(0.500,0.500)')"

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["coordinate"] == [500, 500]

    def test_parse_long_press(self):
        """测试 long_press 映射为 click"""
        response = "Action: long_press(start_box='(0.300,0.400)')"

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["coordinate"] == [300, 400]

    def test_parse_type(self):
        """测试 type 动作解析"""
        response = "Action: type(content='hello world')"

        result = parse_uitars_action(response)

        assert result.action_type == "type"
        assert result.args["text"] == "hello world"

    def test_parse_scroll(self):
        """测试 scroll/swipe 动作解析"""
        response = "Action: scroll(start_box='(0.500,0.600)', end_box='(0.500,0.300)')"

        result = parse_uitars_action(response)

        assert result.action_type == "swipe"
        assert result.args["coordinate"] == [500, 600]
        assert result.args["direction"] == "up"  # 向上滑动

    def test_parse_scroll_right(self):
        """测试向右滑动"""
        response = "Action: scroll(start_box='(0.200,0.500)', end_box='(0.800,0.500)')"

        result = parse_uitars_action(response)

        assert result.action_type == "swipe"
        assert result.args["direction"] == "right"

    def test_parse_press_home(self):
        """测试 press_home 映射"""
        response = "Action: press_home()"

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["component"] == "主页按钮图标"

    def test_parse_press_back(self):
        """测试 press_back 映射"""
        response = "Action: press_back()"

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["component"] == "返回按钮"

    def test_parse_wait(self):
        """测试 wait 动作"""
        response = "Action: wait()"

        result = parse_uitars_action(response)

        assert result.action_type == "wait"
        assert result.args["time"] == 1.0

    def test_parse_finish_success(self):
        """测试 finish success → terminate"""
        response = """Thought: The task is complete.
Action: finish(status='success')"""

        result = parse_uitars_action(response)

        assert result.action_type == "terminate"
        assert result.args["status"] == "success"

    def test_parse_finished_success(self):
        """测试官方 finished() → terminate"""
        response = "Action: finished()"

        result = parse_uitars_action(response)

        assert result.action_type == "terminate"
        assert result.args["status"] == "success"
        assert result.action_desc == "finished()"

    def test_parse_finish_failure(self):
        """测试 finish failure → terminate"""
        response = "Action: finish(status='failure')"

        result = parse_uitars_action(response)

        assert result.action_type == "terminate"
        assert result.args["status"] == "failure"

    def test_parse_call_user(self):
        """测试官方 call_user() → terminate(need_user)"""
        response = "Action: call_user()"

        result = parse_uitars_action(response)

        assert result.action_type == "terminate"
        assert result.args["status"] == "need_user"

    def test_parse_left_double(self):
        """测试 left_double 映射为 click"""
        response = "Action: left_double(start_box='(0.300,0.400)')"

        result = parse_uitars_action(response)

        assert result.action_type == "click"
        assert result.args["coordinate"] == [300, 400]

    def test_parse_unknown_action(self):
        """测试未知动作返回 replan"""
        response = "Action: unknown_action(param='value')"

        result = parse_uitars_action(response)

        assert result.action_type == "replan"
        assert "unknown_action" in result.args.get("text", "")

    def test_parse_no_action(self):
        """测试没有 Action 行的情况"""
        response = "Just some random text without action"

        result = parse_uitars_action(response)

        assert result.action_type == "replan"

    def test_parse_raw_response_field(self):
        """测试 raw_response 字段被正确记录"""
        response = "Thought: OK\nAction: click(start_box='(0.5,0.5)')"

        result = parse_uitars_action(response, raw_response=response)

        assert result.raw_response == response


class TestCoordinateConversion:
    """测试坐标转换"""

    def test_parse_box_center(self):
        """测试中心点坐标"""
        assert _parse_box("(0.500,0.500)") == [500, 500]

    def test_parse_box_origin(self):
        """测试原点"""
        assert _parse_box("(0.000,0.000)") == [0, 0]

    def test_parse_box_max(self):
        """测试最大值"""
        assert _parse_box("(1.000,1.000)") == [1000, 1000]

    def test_parse_box_no_parens(self):
        """测试无括号格式"""
        assert _parse_box("0.250,0.750") == [250, 750]

    def test_parse_box_official_tokens(self):
        """测试官方 <|box_start|>/<|box_end|> token 被正确剥离"""
        assert _parse_box("<|box_start|>(0.220,0.800)<|box_end|>") == [220, 800]

    def test_parse_box_empty(self):
        """测试空字符串返回默认值"""
        assert _parse_box("") == [500, 500]

    def test_parse_box_invalid(self):
        """测试无效字符串返回默认值"""
        assert _parse_box("invalid") == [500, 500]

    def test_normalized_1000_is_not_rescaled_by_image_size(self):
        """蒸馏模型的 0~1000 坐标不能被误判为图片像素。"""
        assert _parse_box(
            "<|box_start|>(156,321)<|box_end|>",
            image_size=(1920, 1080),
            coordinate_space="normalized_1000",
        ) == [156, 321]

    def test_parse_action_with_normalized_1000_protocol(self):
        response = "Action: click(start_box='<|box_start|>(156,321)<|box_end|>')"
        result = parse_uitars_action(
            response,
            image_size=(1920, 1080),
            coordinate_space="normalized_1000",
        )
        assert result.args["coordinate"] == [156, 321]

    def test_compute_direction_up(self):
        """测试向上滑动"""
        assert _compute_direction([500, 600], [500, 300]) == "up"

    def test_compute_direction_down(self):
        """测试向下滑动"""
        assert _compute_direction([500, 300], [500, 600]) == "down"

    def test_compute_direction_left(self):
        """测试向左滑动"""
        assert _compute_direction([600, 500], [300, 500]) == "left"

    def test_compute_direction_right(self):
        """测试向右滑动"""
        assert _compute_direction([300, 500], [600, 500]) == "right"


class TestUITARSWorker:
    """测试 UI-TARS Worker（mock HTTP）"""

    @pytest.fixture
    def worker(self):
        return UITARSWorker(
            base_url="http://test:8002/v1",
            model_id="test-model",
            api_key="test-key",
            timeout=5.0,
        )

    @pytest.mark.asyncio
    async def test_build_messages_format(self, worker):
        """测试消息格式符合 OpenAI 兼容 API"""
        frame = b"fake_jpeg_data"
        history = [{"step": 1, "description": "click home", "success": True}]
        instruction = "点击应用列表"

        messages = worker._build_messages(
            frame=frame,
            history=history,
            instruction=instruction,
        )

        # 验证消息结构
        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"

        # 验证用户消息包含文本和图像
        content = messages[1]["content"]
        assert isinstance(content, list)
        assert len(content) == 2

        # 文本部分包含转换后的目标导向指令
        text_part = content[0]
        assert text_part["type"] == "text"
        assert "应用列表" in text_part["text"]
        assert "Step 1" in text_part["text"]

        # 图像部分是 base64
        image_part = content[1]
        assert image_part["type"] == "image_url"
        assert "data:image/jpeg;base64," in image_part["image_url"]["url"]

    @pytest.mark.asyncio
    async def test_build_messages_with_knowledge(self, worker):
        """测试知识上下文被正确包含"""
        frame = b"fake_jpeg_data"
        history = []
        instruction = "打开空调"
        knowledge = "空调图标位于 [800, 200]"

        messages = worker._build_messages(
            frame=frame,
            history=history,
            instruction=instruction,
            knowledge_context=knowledge,
        )

        content = messages[1]["content"]
        text = content[0]["text"]
        assert "知识上下文" in text
        assert "空调图标位于 [800, 200]" in text

    def test_distilled_c_uses_exact_action_only_prompt(self):
        worker = UITARSWorker(
            base_url="http://test:8765/v1",
            model_id="test-distilled-c",
            api_key="test-key",
            model_size="distilled-c",
        )
        messages = worker._build_messages(
            frame=b"fake_jpeg_data",
            history=[{"step": 1, "description": "old action", "success": True}],
            instruction="click map",
            context_text="context must be omitted",
            local_context="UOG must be omitted",
            knowledge_context="knowledge must be omitted",
        )

        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        assert messages[0]["content"][0]["type"] == "image_url"
        prompt = messages[0]["content"][1]["text"]
        assert prompt.endswith("## User Instruction\nclick map")
        assert "Output exactly one Action line." in prompt
        assert "old action" not in prompt
        assert "must be omitted" not in prompt
        assert worker.coordinate_space == "normalized_1000"

    def test_doubao_keeps_normalized_1000_integer_coordinate(self):
        worker = UITARSWorker(
            base_url="http://test/v1",
            model_id="doubao-test",
            api_key="test-key",
            model_size="doubao",
        )
        response = """Thought: 需要点击雨刮灵敏度2
Action: click(start_box='(362,748)')"""

        result = worker._parse_response(response, image_size=(1153, 656))

        assert worker.coordinate_space == "normalized_1000"
        assert result.args["coordinate"] == [362, 748]
        assert "0～1000" in worker.system_prompt
        assert "图片像素坐标" in worker.system_prompt

    def test_quantized_7b_keeps_existing_auto_coordinate_protocol(self):
        worker = UITARSWorker(
            base_url="http://test/v1",
            model_id="quantized-test",
            api_key="test-key",
            model_size="quantized",
        )

        assert worker.coordinate_space == "auto"

    def test_official_2b_is_not_marked_as_distilled(self):
        worker = UITARSWorker(
            base_url="http://test:8004/v1",
            model_id="UI-TARS-2B-SFT",
            api_key="test-key",
            model_size="2B",
        )

        assert worker.model_size == "2b"
        assert worker.use_distilled is False

    def test_legacy_distilled_switch_selects_finetuned_model(self):
        worker = UITARSWorker(
            base_url="http://test:8765/v1",
            model_id="test-distilled-c",
            api_key="test-key",
            model_size="7B",
            use_distilled=True,
        )

        assert worker.model_size == "distilled_c"
        assert worker.use_distilled is True

    @pytest.mark.asyncio
    async def test_build_messages_history_truncation(self, worker):
        """测试历史只保留最近 5 步"""
        frame = b"fake_jpeg_data"
        history = [
            {"step": i, "description": f"action {i}", "success": True}
            for i in range(1, 10)
        ]

        messages = worker._build_messages(
            frame=frame,
            history=history,
            instruction="test",
        )

        text = messages[1]["content"][0]["text"]
        assert "Step 5" in text
        assert "Step 9" in text
        assert "Step 1" not in text  # 太旧的历史被截断

    @pytest.mark.asyncio
    async def test_call_vllm_success(self, worker):
        """测试成功调用 vLLM"""
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(return_value={
            "choices": [{"message": {"content": "Thought: OK\nAction: click(start_box='(0.5,0.5)')"}}]
        })

        mock_session = MagicMock()
        mock_session.closed = False
        mock_session.post = MagicMock(return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        ))

        worker._session = mock_session

        messages = [{"role": "user", "content": "test"}]
        result = await worker._call_vllm(messages)

        assert "click" in result
        assert "Thought:" in result

    @pytest.mark.asyncio
    async def test_decide_next_action_end_to_end(self, worker):
        """测试端到端决策流程（mock HTTP）"""
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(return_value={
            "choices": [{"message": {"content": "Thought: Need to click app list\nAction: click(start_box='(0.220,0.800)')"}}]
        })

        mock_session = MagicMock()
        mock_session.closed = False
        mock_session.post = MagicMock(return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        ))

        worker._session = mock_session

        frame = b"fake_jpeg_data"
        history = []
        instruction = "点击应用列表"

        result = await worker.decide_next_action(
            frame=frame,
            history=history,
            instruction=instruction,
        )

        assert result.action_type == "click"
        assert result.args["coordinate"] == [220, 800]
        assert result.thought == "Need to click app list"

    @pytest.mark.asyncio
    async def test_call_vllm_error(self, worker):
        """测试 vLLM 返回错误"""
        mock_response = MagicMock()
        mock_response.status = 500
        mock_response.text = AsyncMock(return_value="Internal Server Error")

        mock_session = MagicMock()
        mock_session.closed = False
        mock_session.post = MagicMock(return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        ))

        worker._session = mock_session

        messages = [{"role": "user", "content": "test"}]

        with pytest.raises(RuntimeError, match="UI-TARS API error"):
            await worker._call_vllm(messages)

    @pytest.mark.asyncio
    async def test_api_timing_is_recorded_when_request_fails(self, worker):
        """远程请求失败时也要保留已经发生的往返耗时。"""
        worker._call_vllm = AsyncMock(side_effect=RuntimeError("server unavailable"))
        timing = {}

        with pytest.raises(RuntimeError, match="server unavailable"):
            await worker.decide_next_action(
                frame=b"fake_jpeg_data",
                history=[],
                instruction="点击地图",
                timing=timing,
            )

        assert "worker_build_messages_ms" in timing
        assert "worker_api_call_ms" in timing
        assert timing["worker_api_call_ms"] >= 0


class TestWorkerFactory:
    """测试 Worker 工厂"""

    def test_factory_singleton(self):
        """测试工厂单例"""
        from agents.uitars_worker import get_uitars_worker_factory

        f1 = get_uitars_worker_factory()
        f2 = get_uitars_worker_factory()

        assert f1 is f2

    def test_factory_isolation(self):
        """测试不同 session 获得不同 Worker"""
        from agents.uitars_worker import get_uitars_worker_factory

        factory = get_uitars_worker_factory()
        w1 = factory.get_worker("session_1")
        w2 = factory.get_worker("session_2")

        assert w1 is not w2

    def test_factory_reuse(self):
        """测试同一 session 复用 Worker"""
        from agents.uitars_worker import get_uitars_worker_factory

        factory = get_uitars_worker_factory()
        w1 = factory.get_worker("session_1")
        w2 = factory.get_worker("session_1")

        assert w1 is w2
