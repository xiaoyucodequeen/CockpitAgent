from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault("SKIP_ENV_VALIDATION", "true")
os.environ.setdefault("MODEL_API_KEY", "test-key")
os.environ.setdefault("MODEL_BASE_URL", "http://localhost:8001/v1")
os.environ.setdefault("MODEL_ID", "test-model")

from agents.agent_s_manager import AgentSManager
from routers.ai_test import (
    AITestRequest,
    _derive_ablation_flags,
    _parking_module_enabled_for_baseline,
    ai_test_chat_advanced,
    get_formal_experiment_profile,
)


def test_llm_only_profile_is_pure_direct_doubao():
    profile = get_formal_experiment_profile("b1")

    assert profile is not None
    assert profile.name == "LLM-only"
    assert profile.model_size == "doubao"
    assert profile.enable_uog_controller is False
    assert profile.enable_pse is False
    assert profile.enable_context is False
    assert profile.enable_local_context is False
    assert profile.enable_safety is True
    assert profile.enable_action_verifier is False
    assert profile.direct_mode is True
    assert _derive_ablation_flags("B1", True, False) == (
        False,
        True,
        False,
        True,
        False,
    )


def test_full_profile_is_fixed_hybrid_uog():
    profile = get_formal_experiment_profile("B4")

    assert profile is not None
    assert profile.name == "Full"
    assert profile.model_size == "doubao-distilled-2b"
    assert profile.allowed_model_sizes == (
        "doubao-distilled-2b",
        "quantized-distilled-2b",
    )
    assert profile.enable_uog_controller is True
    assert profile.enable_pse is True
    assert profile.enable_context is False
    assert profile.enable_local_context is False
    assert profile.enable_safety is True
    assert profile.enable_action_verifier is False
    assert profile.direct_mode is False


def test_dedicated_parking_module_is_full_only():
    assert _parking_module_enabled_for_baseline("B4") is True
    assert _parking_module_enabled_for_baseline("b1") is False
    assert _parking_module_enabled_for_baseline("B-APPAGENT") is False
    assert _parking_module_enabled_for_baseline("B2B") is False
    assert _parking_module_enabled_for_baseline("B-ROBO") is False


def test_formal_profile_rejects_an_incompatible_model():
    response = asyncio.run(
        ai_test_chat_advanced(
            AITestRequest(
                message="打开设置",
                baseline="B1",
                model_size="distilled-c",
            )
        )
    )

    assert response.success is False
    assert "仅支持模型策略 doubao" in response.message


def test_deprecated_ablation_is_rejected_before_manager_start():
    response = asyncio.run(
        ai_test_chat_advanced(
            AITestRequest(message="打开设置", baseline="B5")
        )
    )

    assert response.success is False
    assert "退出正式实验入口" in response.message


def test_direct_manager_passes_only_the_supplied_task_observation():
    class Worker:
        model_size = "doubao"

        def __init__(self):
            self.call = None

        async def decide_next_action(self, **kwargs):
            self.call = kwargs
            return SimpleNamespace(
                action_type="terminate",
                args={"status": "success"},
                thought="done",
                action_desc="agent.done()",
                raw_response="Action: agent.done()",
            )

    worker = Worker()
    manager = AgentSManager(worker=worker, direct_mode=True)
    manager.reset()
    history = [{"step": 1, "description": "点击设置", "success": True}]

    _, action = asyncio.run(
        manager.predict(
            instruction="打开设置",
            observation={"screenshot": b"frame", "history": history},
        )
    )

    assert action["action_type"] == "terminate"
    assert worker.call["instruction"] == "打开设置"
    assert worker.call["history"] == history[-3:]
    assert worker.call["context_text"] is None
    assert worker.call["local_context"] is None
