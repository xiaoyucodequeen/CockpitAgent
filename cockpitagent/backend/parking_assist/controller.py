from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any, Awaitable, Callable, Optional

from .models import ParkingIntent, ParkingOperation, ParkingResult
from .vision import ParkingVision


FrameProvider = Callable[[], Awaitable[tuple[int, bytes]]]
ClickExecutor = Callable[[tuple[int, int], str], Awaitable[tuple[bool, Optional[str]]]]
TimingRecorder = Callable[[str, float, bool, dict[str, Any]], None]


class ParkingAssistController:
    """One start command followed by observation-only completion monitoring."""

    def __init__(
        self,
        *,
        vision: ParkingVision,
        frame_provider: FrameProvider,
        click_executor: ClickExecutor,
        space_selector=None,
        settle_seconds: float = 0.8,
        timing_recorder: Optional[TimingRecorder] = None,
    ):
        self.vision = vision
        self.frame_provider = frame_provider
        self.click_executor = click_executor
        self.space_selector = space_selector
        self.settle_seconds = settle_seconds
        self.timing_recorder = timing_recorder

    async def run(
        self,
        intent: ParkingIntent,
        *,
        completion_timeout_seconds: float = 120.0,
        dry_run: bool = False,
        cancelled: Optional[Callable[[], Awaitable[bool]]] = None,
    ) -> ParkingResult:
        actions: list[dict] = []
        frame_seq, frame = await self._get_frame("initial")
        observation = self._analyze(frame, "initial_mode")
        current_operation = self.vision.current_operation(observation)
        if current_operation is None:
            return ParkingResult(
                False,
                "固定区域未能识别当前是泊入还是泊出模式",
                intent.operation,
                evidence={
                    "parking_page_score": observation.parking_page_score,
                    "operation_label_scores": observation.operation_label_scores,
                },
            )

        if current_operation != intent.operation.value:
            target_name = "泊入" if intent.operation == ParkingOperation.PARK_IN else "泊出"
            result = await self._click(
                self.vision.region_center(
                    "park_in_tab"
                    if intent.operation == ParkingOperation.PARK_IN
                    else "park_out_tab"
                ),
                f"切换到{target_name}页签",
                actions,
                dry_run,
            )
            if result is not None:
                return ParkingResult(False, result, intent.operation, actions=actions)
            if dry_run:
                await self._sleep(self.settle_seconds, "parking_settle_wait")
                _, frame = await self._get_frame("tab_switch_dry_run")
            else:
                try:
                    frame_seq, frame = await self._wait_for_new_frame(frame_seq)
                except TimeoutError as exc:
                    return ParkingResult(False, str(exc), intent.operation, actions=actions)
            observation = self._analyze(frame, "tab_switch_verification")
            if (
                not dry_run
                and self.vision.current_operation(observation)
                != intent.operation.value
            ):
                return ParkingResult(
                    False,
                    f"点击{target_name}页签后未确认切换成功",
                    intent.operation,
                    actions=actions,
                    evidence={
                        "parking_page_score": observation.parking_page_score,
                        "operation_label_scores": observation.operation_label_scores,
                    },
                )

        selected_space = None
        if intent.operation == ParkingOperation.PARK_OUT:
            target_direction = intent.direction or observation.selected_direction
            if target_direction is None:
                return ParkingResult(
                    False,
                    "任务未指定泊出方向，且当前画面没有检测到已选方向",
                    intent.operation,
                    evidence={"direction_blue_ratios": observation.direction_blue_ratios},
                )
            region_name = {
                "left": "park_out_left",
                "forward": "park_out_straight",
                "right": "park_out_right",
            }[target_direction.value]
            direction_coordinate = self.vision.region_center(region_name)
            if observation.selected_direction != target_direction:
                result = await self._click(
                    direction_coordinate,
                    f"选择{target_direction.value}泊出方向",
                    actions,
                    dry_run,
                )
                if result is not None:
                    return ParkingResult(False, result, intent.operation, actions=actions)
                if dry_run:
                    await self._sleep(self.settle_seconds, "parking_settle_wait")
                    _, frame = await self._get_frame("direction_select_dry_run")
                else:
                    try:
                        frame_seq, frame = await self._wait_for_new_frame(frame_seq)
                    except TimeoutError as exc:
                        return ParkingResult(
                            False, str(exc), intent.operation, actions=actions
                        )
                observation = self._analyze(frame, "direction_verification")
                if not dry_run and observation.selected_direction != target_direction:
                    return ParkingResult(
                        False,
                        f"点击后未检测到{target_direction.value}方向被选中",
                        intent.operation,
                        actions=actions,
                        evidence={"direction_blue_ratios": observation.direction_blue_ratios},
                    )
        else:
            if self.space_selector is None:
                return ParkingResult(False, "泊入任务未配置动态车位识别器", intent.operation)
            panel_crop_started = time.perf_counter()
            try:
                panel = self.vision.parking_space_panel(frame)
            except Exception as exc:
                self._record_timing(
                    "parking_panel_crop",
                    panel_crop_started,
                    success=False,
                    error_type=type(exc).__name__,
                )
                return ParkingResult(
                    False, f"泊入车位面板裁剪失败: {exc}", intent.operation
                )
            self._record_timing("parking_panel_crop", panel_crop_started)
            selection_started = time.perf_counter()
            try:
                space, coordinate = await self.space_selector.select_smallest(
                    panel, self.vision.regions["parking_space_panel"]
                )
            except Exception as exc:
                self._record_timing(
                    "parking_space_model",
                    selection_started,
                    success=False,
                    purpose="space_selection",
                    error_type=type(exc).__name__,
                )
                return ParkingResult(False, f"动态车位识别失败: {exc}", intent.operation)
            self._record_timing(
                "parking_space_model",
                selection_started,
                purpose="space_selection",
            )
            selected_space = space.number
            if coordinate is not None:
                result = await self._click(
                    coordinate, f"选择{space.number}号车位", actions, dry_run
                )
                if result is not None:
                    return ParkingResult(
                        False, result, intent.operation, selected_space=selected_space, actions=actions
                    )
                if dry_run:
                    await self._sleep(self.settle_seconds, "parking_settle_wait")
                    _, frame = await self._get_frame("space_select_dry_run")
                else:
                    try:
                        frame_seq, frame = await self._wait_for_new_frame(frame_seq)
                    except TimeoutError as exc:
                        return ParkingResult(
                            False,
                            str(exc),
                            intent.operation,
                            selected_space=selected_space,
                            actions=actions,
                        )
                observation = self._analyze(frame, "space_selection_result")

        if not dry_run and not observation.start_enabled:
            return ParkingResult(
                False,
                "开始泊车按钮未启用，停止且不自动重试",
                intent.operation,
                selected_space=selected_space,
                actions=actions,
                evidence={"start_score": observation.start_score},
            )

        start_region = (
            "park_in_start"
            if intent.operation == ParkingOperation.PARK_IN
            else "park_out_start"
        )
        result = await self._click(
            self.vision.region_center(start_region),
            "开始泊入" if intent.operation == ParkingOperation.PARK_IN else "开始泊出",
            actions,
            dry_run,
        )
        if result is not None:
            return ParkingResult(
                False, result, intent.operation, selected_space=selected_space, actions=actions
            )
        if dry_run:
            return ParkingResult(
                True,
                "dry-run已生成点击计划，未控制机械臂",
                intent.operation,
                selected_space=selected_space,
                actions=actions,
            )

        return await self._monitor_completion(
            intent,
            selected_space=selected_space,
            actions=actions,
            timeout_seconds=completion_timeout_seconds,
            cancelled=cancelled,
        )

    async def _wait_for_new_frame(
        self, previous_seq: int, timeout_seconds: float = 3.0
    ) -> tuple[int, bytes]:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            seq, frame = await self._get_frame("transition_poll")
            if seq != previous_seq:
                if self.settle_seconds > 0:
                    await self._sleep(
                        self.settle_seconds, "parking_transition_settle_wait"
                    )
                    seq, frame = await self._get_frame("transition_settled")
                return seq, frame
            await self._sleep(0.05, "parking_transition_poll_wait")
        raise TimeoutError("点击后3秒内未收到新的摄像头画面")

    async def _get_frame(self, purpose: str) -> tuple[int, bytes]:
        started = time.perf_counter()
        try:
            result = await self.frame_provider()
        except Exception as exc:
            self._record_timing(
                "parking_frame_get",
                started,
                success=False,
                purpose=purpose,
                error_type=type(exc).__name__,
            )
            raise
        self._record_timing(
            "parking_frame_get", started, purpose=purpose
        )
        return result

    def _analyze(self, frame: bytes, purpose: str):
        started = time.perf_counter()
        try:
            observation = self.vision.analyze(frame)
        except Exception as exc:
            self._record_timing(
                "parking_cv_analyze",
                started,
                success=False,
                purpose=purpose,
                error_type=type(exc).__name__,
            )
            raise
        self._record_timing(
            "parking_cv_analyze", started, purpose=purpose
        )
        return observation

    def _completion_matches(self, frame: bytes, expected: str) -> bool:
        started = time.perf_counter()
        try:
            matched = self.vision.completion_matches(frame, expected)
        except Exception as exc:
            self._record_timing(
                "parking_completion_cv",
                started,
                success=False,
                expected=expected,
                error_type=type(exc).__name__,
            )
            raise
        self._record_timing(
            "parking_completion_cv", started, expected=expected, matched=matched
        )
        return matched

    async def _sleep(self, seconds: float, module_name: str) -> None:
        if seconds <= 0:
            return
        started = time.perf_counter()
        await asyncio.sleep(seconds)
        self._record_timing(module_name, started)

    def _record_timing(
        self,
        module_name: str,
        started: float,
        *,
        success: bool = True,
        **metadata: Any,
    ) -> None:
        if self.timing_recorder is None:
            return
        duration_ms = (time.perf_counter() - started) * 1000
        self.timing_recorder(module_name, duration_ms, success, metadata)

    async def _click(self, coordinate, component, actions, dry_run):
        actions.append({"action_type": "click", "coordinate": list(coordinate), "component": component})
        if dry_run:
            return None
        success, error = await self.click_executor(coordinate, component)
        if success:
            return None
        return error or f"点击{component}失败"

    async def _monitor_completion(
        self,
        intent,
        *,
        selected_space,
        actions,
        timeout_seconds,
        cancelled,
    ):
        config = self.vision.manifest["monitoring"]
        sample_interval = 1.0 / float(config["sample_hz"])
        positives: deque[bool] = deque(maxlen=int(config["window_size"]))
        minimum_positive = int(config["minimum_positive_frames"])
        expected = intent.operation.value
        last_seq = -1
        deadline = time.monotonic() + timeout_seconds
        samples = 0

        while time.monotonic() < deadline:
            if cancelled is not None:
                cancel_started = time.perf_counter()
                is_cancelled = await cancelled()
                self._record_timing(
                    "parking_cancel_check", cancel_started
                )
                if is_cancelled:
                    return ParkingResult(
                        False, "泊车监测被取消", intent.operation,
                        selected_space=selected_space, actions=actions
                    )
            seq, frame = await self._get_frame("completion_monitor")
            if seq != last_seq:
                last_seq = seq
                samples += 1
                positives.append(self._completion_matches(frame, expected))
                if sum(positives) >= minimum_positive:
                    return ParkingResult(
                        True,
                        "检测到泊车完成提示",
                        intent.operation,
                        selected_space=selected_space,
                        actions=actions,
                        evidence={"samples": samples, "positive_window": list(positives)},
                    )
            await self._sleep(sample_interval, "parking_completion_poll_wait")

        return ParkingResult(
            False,
            f"{timeout_seconds:.0f}秒内未检测到完成提示",
            intent.operation,
            selected_space=selected_space,
            actions=actions,
            evidence={"samples": samples, "positive_window": list(positives)},
        )
