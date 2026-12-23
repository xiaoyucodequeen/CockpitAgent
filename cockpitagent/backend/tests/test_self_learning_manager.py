import unittest
from unittest.mock import MagicMock

from managers.self_learning_manager import SelfLearningManager


class TestSelfLearningManagerStatus(unittest.IsolatedAsyncioTestCase):
    def make_manager(self, cv_explorer=None):
        return SelfLearningManager(
            connection_manager=MagicMock(),
            operation_manager=MagicMock(),
            db_session_factory=MagicMock(),
            cv_explorer=cv_explorer,
        )

    async def test_status_includes_current_cv_exploration_state(self):
        cv_explorer = MagicMock()
        cv_explorer.state_summary.return_value = {
            "status": "running",
            "device_id": "default",
            "current_page_id": "settings",
            "new_pages": ["settings", "energy"],
            "confirmed_transitions": [
                {"source_page_id": "home", "target_page_id": "settings"}
            ],
            "pending_trigger_element_id": "settings_energy",
            "observation_count": 4,
        }
        manager = self.make_manager(cv_explorer)
        manager.session_states["sl_test"] = {
            "status": "running",
            "current_step": 0,
            "new_pages": 0,
            "transitions": 0,
        }

        status = await manager.get_status("sl_test")

        self.assertEqual(status["exploration_state"]["current_page_id"], "settings")
        self.assertEqual(status["current_step"], 4)
        self.assertEqual(status["new_pages"], 2)
        self.assertEqual(status["transitions"], 1)
        self.assertEqual(manager.session_states["sl_test"]["current_step"], 0)

    async def test_unknown_session_returns_none(self):
        manager = self.make_manager(MagicMock())

        status = await manager.get_status("missing")

        self.assertIsNone(status)

    async def test_status_remains_compatible_when_explorer_has_no_session(self):
        cv_explorer = MagicMock()
        cv_explorer.state_summary.side_effect = KeyError("missing")
        manager = self.make_manager(cv_explorer)
        manager.session_states["sl_test"] = {
            "status": "running",
            "current_step": 3,
            "new_pages": 1,
            "transitions": 2,
        }

        status = await manager.get_status("sl_test")

        self.assertNotIn("exploration_state", status)
        self.assertEqual(status["current_step"], 3)
        self.assertEqual(status["new_pages"], 1)
        self.assertEqual(status["transitions"], 2)

    async def test_start_rejects_when_agent_is_not_connected(self):
        connection_manager = MagicMock()
        connection_manager.agent_connections = []
        connection_manager.latest_frame = None
        manager = SelfLearningManager(
            connection_manager=connection_manager,
            operation_manager=MagicMock(),
            db_session_factory=MagicMock(),
        )

        with self.assertRaisesRegex(ValueError, "Agent 未连接"):
            await manager.start_exploration(max_steps=15)

        self.assertEqual(manager.session_states, {})
        self.assertEqual(manager.running_tasks, {})


if __name__ == "__main__":
    unittest.main()
