from __future__ import annotations

import asyncio
import base64
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
os.environ.setdefault("SKIP_ENV_VALIDATION", "true")
os.environ.setdefault("MODEL_API_KEY", "test-key")
os.environ.setdefault("MODEL_BASE_URL", "http://localhost:8001/v1")
os.environ.setdefault("MODEL_ID", "test-model")

from managers.appagent_test_manager import (
    AppAgentTestManager,
    CameraObservationSource,
    resolve_appagent_document_dir,
)
from managers.connection_manager import ConnectionManager
from routers.ai_test import AITestRequest, _derive_ablation_flags, ai_test_chat_advanced
from utils.execution_backend import PhysicalBackend


def frame_message(value: int) -> str:
    image = np.full((120, 160, 3), value, np.uint8)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    return "FRAME:" + base64.b64encode(encoded.tobytes()).decode("ascii")


class EmptyDetector:
    def detect(self, _image):
        return []


class AppAgentBackendWiringTests(unittest.TestCase):
    def test_appagent_document_source_is_task_execution_only(self):
        replay_dir, replay_source = resolve_appagent_document_dir(
            repo_root=Path("repo"),
            device_id="default",
            task_type="atomic",
            requested_source="uog_replay_docs",
        )
        exploration_dir, exploration_source = resolve_appagent_document_dir(
            repo_root=Path("repo"),
            device_id="default",
            task_type="exploration",
            requested_source="uog_replay_docs",
        )
        self.assertEqual(replay_source, "uog_replay_docs")
        self.assertEqual(replay_dir.name, "uog_replay_docs")
        self.assertEqual(exploration_source, "auto_docs")
        self.assertEqual(exploration_dir.name, "auto_docs")

        with self.assertRaises(ValueError):
            resolve_appagent_document_dir(
                repo_root=Path("repo"),
                device_id="default",
                task_type="atomic",
                requested_source="unknown",
            )

    def test_appagent_finish_notifies_frontend_with_terminal_progress(self):
        class Client:
            def __init__(self):
                self.messages = []

            async def send_text(self, message):
                self.messages.append(message)

        class Result:
            def __init__(self, session):
                self.session = session

            def scalar_one_or_none(self):
                return self.session

        class Database:
            def __init__(self, session):
                self.session = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def execute(self, _query):
                return Result(self.session)

            async def commit(self):
                return None

        class TodoLists:
            def __init__(self):
                self.updates = []

            async def update_session_status(self, **update):
                self.updates.append(update)

        async def scenario():
            client = Client()
            connections = SimpleNamespace(active_connections=[client])
            todo_lists = TodoLists()
            session = SimpleNamespace()
            manager = AppAgentTestManager(
                connections,
                operation_manager=None,
                todo_list_manager=todo_lists,
                db_session_factory=lambda: Database(session),
            )
            await manager._finish_appagent_session(
                "session-1", "success", "finished", 1, 1
            )
            return client.messages, todo_lists.updates, session

        messages, updates, session = asyncio.run(scenario())
        self.assertEqual(updates, [{"session_id": "session-1", "status": "completed"}])
        self.assertEqual(session.status, "completed")
        self.assertEqual(len(messages), 1)
        payload = __import__("json").loads(messages[0])
        self.assertEqual(payload["type"], "llm_test_progress")
        self.assertEqual(payload["data"]["stage"], "completed")
        self.assertEqual(payload["data"]["documents_generated"], 1)

    def test_appagent_cancel_preserves_cancelled_status(self):
        class Result:
            def __init__(self, session):
                self.session = session

            def scalar_one_or_none(self):
                return self.session

        class Database:
            def __init__(self, session):
                self.session = session

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def execute(self, _query):
                return Result(self.session)

            async def commit(self):
                return None

        class TodoLists:
            def __init__(self):
                self.updates = []

            async def update_session_status(self, **update):
                self.updates.append(update)

        async def scenario():
            session = SimpleNamespace()
            todo_lists = TodoLists()
            manager = AppAgentTestManager(
                SimpleNamespace(active_connections=[]),
                operation_manager=None,
                todo_list_manager=todo_lists,
                db_session_factory=lambda: Database(session),
            )
            manager.cancel_session("session-cancelled")
            self.assertTrue(await manager._check_cancelled("session-cancelled"))
            await manager._finish_appagent_session(
                "session-cancelled", "cancelled", "cancelled", 0, 0
            )
            return todo_lists.updates, session

        updates, session = asyncio.run(scenario())
        self.assertEqual(
            updates,
            [{"session_id": "session-cancelled", "status": "cancelled"}],
        )
        self.assertEqual(session.status, "cancelled")
        self.assertEqual(session.final_status, "failure")

    def test_appagent_ablation_flags_do_not_leak_project_agent_features(self):
        self.assertEqual(
            _derive_ablation_flags("B-AppAgent", None, None),
            (False, False, False, False, False),
        )

    def test_api_accepts_appagent_and_selects_its_manager(self):
        response = asyncio.run(
            ai_test_chat_advanced(
                AITestRequest(message="打开设置", baseline="B-AppAgent", task_type="atomic")
            )
        )
        # The unit test does not run FastAPI lifespan, so the manager is
        # intentionally uninitialized. Reaching this error proves baseline
        # validation and manager routing both accepted B-AppAgent.
        self.assertFalse(response.success)
        self.assertIn("AppAgentTestManager", response.message)

    def test_connection_manager_versions_every_camera_frame(self):
        manager = ConnectionManager()
        self.assertEqual(manager.get_latest_frame_snapshot(), (0, None))
        manager.update_latest_frame(frame_message(10))
        first_seq, first_frame = manager.get_latest_frame_snapshot()
        manager.update_latest_frame(frame_message(20))
        second_seq, _ = manager.get_latest_frame_snapshot()
        self.assertEqual(first_seq, 1)
        self.assertTrue(first_frame.startswith("FRAME:"))
        self.assertEqual(second_seq, 2)

    def test_post_action_observation_waits_for_new_stable_frames(self):
        async def scenario():
            manager = ConnectionManager()
            manager.update_latest_frame(frame_message(10))
            source = CameraObservationSource(
                manager,
                EmptyDetector(),
                frame_timeout=1.0,
                stable_frame_count=2,
                stable_diff_threshold=0.0,
            )

            async def update_frames():
                await asyncio.sleep(0.03)
                manager.update_latest_frame(frame_message(30))
                await asyncio.sleep(0.06)
                manager.update_latest_frame(frame_message(30))

            async def no_roi(message):
                raw = base64.b64decode(message.split("FRAME:", 1)[1])
                return raw, None

            updater = asyncio.create_task(update_frames())
            with patch("managers.appagent_test_manager.get_frame_with_bbox_roi", no_roi):
                observation = await source.observe(after_frame_seq=1)
            await updater
            return observation

        observation = asyncio.run(scenario())
        self.assertEqual(observation.frame_seq, 3)
        self.assertEqual(len(observation.elements), 0)

    def test_post_action_capture_skips_element_detection(self):
        class CountingDetector:
            def __init__(self):
                self.calls = 0

            def detect(self, _image):
                self.calls += 1
                return []

        async def scenario():
            manager = ConnectionManager()
            manager.update_latest_frame(frame_message(10))
            detector = CountingDetector()
            source = CameraObservationSource(manager, detector, stable_frame_count=1)

            async def no_roi(message):
                raw = base64.b64decode(message.split("FRAME:", 1)[1])
                return raw, None

            with patch("managers.appagent_test_manager.get_frame_with_bbox_roi", no_roi):
                captured = await source.capture()
                calls_after_capture = detector.calls
                await source.observe()
            return captured, calls_after_capture, detector.calls

        captured, calls_after_capture, total_calls = asyncio.run(scenario())
        self.assertEqual(captured.elements, [])
        self.assertEqual(calls_after_capture, 0)
        self.assertEqual(total_calls, 1)

    def test_click_reaches_existing_robot_wire_protocol(self):
        class Connections:
            def __init__(self):
                self.agent_messages = []

            async def broadcast(self, _message):
                return 1

            async def broadcast_to_agents(self, message):
                self.agent_messages.append(message)
                return True

        class Operations:
            def create_operation(self, _operation_id):
                return None

            async def wait_for_operation(self, _operation_id):
                return {"success": True}

        async def scenario():
            connections = Connections()
            result = await PhysicalBackend().execute(
                {
                    "action_type": "click",
                    "args": {"coordinate": [500, 400], "component": "设置"},
                },
                connection_manager=connections,
                operation_manager=Operations(),
            )
            return result, connections.agent_messages

        result, messages = asyncio.run(scenario())
        self.assertEqual(result, (True, None))
        self.assertEqual(len(messages), 1)
        self.assertTrue(messages[0].startswith("CLICK:2000,1200:"))


if __name__ == "__main__":
    unittest.main()
