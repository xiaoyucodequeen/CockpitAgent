"""UI-TARS prompt 格式消融实验的单元测试。"""
import sys
from pathlib import Path
from unittest.mock import patch

# 确保项目根目录在 sys.path，以便导入 backend.* 和 simulate.* 两个包
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

import cv2
import json
import numpy as np

from agents.uitars_worker import (
    UITARS_SYSTEM_PROMPT,
    UITARS_SYSTEM_PROMPT_2B,
    UITARS_SYSTEM_PROMPT_V2_BOX,
    UITARS_SYSTEM_PROMPT_V2_FULL,
    UITARSWorker,
    _MODEL_REGISTRY,
)
from scripts.benchmark_prompt_ablation import (
    DEFAULT_CLICK_SUCCESS_THRESHOLD,
    _bbox_center,
    _compute_distance,
    _normalize_coordinate,
    evaluate_step,
    run_benchmark,
    summarize_condition,
)
from simulate.engine.simulator import SimulatorEngine


class TestPromptConstants:
    """验证新增 prompt 常量的内容。"""

    def test_v2_box_has_box_tokens(self):
        assert "<|box_start|>" in UITARS_SYSTEM_PROMPT_V2_BOX
        assert "<|box_end|>" in UITARS_SYSTEM_PROMPT_V2_BOX

    def test_v2_box_keeps_agent_termination(self):
        assert "agent.done()" in UITARS_SYSTEM_PROMPT_V2_BOX
        assert "agent.fail()" in UITARS_SYSTEM_PROMPT_V2_BOX
        # Action 列表中不应包含 finished()/call_user()
        action_list_start = UITARS_SYSTEM_PROMPT_V2_BOX.find("- click(")
        core_rules_start = UITARS_SYSTEM_PROMPT_V2_BOX.find("## 核心规则")
        action_list = UITARS_SYSTEM_PROMPT_V2_BOX[action_list_start:core_rules_start]
        assert "finished()" not in action_list
        assert "call_user()" not in action_list

    def test_v2_full_has_official_format(self):
        assert "<|box_start|>" in UITARS_SYSTEM_PROMPT_V2_FULL
        assert "<|box_end|>" in UITARS_SYSTEM_PROMPT_V2_FULL
        assert "finished()" in UITARS_SYSTEM_PROMPT_V2_FULL
        assert "call_user()" in UITARS_SYSTEM_PROMPT_V2_FULL
        assert "long_press" in UITARS_SYSTEM_PROMPT_V2_FULL
        assert "type(content=" in UITARS_SYSTEM_PROMPT_V2_FULL

    def test_prompts_are_distinct_objects(self):
        assert UITARS_SYSTEM_PROMPT_V2_BOX is not UITARS_SYSTEM_PROMPT
        assert UITARS_SYSTEM_PROMPT_V2_FULL is not UITARS_SYSTEM_PROMPT


class TestModelRegistry:
    """验证 model registry 中新条目与现有条目行为。"""

    def test_quantized_box_uses_v2_box(self):
        cfg = _MODEL_REGISTRY["quantized_box"]
        assert cfg.system_prompt is UITARS_SYSTEM_PROMPT_V2_BOX
        assert cfg.locate_system_prompt is _MODEL_REGISTRY["2b"].locate_system_prompt
        assert cfg.use_official_prompt is True
        assert cfg.termination_action == "agent.done()"

    def test_quantized_official_uses_v2_full(self):
        cfg = _MODEL_REGISTRY["quantized_official"]
        assert cfg.system_prompt is UITARS_SYSTEM_PROMPT_V2_FULL
        assert cfg.use_official_prompt is True
        assert cfg.termination_action == "finished()"

    def test_quantized_entry_uses_minimal_variant(self):
        cfg = _MODEL_REGISTRY["quantized"]
        assert cfg.system_prompt is UITARS_SYSTEM_PROMPT
        assert cfg.use_official_prompt is False
        assert cfg.termination_action == "agent.done()"
        assert cfg.prompt_variant == "minimal"

    def test_quantized_minimal_alias_matches_quantized(self):
        cfg = _MODEL_REGISTRY["quantized_minimal"]
        assert cfg.prompt_variant == "minimal"
        assert cfg.system_prompt is UITARS_SYSTEM_PROMPT
        assert cfg.termination_action == "agent.done()"

    def test_2b_uses_finished_termination(self):
        cfg = _MODEL_REGISTRY["2b"]
        assert cfg.termination_action == "finished()"

    def test_distilled_c_has_training_protocol(self):
        cfg = _MODEL_REGISTRY["distilled_c"]
        assert cfg.prompt_variant == "distilled_click"
        assert cfg.coordinate_space == "normalized_1000"
        assert cfg.omit_system_prompt is True

    def test_doubao_has_explicit_normalized_1000_protocol(self):
        cfg = _MODEL_REGISTRY["doubao"]
        assert cfg.coordinate_space == "normalized_1000"
        assert "0～1000" in cfg.system_prompt
        assert "图片像素坐标" in cfg.system_prompt

    def test_quantized_7b_protocol_is_unchanged(self):
        assert _MODEL_REGISTRY["quantized"].coordinate_space == "auto"


class TestWorkerHyphenAlias:
    """验证 CLI 连字符 model_size 能被正确解析。"""

    def test_quantized_box_hyphen(self):
        worker = UITARSWorker(
            base_url="http://test:8006/v1",
            model_id="test-model",
            api_key="test-key",
            model_size="quantized-box",
        )
        assert worker.model_size == "quantized_box"
        assert worker.system_prompt is UITARS_SYSTEM_PROMPT_V2_BOX

    def test_quantized_official_hyphen(self):
        worker = UITARSWorker(
            base_url="http://test:8006/v1",
            model_id="test-model",
            api_key="test-key",
            model_size="quantized-official",
        )
        assert worker.model_size == "quantized_official"
        assert worker.system_prompt is UITARS_SYSTEM_PROMPT_V2_FULL
        assert worker.termination_action == "finished()"


class TestTerminationActionInMessages:
    """验证 user message 中的终止动作名随配置变化。"""

    @pytest.mark.asyncio
    async def test_build_messages_uses_agent_done_for_quantized(self):
        worker = UITARSWorker(
            base_url="http://test:8006/v1",
            model_id="test-model",
            api_key="test-key",
            model_size="quantized",
        )
        messages = worker._build_messages(
            frame=b"fake_jpeg_data",
            history=[],
            instruction="点击设置",
        )
        text = messages[1]["content"][0]["text"]
        assert "agent.done()" in text
        assert "finished()" not in text

    @pytest.mark.asyncio
    async def test_build_messages_minimal_embeds_context_directly(self):
        worker = UITARSWorker(
            base_url="http://test:8006/v1",
            model_id="test-model",
            api_key="test-key",
            model_size="quantized",
        )
        messages = worker._build_messages(
            frame=b"fake_jpeg_data",
            history=[],
            instruction="点击设置",
            local_context="【页面地图】\n当前页面：设置\n目标：设置图标在左上角",
        )
        text = messages[1]["content"][0]["text"]
        # 上下文应被直接嵌入，prompt 模板不再额外包裹 "【页面地图】"
        assert "当前页面：设置" in text
        assert "【当前任务】" in text
        assert "【再次提醒】" in text
        # 不应有模板自带的页面地图使用指南
        assert "如何使用页面地图" not in text

    @pytest.mark.asyncio
    async def test_build_messages_uses_finished_for_official(self):
        worker = UITARSWorker(
            base_url="http://test:8006/v1",
            model_id="test-model",
            api_key="test-key",
            model_size="quantized-official",
        )
        messages = worker._build_messages(
            frame=b"fake_jpeg_data",
            history=[],
            instruction="点击设置",
        )
        text = messages[1]["content"][0]["text"]
        assert "finished()" in text
        assert "agent.done()" not in text


class TestBenchmarkUtilities:
    """验证 benchmark 中的辅助函数。"""

    def test_bbox_center(self):
        assert _bbox_center([0, 0, 100, 100]) == (50.0, 50.0)
        assert _bbox_center([10, 20, 30, 60]) == (20.0, 40.0)

    def test_normalize_coordinate_1000_scale(self):
        assert _normalize_coordinate([500, 800]) == (0.5, 0.8)

    def test_normalize_coordinate_normalized(self):
        assert _normalize_coordinate([0.5, 0.8]) == (0.5, 0.8)

    def test_compute_distance(self):
        assert _compute_distance((0.5, 0.5), (0.5, 0.6)) == pytest.approx(0.1)
        assert _compute_distance((0.0, 0.0), (1.0, 1.0)) == pytest.approx(1.4142, rel=1e-3)


class TestBenchmarkMetrics:
    """验证单条结果评估逻辑。"""

    def test_evaluate_click_success(self):
        result = {
            "action": {"action_type": "click", "args": {"coordinate": [520, 530]}},
            "raw_response": "...",
            "timing": {"total_step_ms": 1200.0},
        }
        gt = {"action_type": "click", "coordinate": [0.5, 0.5]}
        m = evaluate_step(result, gt, threshold=DEFAULT_CLICK_SUCCESS_THRESHOLD)
        assert m["action_type_match"] is True
        assert m["click_success"] is True
        assert m["overall_success"] is True

    def test_evaluate_click_failure_by_distance(self):
        result = {
            "action": {"action_type": "click", "args": {"coordinate": [0, 0]}},
            "raw_response": "...",
            "timing": {"total_step_ms": 100.0},
        }
        gt = {"action_type": "click", "coordinate": [0.5, 0.5]}
        m = evaluate_step(result, gt, threshold=DEFAULT_CLICK_SUCCESS_THRESHOLD)
        assert m["click_distance"] > DEFAULT_CLICK_SUCCESS_THRESHOLD
        assert m["click_success"] is False
        assert m["overall_success"] is False

    def test_evaluate_wrong_action_type(self):
        result = {
            "action": {"action_type": "wait", "args": {}},
            "raw_response": "...",
            "timing": {"total_step_ms": 50.0},
        }
        gt = {"action_type": "click", "coordinate": [0.5, 0.5]}
        m = evaluate_step(result, gt)
        assert m["action_type_match"] is False
        assert m["overall_success"] is False


class TestBenchmarkSummarize:
    """验证条件级聚合指标。"""

    def test_summarize_click_condition(self):
        rows = [
            {
                "ground_truth_action_type": "click",
                "predicted_action_type": "click",
                "click_distance": 0.01,
                "click_success": True,
                "action_type_match": True,
                "overall_success": True,
                "latency_ms": 1000.0,
            },
            {
                "ground_truth_action_type": "click",
                "predicted_action_type": "click",
                "click_distance": 0.10,
                "click_success": False,
                "action_type_match": True,
                "overall_success": False,
                "latency_ms": 1100.0,
            },
        ]
        s = summarize_condition(rows)
        assert s["total"] == 2
        assert s["click_success_rate"] == 0.5
        assert s["mean_click_distance"] == pytest.approx(0.055, rel=1e-3)
        assert s["overall_success_rate"] == 0.5


class TestBenchmarkHarness:
    """验证批量 benchmark 骨架可端到端运行（mock 掉模型调用）。"""

    @pytest.mark.asyncio
    async def test_run_benchmark_two_synthetic_cases(self, tmp_path):
        dataset_dir = tmp_path / "dataset"
        dataset_dir.mkdir()

        # 创建占位图片
        img1 = dataset_dir / "img1.jpg"
        img2 = dataset_dir / "img2.jpg"
        for img in (img1, img2):
            arr = np.zeros((200, 300, 3), dtype=np.uint8)
            import cv2
            cv2.imwrite(str(img), arr)

        task_json = dataset_dir / "task.json"
        task_json.write_text(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": 1,
                            "prompt": "点击设置",
                            "image_url": "/any/path/img1.jpg",
                            "tabel_bbox": [100, 80, 140, 120],
                        },
                        {
                            "id": 2,
                            "prompt": "点击返回",
                            "image_url": "/any/path/img2.jpg",
                            "tabel_bbox": [20, 20, 60, 60],
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        async def fake_run_single_step(self, roi_bytes, instruction, **kwargs):
            # 图片是 300x200，GT 中心分别为 (120,100) 和 (40,40) 像素
            # 对应 0-1000 项目坐标约为 (400,500) 和 (133,200)
            if "设置" in instruction:
                return {
                    "action": {"action_type": "click", "args": {"coordinate": [400, 500]}},
                    "raw_response": "Action: click(start_box='<|box_start|>(0.400,0.500)<|box_end|>')",
                    "timing": {"total_step_ms": 1200.0},
                }
            return {
                "action": {"action_type": "click", "args": {"coordinate": [133, 200]}},
                "raw_response": "Action: click(start_box='<|box_start|>(0.133,0.200)<|box_end|>')",
                "timing": {"total_step_ms": 800.0},
            }

        with patch.object(SimulatorEngine, "run_single_step", fake_run_single_step):
            overall = await run_benchmark(
                dataset_path=str(task_json),
                output_dir=str(tmp_path / "out"),
                conditions=["quantized"],
                resize_ratio=1.0,
            )

        assert overall["total_cases"] == 2
        summary = overall["conditions"]["quantized"]
        assert summary["action_type_accuracy"] == 1.0
        assert summary["click_success_rate"] == 1.0
        assert summary["overall_success_rate"] == 1.0

        # 输出文件应存在
        assert Path(overall["output_dir"]).exists()
        assert (Path(overall["output_dir"]) / "overall_summary.json").exists()
        assert (Path(overall["output_dir"]) / "results.jsonl").exists()
