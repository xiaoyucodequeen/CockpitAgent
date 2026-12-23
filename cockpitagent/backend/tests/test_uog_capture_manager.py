import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from managers.uog_capture_manager import UOGCaptureManager


class _FakeRobotLock:
    def __init__(self):
        self.acquired = []
        self.released = []

    async def acquire_lock(self, task_type, task_info):
        self.acquired.append((task_type, task_info))
        return True

    async def release_lock(self, task_id):
        self.released.append(task_id)
        return True

    def get_lock_status(self):
        return {"locked": False}


class _FakeBackend:
    def __init__(self):
        self.actions = []

    async def execute(self, action, **kwargs):
        self.actions.append(action)
        return True, None


class _FakeTestManager:
    def __init__(self):
        self.frames = [b"before", b"after-1", b"after-2"]
        self.backend = _FakeBackend()
        self.notifications = []

    async def _get_latest_frame(self):
        return self.frames.pop(0)

    @staticmethod
    def _resize_frame_for_worker(frame):
        return frame

    @staticmethod
    def _remap_roi_coordinate(coordinate):
        return coordinate

    def _create_execution_backend(self, mode, noise):
        return self.backend

    async def _notify_progress(self, **kwargs):
        self.notifications.append(kwargs)


class UOGCaptureManagerTests(unittest.IsolatedAsyncioTestCase):
    def make_manager(self):
        self.robot_lock = _FakeRobotLock()
        self.test_manager = _FakeTestManager()
        manager = UOGCaptureManager(
            connection_manager=MagicMock(),
            operation_manager=MagicMock(),
            db_session_factory=MagicMock(),
            robot_lock_manager=self.robot_lock,
            uitars_test_manager=self.test_manager,
            page_state_estimator=MagicMock(),
        )
        manager.recorder.init = AsyncMock()
        manager.POST_CLICK_DELAY_SECONDS = 0
        manager.STABILITY_DELAY_SECONDS = 0
        return manager

    async def test_capture_calls_model_and_click_exactly_once(self):
        manager = self.make_manager()
        manager._estimate_page = AsyncMock(
            side_effect=[
                {
                    "page_id": "page_a",
                    "page_name": "A",
                    "confidence": 0.9,
                    "candidates": [],
                    "is_unknown": False,
                    "suggested_name": "",
                    "doubao": None,
                },
                {
                    "page_id": "page_b",
                    "page_name": "B",
                    "confidence": 0.9,
                    "candidates": [],
                    "is_unknown": False,
                    "suggested_name": "",
                    "doubao": None,
                },
                {
                    "page_id": "page_b",
                    "page_name": "B",
                    "confidence": 0.92,
                    "candidates": [],
                    "is_unknown": False,
                    "suggested_name": "",
                    "doubao": None,
                },
            ]
        )
        manager._fill_transition_preview = AsyncMock()
        worker = MagicMock()
        worker.locate = AsyncMock(
            return_value=SimpleNamespace(
                action_type="click",
                args={"coordinate": [320, 480], "component": "能源管理"},
                thought="locate",
                action_desc="click",
                raw_response="click(320,480)",
            )
        )
        factory = MagicMock()

        with (
            patch(
                "managers.uog_capture_manager.get_uitars_worker",
                return_value=worker,
            ),
            patch(
                "managers.uog_capture_manager.get_uitars_worker_factory",
                return_value=factory,
            ),
        ):
            started = await manager.start_capture(
                instruction="点击能源管理",
                chat_session_id="chat-1",
            )
            task = manager._tasks[started["capture_id"]]
            await task

        record = await manager.get_capture(started["capture_id"])
        self.assertEqual(record["status"], "review_required")
        self.assertEqual(worker.locate.await_count, 1)
        self.assertEqual(len(self.test_manager.backend.actions), 1)
        self.assertEqual(
            self.test_manager.backend.actions[0]["action_type"], "click"
        )
        self.assertEqual(self.robot_lock.released, [started["capture_id"]])

    async def test_wait_fails_without_review_record(self):
        manager = self.make_manager()
        manager._estimate_page = AsyncMock(
            return_value={
                "page_id": "page_a",
                "page_name": "A",
                "confidence": 0.9,
                "candidates": [],
                "is_unknown": False,
                "suggested_name": "",
                "doubao": None,
            }
        )
        worker = MagicMock()
        worker.locate = AsyncMock(
            return_value=SimpleNamespace(
                action_type="wait",
                args={"time": 1},
                thought="",
                action_desc="wait",
                raw_response="wait()",
            )
        )

        with (
            patch(
                "managers.uog_capture_manager.get_uitars_worker",
                return_value=worker,
            ),
            patch(
                "managers.uog_capture_manager.get_uitars_worker_factory",
                return_value=MagicMock(),
            ),
        ):
            started = await manager.start_capture(
                instruction="点击能源管理",
                chat_session_id="chat-2",
            )
            task = manager._tasks[started["capture_id"]]
            await task

        record = await manager.get_capture(started["capture_id"])
        self.assertEqual(record["status"], "failed")
        self.assertIn("必须返回 click", record["error"])
        self.assertEqual(self.test_manager.backend.actions, [])
        self.assertNotIn("chat-2", manager._capture_by_chat)

    async def test_same_page_confirmation_is_idempotent_and_writes_no_edge(self):
        manager = self.make_manager()
        capture_id = "uog_capture_confirm"
        now = datetime.now(timezone.utc)
        manager._captures[capture_id] = {
            "capture_id": capture_id,
            "chat_session_id": "chat-3",
            "instruction": "点击开关",
            "status": "review_required",
            "stage": "review_required",
            "stage_message": "等待确认",
            "created_at": now,
            "updated_at": now,
            "expires_at": now + timedelta(minutes=30),
            "before_image": b"before",
            "after_image": b"after",
            "source": {},
            "target": {},
            "model_action": {"coordinate": [500, 500]},
            "trigger_name": "开关",
            "result": None,
            "error": None,
        }
        manager._capture_by_chat["chat-3"] = capture_id
        manager._validate_page_selections = AsyncMock()
        manager._resolve_page = AsyncMock(
            side_effect=[
                {"page_id": "same", "page_name": "同页", "created": False},
                {"page_id": "same", "page_name": "同页", "created": False},
            ]
        )
        manager._resolve_trigger_element = AsyncMock(
            return_value={
                "element_id": "same_e1",
                "name": "开关",
                "bbox": [0.4, 0.4, 0.6, 0.6],
            }
        )
        manager._refresh_uog_runtime = AsyncMock()
        manager.recorder.record_transition = AsyncMock()

        first = await manager.confirm_capture(
            capture_id,
            source={"page_id": "same"},
            target={"page_id": "same"},
            trigger_name="开关",
        )
        second = await manager.confirm_capture(
            capture_id,
            source={"page_id": "same"},
            target={"page_id": "same"},
            trigger_name="开关",
        )

        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(second["status"], "confirmed")
        self.assertTrue(first["result"]["same_page"])
        manager.recorder.record_transition.assert_not_awaited()
        self.assertEqual(manager._resolve_page.await_count, 2)

    async def test_force_target_analysis_is_cached_and_keeps_review_state(self):
        manager = self.make_manager()
        capture_id = "uog_capture_force_target"
        now = datetime.now(timezone.utc)
        manager._captures[capture_id] = {
            "capture_id": capture_id,
            "chat_session_id": "chat-force",
            "status": "review_required",
            "stage": "review_required",
            "stage_message": "等待确认",
            "created_at": now,
            "updated_at": now,
            "expires_at": now + timedelta(minutes=30),
            "before_image": b"before",
            "after_image": b"passenger-seat-page",
            "source": {"page_id": "page_a", "page_name": "A"},
            "target": {
                "page_id": "page_a",
                "page_name": "A",
                "confidence": 0.81,
                "is_unknown": False,
                "suggested_name": "",
                "doubao": None,
            },
            "existing_transition": False,
            "target_conflict": False,
            "conflict_targets": [],
        }
        suggestion = {
            "page_name": "副驾座椅设置",
            "elements": [
                {
                    "name": "副驾座椅加热",
                    "type": "switch",
                    "bbox": [0.2, 0.3, 0.8, 0.4],
                }
            ],
        }
        manager._suggest_unknown_page = AsyncMock(return_value=suggestion)

        first = await manager.analyze_target_as_new_page(capture_id)
        second = await manager.analyze_target_as_new_page(capture_id)

        self.assertEqual(first["status"], "review_required")
        self.assertIsNone(first["target"]["page_id"])
        self.assertEqual(first["target"]["pse_page_id"], "page_a")
        self.assertEqual(
            first["target"]["suggested_name"], "副驾座椅设置"
        )
        self.assertEqual(len(first["target"]["doubao"]["elements"]), 1)
        self.assertTrue(second["target"]["force_analyzed"])
        self.assertEqual(manager._suggest_unknown_page.await_count, 1)
        self.assertEqual(self.robot_lock.acquired, [])
        self.assertEqual(self.robot_lock.released, [])

    async def test_force_analyzed_elements_are_used_when_saving_new_target(self):
        manager = self.make_manager()
        capture_id = "uog_capture_force_confirm"
        now = datetime.now(timezone.utc)
        detected = {
            "page_name": "副驾座椅设置",
            "elements": [{"name": "座椅加热", "bbox": [0.2, 0.3, 0.8, 0.4]}],
        }
        manager._captures[capture_id] = {
            "capture_id": capture_id,
            "chat_session_id": "chat-force-confirm",
            "instruction": "点击副驾座椅",
            "status": "review_required",
            "stage": "review_required",
            "stage_message": "等待确认",
            "created_at": now,
            "updated_at": now,
            "expires_at": now + timedelta(minutes=30),
            "before_image": b"before",
            "after_image": b"passenger-seat-page",
            "source": {"page_id": "page_a", "doubao": None},
            "target": {
                "page_id": None,
                "suggested_name": "副驾座椅设置",
                "doubao": detected,
                "force_analyzed": True,
            },
            "model_action": {"coordinate": [500, 500]},
            "trigger_name": "副驾座椅",
            "result": None,
            "error": None,
        }
        manager._validate_page_selections = AsyncMock()
        manager._resolve_page = AsyncMock(
            side_effect=[
                {"page_id": "page_a", "page_name": "A", "created": False},
                {
                    "page_id": "new_page",
                    "page_name": "副驾座椅设置",
                    "created": True,
                },
            ]
        )
        manager._resolve_trigger_element = AsyncMock(
            return_value={
                "element_id": "page_a_e1",
                "name": "副驾座椅",
                "bbox": [0.4, 0.4, 0.6, 0.6],
            }
        )
        manager.recorder.record_transition = AsyncMock(return_value=True)
        manager._refresh_uog_runtime = AsyncMock()

        result = await manager.confirm_capture(
            capture_id,
            source={"page_id": "page_a"},
            target={"new_page_name": "副驾座椅设置"},
            trigger_name="副驾座椅",
        )

        target_call = manager._resolve_page.await_args_list[1]
        self.assertIs(target_call.kwargs["detected"], detected)
        self.assertTrue(result["result"]["transition_saved"])
        manager.recorder.record_transition.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
