import asyncio
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parking_assist.controller import ParkingAssistController
from parking_assist.intent import infer_direct_parking_intent
from parking_assist.models import (
    ParkingIntent,
    ParkingOperation,
    ParkingSpace,
    ParkOutDirection,
)
from parking_assist.selector import DoubaoParkingSpaceSelector, parse_parking_spaces
from parking_assist.vision import ParkingVision


IMAGE_DIR = (
    Path(__file__).resolve().parent.parent
    / "scripts"
    / "UOG_manual"
    / "images_20260703"
)


def test_fixed_bbox_vision_classifies_all_reference_images():
    vision = ParkingVision()
    expected = {
        "Park-out-left.jpg": (ParkOutDirection.LEFT, None, True),
        "Park-out-forward.jpg": (ParkOutDirection.FORWARD, None, True),
        "Park-out-right.jpg": (ParkOutDirection.RIGHT, None, True),
        "Park-in.jpg": (None, None, True),
        "Park-in-success.jpg": (None, "park_in", False),
        "Park-out-success.jpg": (None, "park_out", False),
    }
    for filename, result in expected.items():
        observation = vision.analyze(IMAGE_DIR / filename)
        assert (
            observation.selected_direction,
            observation.completion,
            observation.start_enabled,
        ) == result

    park_in = vision.analyze(IMAGE_DIR / "Park-in.jpg")
    park_out = vision.analyze(IMAGE_DIR / "Park-out-forward.jpg")
    assert park_in.operation_label_scores["park_in"] > park_in.operation_label_scores["park_out"]
    assert park_out.operation_label_scores["park_out"] > park_out.operation_label_scores["park_in"]
    assert vision.observation_matches_operation(park_in, "park_in")
    assert not vision.observation_matches_operation(park_out, "park_in")
    assert vision.observation_matches_operation(park_out, "park_out")
    assert vision.current_operation(park_in) == "park_in"
    for filename in ("Park-out-left.jpg", "Park-out-forward.jpg", "Park-out-right.jpg"):
        assert vision.current_operation(vision.analyze(IMAGE_DIR / filename)) == "park_out"


def test_fixed_bbox_vision_classifies_new_reference_images_with_template_bank():
    vision = ParkingVision()
    expected_operations = {
        "ROI_20260910_170837.jpg": "park_out",
        "ROI_20260910_170851.jpg": "park_out",
        "ROI_20260910_170858.jpg": "park_out",
        "ROI_20260910_171010.jpg": "park_in",
    }
    for filename, operation in expected_operations.items():
        observation = vision.analyze(IMAGE_DIR / filename)
        assert vision.current_operation(observation) == operation

    assert vision.analyze(IMAGE_DIR / "ROI_20260910_170955.jpg").completion == "park_out"
    assert vision.analyze(IMAGE_DIR / "ROI_20260910_171106.jpg").completion == "park_in"


def test_operation_detection_does_not_depend_on_mode_tabs_score():
    vision = ParkingVision()
    observation = vision.analyze(IMAGE_DIR / "Park-in.jpg")

    # The operation is determined by the final 入/出 glyph in the start button.
    # Changes in the separate mode-tabs region must not reject that result.
    low_tabs_score = replace(observation, parking_page_score=0.0)
    assert vision.current_operation(low_tabs_score) == "park_in"


def test_only_unambiguous_directional_text_activates_full_park_out():
    expected = {
        "向左泊出": ParkOutDirection.LEFT,
        "向左自动泊出": ParkOutDirection.LEFT,
        "向前泊出。": ParkOutDirection.FORWARD,
        "向前自动泊出。": ParkOutDirection.FORWARD,
        "向 右 泊 出": ParkOutDirection.RIGHT,
        "向 右 自 动 泊 出": ParkOutDirection.RIGHT,
    }
    for text, direction in expected.items():
        intent = infer_direct_parking_intent(text)
        assert intent is not None
        assert intent.operation == ParkingOperation.PARK_OUT
        assert intent.direction == direction

    assert infer_direct_parking_intent("点击泊出") is None
    assert infer_direct_parking_intent("打开泊车页面") is None
    assert infer_direct_parking_intent("如何向左泊出") is None


def test_direct_park_in_text_activates_full_park_in_but_click_does_not():
    for text in ("泊入", "自动泊入", "自 动 泊 入。"):
        intent = infer_direct_parking_intent(text)
        assert intent is not None
        assert intent.operation == ParkingOperation.PARK_IN
        assert intent.direction is None

    assert infer_direct_parking_intent("点击泊入") is None
    assert infer_direct_parking_intent("打开泊入页面") is None


def test_parking_space_parser_ignores_p_and_selects_smallest_number():
    spaces = parse_parking_spaces(
        '{"spaces":['
        '{"number":"P","bbox":[10,10,20,20]},'
        '{"number":7,"bbox":[500,100,700,300],"confidence":"high"},'
        '{"number":2,"bbox":[100,400,300,600],"confidence":"high"}'
        "]}"
    )
    assert [space.number for space in spaces] == [2, 7]
    assert spaces[0].center == (200, 500)


def test_parking_selector_awaits_sdk_method_that_looks_synchronous():
    class WrappedAsyncCompletions:
        # Deliberately declared as a regular method, matching the OpenAI SDK's
        # decorated method that caused iscoroutinefunction() to return False.
        def create(self, **kwargs):
            async def complete():
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=(
                        '{"spaces":[{"number":2,"bbox":[100,200,300,400],'
                        '"confidence":"high"}]}'
                    )))]
                )

            return complete()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=WrappedAsyncCompletions())
    )
    selector = DoubaoParkingSpaceSelector(client=client, model_id="fake-model")
    panel = cv2.imread(str(IMAGE_DIR / "Park-in.jpg"))
    spaces = asyncio.run(selector.detect(panel))
    assert [space.number for space in spaces] == [2]


def test_parking_selector_infers_selected_p_as_missing_smallest_number():
    class WrappedAsyncCompletions:
        def create(self, **kwargs):
            async def complete():
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=(
                        '{"spaces":['
                        '{"number":2,"bbox":[100,200,300,400]},'
                        '{"number":3,"bbox":[400,200,600,400]}],'
                        '"selected":{"label":"P","bbox":[100,500,300,700]}}'
                    ))) ]
                )

            return complete()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=WrappedAsyncCompletions())
    )
    selector = DoubaoParkingSpaceSelector(client=client, model_id="fake-model")
    panel = cv2.imread(str(IMAGE_DIR / "Park-in.jpg"))
    selected, coordinate = asyncio.run(
        selector.select_smallest(panel, (0, 0, 500, 1000))
    )
    assert selected.number == 1
    assert coordinate is None


def test_parking_selector_clicks_visible_one_when_p_replaces_three():
    class WrappedAsyncCompletions:
        def create(self, **kwargs):
            async def complete():
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=(
                        '{"spaces":['
                        '{"number":1,"bbox":[100,100,300,300]},'
                        '{"number":2,"bbox":[400,100,600,300]},'
                        '{"number":4,"bbox":[100,400,300,600]}],'
                        '"selected":{"label":"P","bbox":[400,400,600,600]}}'
                    ))) ]
                )

            return complete()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=WrappedAsyncCompletions())
    )
    selector = DoubaoParkingSpaceSelector(client=client, model_id="fake-model")
    panel = cv2.imread(str(IMAGE_DIR / "Park-in.jpg"))
    selected, coordinate = asyncio.run(
        selector.select_smallest(panel, (0, 0, 500, 1000))
    )
    assert selected.number == 1
    assert coordinate == (100, 200)


def test_parking_selector_uses_missing_smallest_even_when_numbers_are_sparse():
    class WrappedAsyncCompletions:
        def create(self, **kwargs):
            async def complete():
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=(
                        '{"spaces":['
                        '{"number":2,"bbox":[100,100,300,300]},'
                        '{"number":5,"bbox":[400,100,600,300]}],'
                        '"selected":{"label":"P","bbox":[100,400,300,600]}}'
                    ))) ]
                )

            return complete()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=WrappedAsyncCompletions())
    )
    selector = DoubaoParkingSpaceSelector(client=client, model_id="fake-model")
    panel = cv2.imread(str(IMAGE_DIR / "Park-in.jpg"))
    selected, coordinate = asyncio.run(
        selector.select_smallest(panel, (0, 0, 500, 1000))
    )
    assert selected.number == 1
    assert coordinate is None


def test_controller_park_out_dry_run_uses_fixed_centers():
    vision = ParkingVision()
    image = (IMAGE_DIR / "Park-out-left.jpg").read_bytes()

    async def frame_provider():
        return 1, image

    async def click_executor(coordinate, component):
        raise AssertionError("dry-run不应执行点击")

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.FORWARD),
            dry_run=True,
        )
    )
    assert result.success
    assert [action["component"] for action in result.actions] == [
        "选择forward泊出方向",
        "开始泊出",
    ]
    assert result.actions[0]["coordinate"] == list(
        vision.region_center("park_out_straight")
    )


def test_controller_park_out_without_direction_keeps_current_selection():
    vision = ParkingVision()
    image = (IMAGE_DIR / "Park-out-forward.jpg").read_bytes()

    async def frame_provider():
        return 1, image

    async def click_executor(coordinate, component):
        raise AssertionError("dry-run不应执行点击")

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(ParkingIntent(ParkingOperation.PARK_OUT), dry_run=True)
    )
    assert result.success
    assert [action["component"] for action in result.actions] == ["开始泊出"]


def test_controller_switches_from_default_park_in_tab_before_park_out():
    vision = ParkingVision()
    image = (IMAGE_DIR / "Park-in.jpg").read_bytes()

    async def frame_provider():
        return 1, image

    async def click_executor(coordinate, component):
        raise AssertionError("dry-run不应执行点击")

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.LEFT),
            dry_run=True,
        )
    )
    assert result.success
    assert [action["component"] for action in result.actions] == [
        "切换到泊出页签",
        "选择left泊出方向",
        "开始泊出",
    ]
    assert result.actions[0]["coordinate"] == list(
        vision.region_center("park_out_tab")
    )


def test_controller_stops_when_tab_switch_cannot_be_verified():
    vision = ParkingVision()
    image = (IMAGE_DIR / "Park-in.jpg").read_bytes()
    sequence = iter((1, 2))
    current_seq = [2]

    async def frame_provider():
        try:
            current_seq[0] = next(sequence)
        except StopIteration:
            pass
        return current_seq[0], image

    clicks = []

    async def click_executor(coordinate, component):
        clicks.append((coordinate, component))
        return True, None

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.LEFT)
        )
    )
    assert not result.success
    assert result.reason == "点击泊出页签后未确认切换成功"
    assert [component for _, component in clicks] == ["切换到泊出页签"]


def test_controller_switches_tabs_then_completes_park_out():
    vision = ParkingVision()
    park_in = (IMAGE_DIR / "Park-in.jpg").read_bytes()
    park_out = (IMAGE_DIR / "Park-out-left.jpg").read_bytes()
    completed = (IMAGE_DIR / "Park-out-success.jpg").read_bytes()
    frames = iter(((1, park_in), (2, park_out), (3, completed), (4, completed)))
    current = [4, completed]

    async def frame_provider():
        try:
            current[:] = next(frames)
        except StopIteration:
            pass
        return current[0], current[1]

    clicks = []

    async def click_executor(coordinate, component):
        clicks.append((coordinate, component))
        return True, None

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.LEFT),
            completion_timeout_seconds=2,
        )
    )
    assert result.success
    assert [component for _, component in clicks] == [
        "切换到泊出页签",
        "开始泊出",
    ]


def test_controller_park_in_maps_panel_coordinate_and_uses_smallest():
    vision = ParkingVision()
    image = (IMAGE_DIR / "Park-in.jpg").read_bytes()

    class Selector:
        async def select_smallest(self, panel, panel_bbox):
            return (
                ParkingSpace(2, (100, 400, 300, 600), (200, 500), "high"),
                (63, 550),
            )

    async def frame_provider():
        return 1, image

    async def click_executor(coordinate, component):
        raise AssertionError("dry-run不应执行点击")

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        space_selector=Selector(),
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(ParkingIntent(ParkingOperation.PARK_IN), dry_run=True)
    )
    assert result.success
    assert result.selected_space == 2
    assert result.actions[0]["coordinate"] == [63, 550]
    assert result.actions[1]["component"] == "开始泊入"


def test_completion_monitor_requires_two_distinct_positive_frames():
    vision = ParkingVision()
    ready = (IMAGE_DIR / "Park-out-left.jpg").read_bytes()
    completed = (IMAGE_DIR / "Park-out-success.jpg").read_bytes()
    frames = iter([(1, ready), (2, completed), (3, completed)])
    current = [1, ready]

    async def frame_provider():
        try:
            current[:] = next(frames)
        except StopIteration:
            pass
        return current[0], current[1]

    clicks = []

    async def click_executor(coordinate, component):
        clicks.append((coordinate, component))
        return True, None

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.LEFT),
            completion_timeout_seconds=2,
        )
    )
    assert result.success
    assert result.evidence["samples"] == 2
    assert len(clicks) == 1


def test_controller_reports_internal_parking_timing_events():
    vision = ParkingVision()
    ready = (IMAGE_DIR / "Park-out-left.jpg").read_bytes()
    completed = (IMAGE_DIR / "Park-out-success.jpg").read_bytes()
    frames = iter([(1, ready), (2, completed), (3, completed)])
    current = [1, ready]

    async def frame_provider():
        try:
            current[:] = next(frames)
        except StopIteration:
            pass
        return current[0], current[1]

    async def click_executor(coordinate, component):
        return True, None

    timing_events = []

    def timing_recorder(module_name, duration_ms, success, metadata):
        timing_events.append((module_name, duration_ms, success, metadata))

    controller = ParkingAssistController(
        vision=vision,
        frame_provider=frame_provider,
        click_executor=click_executor,
        settle_seconds=0,
        timing_recorder=timing_recorder,
    )
    result = asyncio.run(
        controller.run(
            ParkingIntent(ParkingOperation.PARK_OUT, ParkOutDirection.LEFT),
            completion_timeout_seconds=2,
        )
    )

    assert result.success
    module_names = [event[0] for event in timing_events]
    assert "parking_frame_get" in module_names
    assert "parking_cv_analyze" in module_names
    assert "parking_completion_cv" in module_names
    assert "parking_completion_poll_wait" in module_names
    assert all(event[1] >= 0 for event in timing_events)
