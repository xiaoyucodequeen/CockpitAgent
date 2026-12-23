"""StepTimer 单元测试"""
import time

import pytest

from simulate.engine.step_timer import StepTimer, StepTiming


class TestStepTimer:
    """步骤计时器测试"""

    def test_basic_timing(self):
        """测试基本计时功能"""
        timer = StepTimer(step_number=1, session_id="test")
        with timer.measure("worker_api_call_ms"):
            time.sleep(0.01)
        timing = timer.finish()

        assert timing.step_number == 1
        assert timing.session_id == "test"
        assert timing.total_step_ms >= 10
        assert timing.worker_api_call_ms >= 10

    def test_multiple_phases(self):
        """测试多个阶段计时"""
        timer = StepTimer(step_number=2, session_id="test2")
        with timer.measure("context_load_ms"):
            time.sleep(0.005)
        with timer.measure("frame_resize_ms"):
            time.sleep(0.005)
        timing = timer.finish()

        assert timing.context_load_ms >= 5
        assert timing.frame_resize_ms >= 5
        assert timing.total_step_ms >= 10

    def test_record_direct_value(self):
        """测试直接记录耗时值"""
        timer = StepTimer(step_number=3, session_id="test3")
        timer.record("worker_api_call_ms", 123.456)
        timing = timer.finish()

        assert timing.worker_api_call_ms == 123.46

    def test_timing_dict_serialization(self):
        """测试 timing dict 可 JSON 序列化"""
        timer = StepTimer(step_number=1, session_id="test")
        timing = timer.finish()
        d = timing.to_dict()

        assert "total_step_ms" in d
        assert "worker_api_call_ms" in d
        assert isinstance(d["total_step_ms"], float)
        assert d["step_number"] == 1

    def test_model_overhead_computed(self):
        """测试 model_overhead_ms 计算"""
        t = StepTiming(
            worker_build_messages_ms=10.0,
            worker_api_call_ms=100.0,
            worker_parse_response_ms=5.0,
        )
        assert t.model_overhead_ms == 115.0

    def test_system_overhead_computed(self):
        """测试 system_overhead_ms 计算"""
        t = StepTiming(
            frame_roi_ms=10.0,
            frame_resize_ms=5.0,
            context_load_ms=2.0,
            safety_gate_check_ms=1.0,
            oracle_execute_ms=3.0,
            report_result_ms=1.0,
            visualization_ms=8.0,
            output_save_ms=4.0,
        )
        assert t.system_overhead_ms == 34.0

    def test_invalid_field_ignored(self):
        """测试无效字段不抛异常"""
        timer = StepTimer()
        with timer.measure("nonexistent_field"):
            time.sleep(0.001)
        timing = timer.finish()
        assert timing.total_step_ms > 0
