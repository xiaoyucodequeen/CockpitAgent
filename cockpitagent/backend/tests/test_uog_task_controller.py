from types import SimpleNamespace

import pytest

from agents.agent_s_manager import AgentSManager, AgentSManagerFactory
from agents.uog_task_controller import UOGControllerPhase, UOGTaskController


def candidate(
    page_id: str,
    *,
    page_name: str | None = None,
    target_element: str | None = None,
    match_source: str = "page_name",
):
    return SimpleNamespace(
        page_id=page_id,
        page_name=page_name or page_id,
        target_element=target_element,
        match_source=match_source,
    )


def goal(
    name: str,
    *candidates,
    goal_type: str = "navigate",
    order: int = 1,
    delegated_instruction: str | None = None,
    anchor_goal_order: int | None = None,
    parking_operation: str | None = None,
    parking_direction: str | None = None,
    parking_entry_page_id: str | None = None,
):
    return SimpleNamespace(
        goal=name,
        candidates=list(candidates),
        goal_type=goal_type,
        order=order,
        delegated_instruction=delegated_instruction,
        anchor_goal_order=anchor_goal_order,
        parking_operation=parking_operation,
        parking_direction=parking_direction,
        parking_entry_page_id=parking_entry_page_id,
    )


class FakeResolver:
    def __init__(self, goals):
        self.goals = goals
        self.calls = []

    async def resolve(self, instruction, current_page_id, top_k, **kwargs):
        self.calls.append((instruction, current_page_id, top_k, kwargs))
        return SimpleNamespace(
            sub_goals=self.goals,
            used_llm=False,
            validation_error=None,
        )


class FakeNavigator:
    def __init__(self, paths):
        self.paths = paths
        self.calls = []

    async def find_paths(self, start_page_id, target_page_id, top_k=1):
        self.calls.append((start_page_id, target_page_id, top_k))
        item = self.paths.get((start_page_id, target_page_id))
        return [item] if item else []


def path(*pages, element_names=None):
    names = list(element_names or [])
    actions = []
    for index in range(len(pages) - 1):
        name = names[index] if index < len(names) else f"入口{index + 1}"
        actions.append(
            {
                "action": "click",
                "element_name": name,
                "coordinate": [100 + index, 200 + index],
            }
        )
    return {"path": list(pages), "actions": actions}


@pytest.mark.asyncio
async def test_path_advances_only_after_expected_page_is_observed():
    resolver = FakeResolver([goal("到C", candidate("C"))])
    navigator = FakeNavigator({("A", "C"): path("A", "B", "C")})
    controller = UOGTaskController(resolver, navigator)

    await controller.start("到C", "A")
    first = controller.next_action()
    assert first.expected_page_id == "B"
    assert controller.path_step == 0

    await controller.report_action_result(True, first)
    assert controller.phase == UOGControllerPhase.VERIFYING
    assert controller.path_step == 0

    await controller.observe_page("B")
    assert controller.phase == UOGControllerPhase.READY
    assert controller.path_step == 1

    second = controller.next_action()
    await controller.report_action_result(True, second)
    await controller.observe_page("C")
    assert controller.is_complete
    assert controller.next_action().action_type == "terminate"


@pytest.mark.asyncio
async def test_unexpected_known_page_replans_from_actual_page():
    resolver = FakeResolver([goal("到C", candidate("C"))])
    navigator = FakeNavigator(
        {
            ("A", "C"): path("A", "B", "C"),
            ("X", "C"): path("X", "C", element_names=["X到C"]),
        }
    )
    controller = UOGTaskController(resolver, navigator)

    await controller.start("到C", "A")
    first = controller.next_action()
    await controller.report_action_result(True, first)
    await controller.observe_page("X")

    assert controller.replan_count == 1
    assert controller.current_page_id == "X"
    assert controller.planned_path == ["X", "C"]
    assert controller.next_action().action_description == "点击X到C"


@pytest.mark.asyncio
async def test_unknown_observation_fails_instead_of_guessing_page():
    resolver = FakeResolver([goal("到B", candidate("B"))])
    navigator = FakeNavigator({("A", "B"): path("A", "B")})
    controller = UOGTaskController(
        resolver,
        navigator,
        max_unknown_observations=2,
    )

    await controller.start("到B", "A")
    action = controller.next_action()
    await controller.report_action_result(True, action)
    await controller.observe_page(None)
    await controller.observe_page(None)
    assert not controller.is_failed
    await controller.observe_page(None)
    assert controller.is_failed
    assert "UNKNOWN" in controller.failure_reason


@pytest.mark.asyncio
async def test_no_resolved_goals_hands_task_back_to_normal_model():
    controller = UOGTaskController(FakeResolver([]), FakeNavigator({}))

    await controller.start("关闭插枪保温", "A")

    assert controller.has_no_plan
    assert not controller.is_failed
    assert controller.failure_reason is None
    assert "子目标" in controller.no_plan_reason

    # Later observations must not restart planning or turn NO_PLAN into failure.
    await controller.observe_page("A")
    assert controller.has_no_plan


@pytest.mark.asyncio
async def test_goal_without_candidates_hands_task_back_to_normal_model():
    controller = UOGTaskController(
        FakeResolver([goal("关闭插枪保温")]),
        FakeNavigator({}),
    )

    await controller.start("关闭插枪保温", "A")

    assert controller.has_no_plan
    assert not controller.is_failed
    assert "没有候选页面" in controller.no_plan_reason


@pytest.mark.asyncio
async def test_unreachable_candidates_hand_task_back_to_normal_model():
    navigator = FakeNavigator({})
    controller = UOGTaskController(
        FakeResolver([goal("进入设置", candidate("B"), candidate("C"))]),
        navigator,
    )

    await controller.start("进入设置", "A")

    assert controller.has_no_plan
    assert not controller.is_failed
    assert controller.target_page_id is None
    assert controller.planned_path == []
    assert "均不可达" in controller.no_plan_reason
    assert len(navigator.calls) == 2


@pytest.mark.asyncio
async def test_same_page_target_element_completes_after_successful_click():
    resolver = FakeResolver(
        [
            goal(
                "在页内打开开关",
                goal_type="in_page_action",
                delegated_instruction="打开开关",
            )
        ]
    )
    controller = UOGTaskController(resolver, FakeNavigator({}))

    await controller.start("打开开关", "A")
    action = controller.next_action()
    assert action.action_type == "delegate"
    assert action.delegated_instruction == "打开开关"
    assert action.args["delegated_instruction"] == "打开开关"
    assert controller.phase == UOGControllerPhase.MODEL_DELEGATED

    await controller.report_action_result(True, action, executed_action_type="click")
    assert controller.is_complete
    assert not controller.should_run_pse_before_next_action


@pytest.mark.asyncio
async def test_failed_page_local_click_does_not_complete_goal():
    resolver = FakeResolver(
        [
            goal(
                "在页内打开开关",
                goal_type="in_page_action",
                delegated_instruction="打开开关",
            )
        ]
    )
    controller = UOGTaskController(resolver, FakeNavigator({}))

    await controller.start("打开开关", "A")
    action = controller.next_action()

    await controller.report_action_result(False, action, executed_action_type="click")
    assert not controller.is_failed
    assert not controller.is_complete
    assert controller.phase == UOGControllerPhase.MODEL_DELEGATED
    assert controller.action_retry_count == 1


@pytest.mark.asyncio
async def test_element_transition_goal_uses_uog_path_instead_of_delegate():
    resolver = FakeResolver(
        [
            goal("打开能源管理", candidate("B")),
            goal(
                "打开能量流",
                candidate(
                    "C",
                    target_element="能量流",
                    match_source="element_transition",
                ),
            ),
        ]
    )
    navigator = FakeNavigator(
        {
            ("A", "B"): path("A", "B", element_names=["能源管理"]),
            ("B", "C"): path("B", "C", element_names=["能量流"]),
        }
    )
    controller = UOGTaskController(resolver, navigator)

    await controller.start("打开能源管理并打开能量流", "A")
    first = controller.next_action()
    assert first.action_type == "click"
    assert first.args["element_name"] == "能源管理"
    assert first.expected_page_id == "B"

    await controller.report_action_result(True, first)
    await controller.observe_page("B")
    second = controller.next_action()

    assert second.action_type == "click"
    assert second.args["element_name"] == "能量流"
    assert second.expected_page_id == "C"
    assert second.control_reason == "path_transition"
    assert controller.phase != UOGControllerPhase.MODEL_DELEGATED


@pytest.mark.asyncio
async def test_model_done_completes_only_in_page_goal_then_resumes_navigation():
    resolver = FakeResolver(
        [
            goal("进入灯光页面", candidate("B"), order=1),
            goal(
                "在页内把大灯调节设置为关",
                goal_type="in_page_action",
                order=2,
                delegated_instruction="把大灯调节设置为关",
                anchor_goal_order=1,
            ),
            goal("返回主页", candidate("H"), order=3),
        ]
    )
    navigator = FakeNavigator(
        {
            ("A", "B"): path("A", "B", element_names=["灯光"]),
            ("B", "H"): path("B", "H", element_names=["主页"]),
            ("X", "H"): path("X", "H", element_names=["主页"]),
        }
    )
    controller = UOGTaskController(resolver, navigator)

    await controller.start("混合任务", "A")
    navigate_to_light = controller.next_action()
    await controller.report_action_result(True, navigate_to_light)
    await controller.observe_page("B")

    delegated = controller.next_action()
    assert delegated.action_type == "delegate"
    assert delegated.delegated_instruction == "把大灯调节设置为关"
    assert controller.delegate_anchor_page_id == "B"

    await controller.report_action_result(
        True, delegated, executed_action_type="uog_subgoal_complete"
    )

    assert not controller.is_complete
    assert controller.goal_index == 2
    assert controller.phase == UOGControllerPhase.WAITING_FOR_PAGE
    assert controller.should_run_pse_before_next_action

    # UOG must reacquire the real page only after model done, then plan the
    # remaining navigation goal from that observation.
    await controller.observe_page("X")
    return_home = controller.next_action()
    assert return_home.action_type == "click"
    assert return_home.expected_page_id == "H"
    assert return_home.source_page_id == "X"
    assert return_home.control_reason == "path_transition"

    await controller.report_action_result(True, return_home)
    await controller.observe_page("H")
    assert controller.is_complete


@pytest.mark.asyncio
async def test_in_page_goal_first_binds_initial_page():
    resolver = FakeResolver(
        [
            goal(
                "在页内打开蓝牙",
                goal_type="in_page_action",
                delegated_instruction="打开蓝牙",
            )
        ]
    )
    controller = UOGTaskController(resolver, FakeNavigator({}))

    await controller.start("在页内打开蓝牙", "BT")

    assert controller.next_action().action_type == "delegate"
    assert controller.delegate_anchor_page_id == "BT"


@pytest.mark.asyncio
async def test_successful_page_local_click_returns_control_to_uog():
    resolver = FakeResolver(
        [
            goal("进入灯光页面", candidate("B"), order=1),
            goal(
                "在页内关闭大灯调节",
                goal_type="in_page_action",
                order=2,
                delegated_instruction="关闭大灯调节",
                anchor_goal_order=1,
            ),
            goal("返回主页", candidate("H"), order=3),
        ]
    )
    navigator = FakeNavigator(
        {
            ("A", "B"): path("A", "B"),
            ("X", "H"): path("X", "H"),
        }
    )
    controller = UOGTaskController(resolver, navigator)
    await controller.start("混合任务", "A")
    first = controller.next_action()
    await controller.report_action_result(True, first)
    await controller.observe_page("B")
    delegated = controller.next_action()
    await controller.report_action_result(True, delegated, executed_action_type="click")

    assert controller.phase == UOGControllerPhase.WAITING_FOR_PAGE
    assert controller.goal_index == 2
    assert controller.should_run_pse_before_next_action

    await controller.observe_page("X")
    return_home = controller.next_action()
    assert return_home.action_type == "click"
    assert return_home.source_page_id == "X"
    assert return_home.expected_page_id == "H"


@pytest.mark.asyncio
async def test_delegate_failure_fails_current_uog_task():
    resolver = FakeResolver(
        [
            goal(
                "在页内打开蓝牙",
                goal_type="in_page_action",
                delegated_instruction="打开蓝牙",
            )
        ]
    )
    controller = UOGTaskController(resolver, FakeNavigator({}))
    await controller.start("在页内打开蓝牙", "BT")
    delegated = controller.next_action()

    await controller.report_action_result(
        True, delegated, executed_action_type="uog_subgoal_failed"
    )

    assert controller.is_failed
    assert "页内模型" in controller.failure_reason


@pytest.mark.asyncio
async def test_middle_parking_goal_resyncs_with_pse_before_next_navigation():
    resolver = FakeResolver(
        [
            goal(
                "向左自动泊出",
                candidate("P", match_source="parking_entry"),
                goal_type="assisted_parking",
                order=1,
                parking_operation="park_out",
                parking_direction="left",
                parking_entry_page_id="P",
            ),
            goal("打开能源管理", candidate("B"), order=2),
        ]
    )
    navigator = FakeNavigator(
        {
            ("A", "P"): path("A", "P"),
            ("X", "B"): path("X", "B"),
        }
    )
    controller = UOGTaskController(resolver, navigator)

    await controller.start("复合任务", "A")
    assert controller.phase == UOGControllerPhase.NAVIGATING_TO_PARKING_ENTRY
    navigate = controller.next_action()
    await controller.report_action_result(True, navigate)
    await controller.observe_page("P")

    open_parking = controller.next_action()
    assert open_parking.action_type == "open_parking_page"
    await controller.report_action_result(True, open_parking)
    controller.observe_parking_page(True, {"operation": "park_out"})

    run_parking = controller.next_action()
    assert run_parking.action_type == "run_assisted_parking"
    controller.report_parking_result(
        SimpleNamespace(
            success=True,
            reason="泊出完成",
            selected_space=None,
            actions=[{"action_type": "click"}],
            evidence={"samples": 3},
        )
    )
    assert controller.phase == UOGControllerPhase.POST_PARKING_SETTLE
    assert controller.goal_index == 1
    assert not controller.should_run_pse_before_next_action

    controller.post_parking_ready_at = 0.0
    settle = controller.next_action()
    assert settle.control_reason == "post_parking_settle"
    assert controller.phase == UOGControllerPhase.WAITING_FOR_POST_PARKING_PSE
    assert controller.should_run_pse_before_next_action

    await controller.observe_page("X")
    next_navigation = controller.next_action()
    assert next_navigation.action_type == "click"
    assert next_navigation.source_page_id == "X"
    assert next_navigation.expected_page_id == "B"
    assert controller.completed_goal_pages[1] == "X"


@pytest.mark.asyncio
async def test_parking_page_must_be_confirmed_within_three_observations():
    controller = UOGTaskController(
        FakeResolver(
            [
                goal(
                    "向左泊出",
                    candidate("P", match_source="parking_entry"),
                    goal_type="assisted_parking",
                    parking_operation="park_out",
                    parking_direction="left",
                    parking_entry_page_id="P",
                )
            ]
        ),
        FakeNavigator({}),
    )
    await controller.start("向左泊出", "P")
    opening = controller.next_action()
    await controller.report_action_result(True, opening)

    controller.observe_parking_page(False)
    controller.observe_parking_page(False)
    assert not controller.is_failed
    controller.observe_parking_page(False)

    assert controller.is_failed
    assert "连续3帧" in controller.failure_reason


@pytest.mark.asyncio
async def test_post_parking_unknown_page_fails_without_guessing():
    controller = UOGTaskController(
        FakeResolver(
            [
                goal(
                    "自动泊入",
                    candidate("P", match_source="parking_entry"),
                    goal_type="assisted_parking",
                    parking_operation="park_in",
                    parking_entry_page_id="P",
                ),
                goal("打开设置", candidate("S"), order=2),
            ]
        ),
        FakeNavigator({}),
        max_unknown_observations=2,
    )
    await controller.start("复合任务", "P")
    opening = controller.next_action()
    await controller.report_action_result(True, opening)
    controller.observe_parking_page(True)
    controller.next_action()
    controller.report_parking_result(
        SimpleNamespace(
            success=True,
            reason="泊入完成",
            selected_space=1,
            actions=[],
            evidence={},
        )
    )
    controller.post_parking_ready_at = 0.0
    controller.next_action()

    await controller.observe_page(None)
    await controller.observe_page(None)
    assert not controller.is_failed
    await controller.observe_page(None)

    assert controller.is_failed
    assert "泊车完成后PSE" in controller.failure_reason


class FakeWorker:
    def __init__(self, model_size="fake"):
        self.model_size = model_size
        self.calls = []
        self.decide_calls = []

    async def locate(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            action_type="click",
            args={"coordinate": [321, 654]},
            thought="找到目标",
            action_desc="click(start_box='(0.321,0.654)')",
            raw_response="Action: click(start_box='(0.321,0.654)')",
        )

    async def decide_next_action(self, **kwargs):
        self.decide_calls.append(kwargs)
        return SimpleNamespace(
            action_type="terminate",
            args={"status": "success"},
            thought="",
            action_desc="agent.done()",
            raw_response="Action: agent.done()",
        )


@pytest.mark.asyncio
async def test_manager_gives_worker_only_atomic_action_in_uog_mode():
    worker = FakeWorker()
    manager = AgentSManager(worker)
    manager.reset()

    info, action = await manager.predict(
        "打开能源管理后再做其他事情",
        {
            "screenshot": b"frame",
            "history": [{"step": 1, "description": "冗余历史"}],
            "context_text": "全局地图",
            "local_context": "局部地图",
            "uog_action": {
                "action_type": "click",
                "action_description": "点击能源管理",
                "args": {"element_name": "能源管理"},
                "source_page_id": "home",
                "expected_page_id": "ems",
                "goal_index": 0,
                "path_step": 0,
                "requires_worker": True,
                "control_reason": "path_transition",
            },
        },
    )

    assert info["uog_controlled"] is True
    assert action["action_type"] == "click"
    assert action["args"]["coordinate"] == [321, 654]
    assert worker.calls[0]["action_description"] == "点击能源管理"
    assert worker.calls[0]["history"] == []
    assert worker.calls[0]["context_text"] is None
    assert worker.calls[0]["local_context"] is None


@pytest.mark.asyncio
async def test_manager_delegates_target_page_task_to_worker_decision_path():
    worker = FakeWorker()
    manager = AgentSManager(worker)
    manager.reset()

    info, action = await manager.predict(
        "打开能源管理并打开能量流",
        {
            "screenshot": b"frame",
            "history": [{"step": 1, "description": "should not be forwarded"}],
            "context_text": "global context should not be forwarded",
            "local_context": "local context should not be forwarded",
            "uog_action": {
                "action_type": "delegate",
                "action_description": "打开能量流",
                "args": {
                    "delegated_instruction": "打开能量流",
                    "target_page_id": "uog_ems_cdm",
                },
                "source_page_id": "uog_ems_cdm",
                "target_page_id": "uog_ems_cdm",
                "goal_index": 1,
                "path_step": 0,
                "requires_worker": True,
                "control_reason": "target_page_model_handoff",
            },
        },
    )

    assert info["uog_controlled"] is True
    assert info["uog_model_delegated"] is True
    assert info["uog_control_reason"] == "uog_model_delegate_done"
    assert action["action_type"] == "uog_subgoal_complete"
    assert action["args"]["status"] == "success"
    assert worker.calls == []
    assert worker.decide_calls[0]["instruction"] == "打开能量流"
    assert worker.decide_calls[0]["history"] == []
    assert worker.decide_calls[0]["context_text"] is None
    assert worker.decide_calls[0]["local_context"] is None


@pytest.mark.asyncio
async def test_manager_maps_delegate_agent_fail_to_local_subgoal_failure():
    worker = FakeWorker()

    async def fail_next_action(**kwargs):
        return SimpleNamespace(
            action_type="terminate",
            args={"status": "failure"},
            thought="",
            action_desc="agent.fail()",
            raw_response="Action: agent.fail()",
        )

    worker.decide_next_action = fail_next_action
    manager = AgentSManager(worker)
    manager.reset()

    info, action = await manager.predict(
        "在页内打开蓝牙",
        {
            "screenshot": b"frame",
            "history": [],
            "uog_action": {
                "action_type": "delegate",
                "action_description": "打开蓝牙",
                "args": {
                    "delegated_instruction": "打开蓝牙",
                    "target_page_id": "uog_bluetooth",
                },
                "source_page_id": "uog_bluetooth",
                "target_page_id": "uog_bluetooth",
                "goal_index": 0,
                "path_step": 0,
                "requires_worker": True,
                "control_reason": "target_page_model_handoff",
            },
        },
    )

    assert info["uog_control_reason"] == "uog_model_delegate_failed"
    assert action["action_type"] == "uog_subgoal_failed"
    assert action["args"]["status"] == "failure"


@pytest.mark.asyncio
async def test_manager_without_uog_action_uses_normal_model_pipeline():
    worker = FakeWorker()
    manager = AgentSManager(worker)
    manager.reset()
    history = [{"step": 1, "description": "已执行一次点击"}]

    info, action = await manager.predict(
        "关闭插枪保温",
        {
            "screenshot": b"frame",
            "history": history,
            "context_text": None,
            "local_context": None,
        },
    )

    assert "uog_controlled" not in info
    assert action["action_type"] == "terminate"
    assert worker.calls == []
    assert worker.decide_calls[0]["instruction"] == "关闭插枪保温"
    assert worker.decide_calls[0]["history"] == history


@pytest.mark.asyncio
async def test_hybrid_manager_routes_navigation_delegate_and_no_plan_by_role():
    navigation_worker = FakeWorker("distilled_c")
    doubao_worker = FakeWorker("doubao")
    manager = AgentSManager(
        worker=navigation_worker,
        delegate_worker=doubao_worker,
        fallback_worker=doubao_worker,
        model_strategy="doubao-distilled-2b",
    )
    manager.reset()

    navigation_info, navigation_action = await manager.predict(
        "open settings",
        {
            "screenshot": b"frame",
            "history": [],
            "uog_action": {
                "action_type": "click",
                "action_description": "click settings",
                "args": {"element_name": "settings"},
                "requires_worker": True,
                "control_reason": "path_transition",
            },
        },
    )
    assert navigation_action["action_type"] == "click"
    assert navigation_info["active_model_role"] == "navigation"
    assert navigation_info["active_model_size"] == "distilled_c"
    assert len(navigation_worker.calls) == 1
    assert doubao_worker.calls == []
    assert doubao_worker.decide_calls == []

    delegate_info, delegate_action = await manager.predict(
        "in page turn off headlights",
        {
            "screenshot": b"frame",
            "history": [],
            "uog_action": {
                "action_type": "delegate",
                "action_description": "turn off headlights",
                "args": {
                    "delegated_instruction": "turn off headlights",
                    "target_page_id": "lighting",
                },
                "requires_worker": True,
                "control_reason": "target_page_model_handoff",
            },
        },
    )
    assert delegate_action["action_type"] == "uog_subgoal_complete"
    assert delegate_info["active_model_role"] == "in_page"
    assert delegate_info["active_model_size"] == "doubao"
    assert len(doubao_worker.decide_calls) == 1

    fallback_info, fallback_action = await manager.predict(
        "unknown navigation task",
        {"screenshot": b"frame", "history": []},
    )
    assert fallback_action["action_type"] == "terminate"
    assert fallback_info["active_model_role"] == "fallback"
    assert fallback_info["active_model_size"] == "doubao"
    assert len(doubao_worker.decide_calls) == 2


def test_hybrid_factory_creates_and_releases_both_workers():
    class FakeWorkerFactory:
        def __init__(self):
            self.workers = {}
            self.get_calls = []
            self.release_calls = []

        def get_worker(self, session_id, use_distilled=False, model_size=None):
            self.get_calls.append((session_id, use_distilled, model_size))
            worker = FakeWorker(model_size)
            self.workers[(session_id, model_size)] = worker
            return worker

        def release_worker(self, session_id, use_distilled=False, model_size=None):
            self.release_calls.append((session_id, use_distilled, model_size))

    worker_factory = FakeWorkerFactory()
    manager_factory = AgentSManagerFactory(
        worker_factory=worker_factory,
        model_size="doubao-distilled-2b",
    )

    manager = manager_factory.get_manager("hybrid-session")

    assert manager.model_strategy == "doubao-distilled-2b"
    assert manager.worker.model_size == "distilled_c"
    assert manager.delegate_worker.model_size == "doubao"
    assert manager.fallback_worker is manager.delegate_worker
    assert {call[2] for call in worker_factory.get_calls} == {
        "distilled_c",
        "doubao",
    }

    manager_factory.release_manager("hybrid-session")

    assert {call[2] for call in worker_factory.release_calls} == {
        "distilled_c",
        "doubao",
    }


def test_quantized_hybrid_factory_routes_navigation_and_delegate_workers():
    class FakeWorkerFactory:
        def __init__(self):
            self.get_calls = []
            self.release_calls = []

        def get_worker(self, session_id, use_distilled=False, model_size=None):
            self.get_calls.append((session_id, use_distilled, model_size))
            return FakeWorker(model_size)

        def release_worker(self, session_id, use_distilled=False, model_size=None):
            self.release_calls.append((session_id, use_distilled, model_size))

    worker_factory = FakeWorkerFactory()
    manager_factory = AgentSManagerFactory(
        worker_factory=worker_factory,
        model_size="quantized-distilled-2b",
    )

    manager = manager_factory.get_manager("quantized-hybrid-session")

    assert manager.model_strategy == "quantized-distilled-2b"
    assert manager.worker.model_size == "distilled_c"
    assert manager.delegate_worker.model_size == "quantized"
    assert manager.fallback_worker is manager.delegate_worker
    assert {call[2] for call in worker_factory.get_calls} == {
        "distilled_c",
        "quantized",
    }

    manager_factory.release_manager("quantized-hybrid-session")

    assert {call[2] for call in worker_factory.release_calls} == {
        "distilled_c",
        "quantized",
    }
