"""Unit tests for RoboTestPoPPlanner (PoP-Center exploration strategy)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[1] / "agents"


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, AGENTS_DIR / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_detector = _load("robotest_widget_detector", "robotest_widget_detector.py")
_planner_mod = _load("robotest_pop_planner", "robotest_pop_planner.py")

Widget = _detector.Widget
PoPPlannerConfig = _planner_mod.PoPPlannerConfig
RoboTestPoPPlanner = _planner_mod.RoboTestPoPPlanner


SCREEN = (960, 720)


def _w(bbox, text=None, kind="non_text") -> Widget:
    return Widget(type=kind, bbox=list(bbox), text=text, conf=0.9 if text else None)


def test_first_step_uses_screen_center_as_reference():
    planner = RoboTestPoPPlanner(PoPPlannerConfig(edge_margin_ratio=0.05, random_seed=0))
    widgets = [
        _w([460, 340, 500, 380]),   # near screen center (480,360)
        _w([60, 60, 100, 100]),     # corner
        _w([800, 600, 860, 660]),   # other corner
    ]
    action = planner.plan(widgets, SCREEN)
    assert action["action_type"] == "click", action
    info = action["_robotest"]
    assert info["reference_point"] == [SCREEN[0] / 2.0, SCREEN[1] / 2.0]
    # nearest widget center is (480,360)
    assert info["pixel_center"] == [480.0, 360.0]


def test_pop_center_picks_widget_nearest_to_history_midpoint():
    planner = RoboTestPoPPlanner(PoPPlannerConfig(edge_margin_ratio=0.05, random_seed=0))
    far_left = _w([60, 340, 100, 380])      # center (80,360)
    far_right = _w([820, 340, 860, 380])    # center (840,360)
    middle = _w([460, 340, 500, 380])       # center (480,360)
    # Step 1: first click goes to nearest-to-screen-center => middle.
    a1 = planner.plan([far_left, far_right, middle], SCREEN)
    assert a1["_robotest"]["pixel_center"] == [480.0, 360.0]
    # Step 2: only one history entry; reference == last click center.
    # Nearest unvisited is far_left or far_right, both at dist 360. Hash tie-break.
    a2 = planner.plan([far_left, far_right], SCREEN)
    assert a2["action_type"] == "click"
    assert a2["_robotest"]["pixel_center"] in ([80.0, 360.0], [840.0, 360.0])
    # Step 3: history has 2 points -> midpoint between them; nearest of the
    # remaining unvisited widget.
    a3 = planner.plan([far_left, far_right], SCREEN)
    assert a3["action_type"] == "click"
    picked3 = a3["_robotest"]["pixel_center"]
    picked2 = a2["_robotest"]["pixel_center"]
    assert picked3 != picked2, "should pick the other one (visited filter)"


def test_edge_escape_emits_random_swipe_when_no_candidates():
    planner = RoboTestPoPPlanner(PoPPlannerConfig(random_seed=42))
    action = planner.plan([], SCREEN)
    assert action["action_type"] == "swipe"
    assert action["_robotest"]["fallback_reason"] == "edge_escape"
    assert action["args"]["direction"] in {"up", "down", "left", "right"}


def test_loop_guard_trips_after_three_same_center_clicks():
    planner = RoboTestPoPPlanner(
        PoPPlannerConfig(edge_margin_ratio=0.05, loop_guard_threshold=3, random_seed=1)
    )
    sticky = _w([460, 340, 500, 380])
    # The visited filter would normally prevent re-clicking the same widget.
    # We bypass it by forcing the planner state: simulate 3 identical click
    # commits, then ensure the 4th step (with any widget set) triggers a
    # swipe.
    fake_action = {
        "action_type": "click",
        "args": {"coordinate": [500, 500], "component": "x"},
        "_robotest": {"pixel_center": [480.0, 360.0]},
    }
    for _ in range(3):
        planner._commit(dict(fake_action, _robotest={"pixel_center": [480.0, 360.0]}),
                        SCREEN[0], SCREEN[1])
    # Now plan: even with new candidate widgets, the loop guard must fire.
    action = planner.plan([_w([60, 60, 100, 100]), sticky], SCREEN)
    assert action["action_type"] == "swipe"
    assert action["_robotest"]["fallback_reason"] == "loop_guard"


def test_visited_filter_excludes_already_clicked_widgets():
    planner = RoboTestPoPPlanner(PoPPlannerConfig(edge_margin_ratio=0.05, random_seed=0))
    w1 = _w([460, 340, 500, 380])  # center (480,360)
    w2 = _w([460, 540, 500, 580])  # center (480,560)
    a1 = planner.plan([w1, w2], SCREEN)
    assert a1["_robotest"]["pixel_center"] == [480.0, 360.0]
    a2 = planner.plan([w1, w2], SCREEN)
    assert a2["action_type"] == "click"
    assert a2["_robotest"]["pixel_center"] == [480.0, 560.0]


def test_reset_clears_state():
    planner = RoboTestPoPPlanner(PoPPlannerConfig(edge_margin_ratio=0.05, random_seed=0))
    w = _w([460, 340, 500, 380])
    planner.plan([w], SCREEN)
    assert planner.step_count == 1
    planner.reset()
    assert planner.step_count == 0
    a = planner.plan([w], SCREEN)
    # After reset, the same widget should be clickable again.
    assert a["action_type"] == "click"
    assert a["_robotest"]["pixel_center"] == [480.0, 360.0]
