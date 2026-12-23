import unittest
from unittest.mock import AsyncMock, MagicMock

from agents.cv_explorer import CVExplorer


def make_explorer(*, stable_observations=2):
    recorder = MagicMock()
    recorder.device_id = "default"
    recorder.known_pages = {"home", "settings"}
    recorder.init = AsyncMock()
    recorder.load_elements = AsyncMock(return_value=[])
    recorder.save_discovered_page = AsyncMock(return_value=True)
    recorder.record_transition = AsyncMock(return_value=True)
    recorder.load_transition_map = AsyncMock(return_value={})
    recorder.flush_pending = AsyncMock()
    pse = MagicMock()
    pse.observation_evaluator = MagicMock()
    explorer = CVExplorer(
        uitars_test_manager=MagicMock(),
        page_state_estimator=pse,
        uog_recorder=recorder,
        topology_prompt_builder=MagicMock(),
        db_session_factory=MagicMock(),
        stable_observations=stable_observations,
    )
    return explorer, recorder, pse


class TestUOGExplorationController(unittest.IsolatedAsyncioTestCase):
    async def test_page_content_is_selected_before_fixed_bars(self):
        explorer, recorder, _ = make_explorer()
        recorder.load_elements.return_value = [
            {
                "element_id": "home_user",
                "name": "用户图标",
                "type": "icon",
                "bbox": [0.036, 0.04, 0.058, 0.079],
                "zone": "左上",
                "confidence": "high",
            },
            {
                "element_id": "home_map",
                "name": "地图图标",
                "type": "icon",
                "bbox": [700, 930, 760, 980],
                "zone": "右下",
                "confidence": "high",
            },
            {
                "element_id": "home_manual",
                "name": "电子手册",
                "type": "card",
                "bbox": [300, 300, 600, 500],
                "zone": "中心",
                "confidence": "high",
            },
        ]
        await explorer.start(session_id="content-first")

        decision = await explorer.observe(
            "content-first", b"frame", "home"
        )

        self.assertEqual(decision.args["element_id"], "home_manual")
        self.assertEqual(
            decision.control_reason, "explore_untried_element"
        )

    async def test_global_fixed_element_is_attempted_once_after_content(self):
        explorer, recorder, _ = make_explorer(stable_observations=1)
        recorder.load_elements.return_value = [
            {
                "element_id": "home_user_icon",
                "name": "用户图标",
                "type": "icon",
                "bbox": [0.036, 0.04, 0.058, 0.079],
                "zone": "左上",
                "confidence": "high",
            },
            {
                "element_id": "home_user_button",
                "name": "用户按钮",
                "type": "button",
                "bbox": [36, 40, 58, 79],
                "zone": "左上",
                "confidence": "high",
            },
        ]
        await explorer.start(session_id="fixed-once")

        first = await explorer.observe("fixed-once", b"home", "home")
        self.assertEqual(
            first.control_reason, "explore_global_fixed_element"
        )
        await explorer.report_action_result("fixed-once", True, first)

        finished = await explorer.observe(
            "fixed-once", b"home-after-click", "home"
        )
        self.assertEqual(finished.action_type, "terminate")
        state = explorer._running_sessions["fixed-once"]
        self.assertEqual(
            state.attempted_global_fixed_elements, {"top:用户"}
        )

    async def test_home_fixed_element_is_reserved_for_recovery(self):
        explorer, recorder, _ = make_explorer()
        recorder.load_elements.return_value = [
            {
                "element_id": "home_dock",
                "name": "主页图标",
                "type": "icon",
                "bbox": [20, 930, 80, 980],
                "zone": "左下",
                "confidence": "high",
            }
        ]
        await explorer.start(session_id="home-reserved")

        decision = await explorer.observe(
            "home-reserved", b"home", "home"
        )

        self.assertEqual(decision.action_type, "terminate")

    async def test_fixed_element_stops_after_failure_retry_limit(self):
        explorer, recorder, _ = make_explorer()
        recorder.load_elements.return_value = [
            {
                "element_id": "home_user",
                "name": "用户图标",
                "type": "icon",
                "bbox": [0.036, 0.04, 0.058, 0.079],
                "zone": "左上",
                "confidence": "high",
            }
        ]
        await explorer.start(session_id="fixed-failure")

        first = await explorer.observe(
            "fixed-failure", b"home", "home"
        )
        await explorer.report_action_result(
            "fixed-failure", False, first
        )
        retry = explorer.next_action("fixed-failure")
        self.assertEqual(retry.args["element_id"], "home_user")

        await explorer.report_action_result(
            "fixed-failure", False, retry
        )
        finished = explorer.next_action("fixed-failure")

        self.assertEqual(finished.action_type, "terminate")
        state = explorer._running_sessions["fixed-failure"]
        self.assertEqual(
            state.attempted_global_fixed_elements, {"top:用户"}
        )

    async def test_non_root_page_recovers_before_fixed_bar_exploration(self):
        explorer, recorder, _ = make_explorer(stable_observations=1)
        recorder.load_elements.side_effect = [
            [
                {
                    "element_id": "home_settings",
                    "name": "车辆设置",
                    "type": "card",
                    "bbox": [300, 300, 600, 500],
                    "zone": "中心",
                    "confidence": "high",
                }
            ],
            [
                {
                    "element_id": "settings_user",
                    "name": "用户图标",
                    "type": "icon",
                    "bbox": [0.036, 0.04, 0.058, 0.079],
                    "zone": "左上",
                    "confidence": "high",
                }
            ],
        ]
        await explorer.start(session_id="recover-first")
        open_settings = await explorer.observe(
            "recover-first", b"home", "home"
        )
        await explorer.report_action_result(
            "recover-first", True, open_settings
        )

        recovery = await explorer.observe(
            "recover-first", b"settings", "settings"
        )

        self.assertEqual(
            recovery.control_reason,
            "recover_to_home_for_remaining_frontier",
        )
        self.assertTrue(recovery.args["synthetic_recovery"])

    async def test_fixed_bar_transition_keeps_original_trigger_id(self):
        explorer, recorder, _ = make_explorer(stable_observations=1)
        recorder.load_elements.side_effect = [
            [
                {
                    "element_id": "home_profile",
                    "name": "用户图标",
                    "type": "icon",
                    "bbox": [0.036, 0.04, 0.058, 0.079],
                    "zone": "左上",
                    "confidence": "high",
                }
            ],
            [],
        ]
        await explorer.start(session_id="fixed-transition")
        decision = await explorer.observe(
            "fixed-transition", b"home", "home"
        )
        await explorer.report_action_result(
            "fixed-transition", True, decision
        )

        await explorer.observe(
            "fixed-transition", b"profile", "profile"
        )

        recorder.record_transition.assert_awaited_once_with(
            source_page_id="home",
            target_page_id="profile",
            trigger_element_id="home_profile",
            action="click",
            session_id="fixed-transition",
        )

    async def test_uog_selects_exact_safe_element_and_uses_worker_only_for_click(
        self,
    ):
        explorer, recorder, _ = make_explorer()
        recorder.load_elements.return_value = [
            {
                "element_id": "home_delete",
                "name": "恢复出厂设置",
                "type": "button",
                "bbox": [100, 100, 300, 200],
                "zone": "左上",
                "confidence": "high",
            },
            {
                "element_id": "home_back",
                "name": "返回",
                "type": "icon",
                "bbox": [20, 100, 80, 180],
                "zone": "左上",
                "confidence": "high",
            },
            {
                "element_id": "home_settings",
                "name": "车辆设置",
                "type": "card",
                "bbox": [300, 300, 600, 500],
                "zone": "中心",
                "confidence": "high",
            }
        ]
        await explorer.start(session_id="s1")

        decision = await explorer.observe("s1", b"frame", "home")

        self.assertEqual(decision.action_type, "click")
        self.assertTrue(decision.requires_worker)
        self.assertEqual(decision.args["element_id"], "home_settings")
        self.assertEqual(decision.source_page_id, "home")

    async def test_transition_is_written_only_after_two_stable_frames(self):
        explorer, recorder, _ = make_explorer(stable_observations=2)
        recorder.load_elements.side_effect = [
            [
                {
                    "element_id": "home_settings",
                    "name": "车辆设置",
                    "type": "card",
                    "bbox": [300, 300, 600, 500],
                    "zone": "中心",
                    "confidence": "high",
                }
            ],
            [],
        ]
        await explorer.start(session_id="s2")
        decision = await explorer.observe("s2", b"home", "home")
        await explorer.report_action_result("s2", True, decision)

        waiting = await explorer.observe("s2", b"settings-1", "settings")
        self.assertEqual(waiting.action_type, "wait")
        recorder.record_transition.assert_not_awaited()

        await explorer.observe("s2", b"settings-2", "settings")
        recorder.record_transition.assert_awaited_once_with(
            source_page_id="home",
            target_page_id="settings",
            trigger_element_id="home_settings",
            action="click",
            session_id="s2",
        )

    async def test_unknown_page_is_confirmed_then_doubao_is_called_once(self):
        explorer, recorder, pse = make_explorer(stable_observations=2)
        explorer._frame_dhash = MagicMock(return_value=0x1234)
        await explorer.start(session_id="s3")

        first = await explorer.observe("s3", b"new-1", None)
        self.assertEqual(first.action_type, "wait")
        recorder.save_discovered_page.assert_not_awaited()

        await explorer.observe("s3", b"new-2", None)
        recorder.save_discovered_page.assert_awaited_once()
        page_id = recorder.save_discovered_page.await_args.args[0]
        self.assertTrue(page_id.startswith("uog_auto_"))
        pse.update_all_pages.assert_called()
