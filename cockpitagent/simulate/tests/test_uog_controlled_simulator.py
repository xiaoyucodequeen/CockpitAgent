"""Integration smoke test for CV PSE -> UOG -> distilled click -> CV verify.

The actual distilled endpoint is replaced with a deterministic response, so
the test never sends screenshots outside the local process.
"""

from pathlib import Path

import pytest

from agents.uitars_worker import DISTILLED_CLICK_PROMPT
from simulate.engine.simulator import SimulateSession


@pytest.mark.asyncio
@pytest.mark.integration
async def test_uog_controls_two_frame_simulation_without_external_model_call():
    repo_root = Path(__file__).resolve().parents[2]
    images = repo_root / "backend" / "scripts" / "UOG_manual" / "images_20260703"
    home_frame = (images / "Home.jpg").read_bytes()
    settings_frame = (images / "Settings_Vehicle.jpg").read_bytes()

    session = SimulateSession(
        session_id="uog-smoke",
        instruction="点击设置",
        device_id="default",
        enable_safety=False,
        model_size="distilled-c",
        enable_context=False,
        enable_pse=True,
        enable_local_context=False,
        enable_uog_controller=True,
        resize_ratio=1.0,
    )
    await session.init_components()

    manager = session.manager_factory.get_manager(session.session_id)
    captured_messages = []

    async def fake_distilled_call(messages):
        captured_messages.append(messages)
        return (
            "Thought: 找到车辆设置\n"
            "Action: click(start_box='<|box_start|>(0.050,0.900)<|box_end|>')"
        )

    manager.worker._call_vllm = fake_distilled_call

    first = await session.run_step(home_frame)
    assert first["action"]["action_type"] == "click"
    assert first["manager_info"]["uog_controlled"] is True
    assert first["uog_state"]["phase"] == "verifying"
    assert first["uog_state"]["pending_expected_page_id"] == "uog_setting_vehicle"

    # distilled-c receives only the exact atomic click prompt used in training.
    user_parts = captured_messages[0][-1]["content"]
    text_parts = [part["text"] for part in user_parts if part["type"] == "text"]
    assert text_parts == [
        DISTILLED_CLICK_PROMPT.format(task="点击车辆设置")
    ]
    assert "uog_home_day" not in text_parts[0]
    assert "历史" not in text_parts[0]

    second = await session.run_step(settings_frame)
    assert second["action"]["action_type"] == "terminate"
    assert second["action"]["args"]["status"] == "success"
    assert second["uog_state"]["phase"] == "completed"
    assert len(captured_messages) == 1
