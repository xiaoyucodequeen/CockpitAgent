"""单步模拟计时器

为 SimulateSession 提供轻量级、层次化的步骤耗时采集。
结果以普通 dict 返回，供 UI/CLI 即时展示，也可写入日志 JSON。

全局聚合统计继续使用 backend/utils/timing_collector.py 的 @timed 装饰器。
"""
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from typing import Optional, Generator


@dataclass
class StepTiming:
    """单步模拟的计时数据结构"""

    # 总耗时
    total_step_ms: float = 0.0

    # 帧处理
    frame_roi_ms: float = 0.0          # ROI 裁剪/原图解码
    frame_resize_ms: float = 0.0       # Worker 输入缩放

    # 上下文
    context_load_ms: float = 0.0       # 加载 context.md
    pse_estimate_ms: float = 0.0       # CV PageStateEstimator
    navigator_plan_ms: float = 0.0     # 旧局部上下文模式路径查询
    uog_build_ms: float = 0.0          # 旧局部上下文构建
    uog_controller_ms: float = 0.0     # 完整UOG状态机（解析/验证/重规划）

    # Manager / Worker 链
    manager_predict_ms: float = 0.0    # AgentSManager.predict() 总时间
    worker_build_messages_ms: float = 0.0   # 构建 OpenAI 消息
    worker_api_call_ms: float = 0.0         # UI-TARS vLLM HTTP 调用（核心模型开销）
    worker_parse_response_ms: float = 0.0   # 解析响应

    # 安全与执行
    safety_gate_check_ms: float = 0.0  # SafetyGate.check()
    oracle_execute_ms: float = 0.0     # OracleBackend.execute()

    # 后续处理
    report_result_ms: float = 0.0      # manager.report_action_result()
    visualization_ms: float = 0.0      # ActionVisualizer.draw()
    output_save_ms: float = 0.0        # OutputSaver.save_step()

    # 元数据
    step_number: int = 0
    session_id: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """返回可 JSON 序列化的 dict"""
        return asdict(self)

    @property
    def model_overhead_ms(self) -> float:
        """模型总开销 = 消息构建 + API 调用 + 响应解析"""
        return (
            self.worker_build_messages_ms
            + self.worker_api_call_ms
            + self.worker_parse_response_ms
        )

    @property
    def system_overhead_ms(self) -> float:
        """非模型系统开销"""
        return (
            self.frame_roi_ms
            + self.frame_resize_ms
            + self.context_load_ms
            + self.pse_estimate_ms
            + self.navigator_plan_ms
            + self.uog_build_ms
            + self.uog_controller_ms
            + self.safety_gate_check_ms
            + self.oracle_execute_ms
            + self.report_result_ms
            + self.visualization_ms
            + self.output_save_ms
        )


class StepTimer:
    """单步计时器

    用法：
        timer = StepTimer(step_number=1, session_id="abc")
        with timer.measure("worker_api_call_ms"):
            response = await worker._call_vllm(messages)
        timing = timer.finish()
    """

    def __init__(self, step_number: int = 0, session_id: str = ""):
        self.timing = StepTiming(step_number=step_number, session_id=session_id)
        self._step_start: float = time.perf_counter()

    @contextmanager
    def measure(self, field_name: str) -> Generator[None, None, None]:
        """测量一个命名阶段的耗时

        Args:
            field_name: StepTiming 上的字段名
        """
        t0 = time.perf_counter()
        try:
            yield
        finally:
            duration = (time.perf_counter() - t0) * 1000
            if hasattr(self.timing, field_name):
                setattr(self.timing, field_name, round(duration, 2))

    def record(self, field_name: str, duration_ms: float) -> None:
        """直接记录一个已测得的耗时值"""
        if hasattr(self.timing, field_name):
            setattr(self.timing, field_name, round(duration_ms, 2))

    def finish(self) -> StepTiming:
        """结束本步计时，返回 StepTiming"""
        self.timing.total_step_ms = round(
            (time.perf_counter() - self._step_start) * 1000, 2
        )
        return self.timing
