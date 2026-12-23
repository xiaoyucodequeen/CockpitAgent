import sys
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.target_resolver import GoalType, TargetResolver
from database.base import Base
from database.models.knowledge import KnowledgeElement, KnowledgePage, KnowledgeTransition


@pytest_asyncio.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(
        engine, expire_on_commit=False, autocommit=False, autoflush=False
    )
    yield factory
    await engine.dispose()


def _resolver(async_db):
    return TargetResolver(
        async_db,
        device_id="default",
        model_base_url="http://unused.local",
        model_id="unused",
        model_api_key="unused",
    )


@pytest.mark.asyncio
async def test_element_match_prefers_transition_target_page(async_db):
    async with async_db() as db:
        db.add_all([
            KnowledgePage(device_id="default", page_id="uog_app_list1", page_name="应用列表"),
            KnowledgePage(device_id="default", page_id="uog_e_manual", page_name="电子手册"),
            KnowledgePage(device_id="default", page_id="uog_home_day", page_name="主页"),
            KnowledgePage(device_id="default", page_id="uog_ems_cdm", page_name="能源管理"),
        ])
        db.add_all([
            KnowledgeElement(
                device_id="default",
                element_id="uog_app_list1_e18",
                page_id="uog_app_list1",
                type="icon",
                display_text="能源管理",
            ),
            KnowledgeElement(
                device_id="default",
                element_id="uog_e_manual_e1",
                page_id="uog_e_manual",
                type="link",
                display_text="能源管理",
            ),
            KnowledgeElement(
                device_id="default",
                element_id="uog_home_day_e5",
                page_id="uog_home_day",
                type="card",
                display_text="能源管理",
            ),
        ])
        db.add_all([
            KnowledgeTransition(
                device_id="default",
                transition_id="uog_app_list1_e18_能源管理_click",
                source_page_id="uog_app_list1",
                trigger_element_id="uog_app_list1_e18",
                action="click",
                target_page_id="uog_ems_cdm",
            ),
            KnowledgeTransition(
                device_id="default",
                transition_id="uog_home_day_e5_能源管理_click",
                source_page_id="uog_home_day",
                trigger_element_id="uog_home_day_e5",
                action="click",
                target_page_id="uog_ems_cdm",
            ),
        ])
        await db.commit()

    result = await _resolver(async_db).resolve(
        "点击能源管理", current_page_id="uog_home_day", top_k=3
    )

    candidates = result.sub_goals[0].candidates
    assert candidates[0].page_id == "uog_ems_cdm"
    assert candidates[0].match_source == "element_transition"
    assert candidates[0].target_element == "能源管理"
    assert candidates[0].matched_source_page in {"uog_app_list1", "uog_home_day"}
    assert candidates[0].matched_element_id in {"uog_app_list1_e18", "uog_home_day_e5"}
    assert candidates[0].transition_action == "click"
    assert "uog_app_list1" not in [c.page_id for c in candidates]


@pytest.mark.asyncio
async def test_navigation_element_without_transition_does_not_fake_target_page(async_db):
    async with async_db() as db:
        db.add(KnowledgePage(device_id="default", page_id="uog_e_manual", page_name="电子手册"))
        db.add(KnowledgeElement(
            device_id="default",
            element_id="uog_e_manual_e1",
            page_id="uog_e_manual",
            type="link",
            display_text="能源管理",
        ))
        await db.commit()

    result = await _resolver(async_db).resolve("点击能源管理", top_k=3)

    assert result.sub_goals[0].goal_type == GoalType.NAVIGATE
    assert result.sub_goals[0].candidates == []


def test_decompose_mixed_connectors_and_explicit_in_page_action(async_db):
    resolver = _resolver(async_db)

    goals = resolver._decompose_goals(
        "进入车辆设置页面，进入灯光页面，在页内把大灯调节设置为关，然后返回主页"
    )


def _parking_resolver(async_db):
    return TargetResolver(
        async_db,
        device_id="default",
        model_base_url="http://unused.local",
        model_id="unused",
        model_api_key="unused",
        enable_assisted_parking=True,
        parking_entry_page_id="uog_app_list1",
    )

    assert [goal["goal"] for goal in goals] == [
        "进入车辆设置页面",
        "进入灯光页面",
        "在页内把大灯调节设置为关",
        "返回主页",
    ]
    assert [goal["goal_type"] for goal in goals] == [
        GoalType.NAVIGATE.value,
        GoalType.NAVIGATE.value,
        GoalType.IN_PAGE_ACTION.value,
        GoalType.NAVIGATE.value,
    ]
    assert goals[2]["delegated_instruction"] == "把大灯调节设置为关"
    assert goals[2]["anchor_goal_order"] == 2


def test_connector_words_inside_feature_names_are_not_split(async_db):
    resolver = _resolver(async_db)

    assert len(resolver._decompose_goals("打开并线辅助")) == 1
    assert len(resolver._decompose_goals("打开再生制动")) == 1
    assert [
        goal["goal_type"]
        for goal in resolver._decompose_goals("进入蓝牙页面并在页内打开蓝牙")
    ] == [GoalType.NAVIGATE.value, GoalType.IN_PAGE_ACTION.value]


@pytest.mark.asyncio
async def test_in_page_goal_skips_page_matching_and_llm(async_db):
    resolver = _resolver(async_db)

    result = await resolver.resolve(
        "在页内打开蓝牙", current_page_id="uog_bluetooth", top_k=3
    )

    goal = result.sub_goals[0]
    assert goal.goal_type == GoalType.IN_PAGE_ACTION
    assert goal.delegated_instruction == "打开蓝牙"
    assert goal.anchor_goal_order is None
    assert goal.candidates == []
    assert result.used_llm is False


@pytest.mark.asyncio
async def test_action_verb_is_removed_before_matching_transition_element(async_db):
    async with async_db() as db:
        db.add_all([
            KnowledgePage(
                device_id="default",
                page_id="uog_home_day",
                page_name="主页",
            ),
            KnowledgePage(
                device_id="default",
                page_id="uog_setting_vehicle",
                page_name="车辆设置",
            ),
            KnowledgePage(
                device_id="default",
                page_id="uog_map",
                page_name="地图",
            ),
        ])
        db.add_all([
            KnowledgeElement(
                device_id="default",
                element_id="home_vehicle_settings",
                page_id="uog_home_day",
                type="icon",
                display_text="车辆设置",
            ),
            KnowledgeElement(
                device_id="default",
                element_id="map_settings",
                page_id="uog_map",
                type="icon",
                display_text="设置",
            ),
        ])
        db.add(
            KnowledgeTransition(
                device_id="default",
                transition_id="home_vehicle_settings_click",
                source_page_id="uog_home_day",
                trigger_element_id="home_vehicle_settings",
                action="click",
                target_page_id="uog_setting_vehicle",
            )
        )
        await db.commit()

    result = await _resolver(async_db).resolve(
        "点击设置",
        current_page_id="uog_home_day",
        top_k=3,
    )

    assert result.sub_goals[0].candidates[0].page_id == "uog_setting_vehicle"
    assert result.sub_goals[0].candidates[0].match_source == "element_transition"


@pytest.mark.asyncio
async def test_parking_clause_becomes_typed_goal_without_page_matching(async_db):
    result = await _parking_resolver(async_db).resolve("向左自动泊出")

    assert result.validation_error is None
    assert len(result.sub_goals) == 1
    goal = result.sub_goals[0]
    assert goal.goal_type == GoalType.ASSISTED_PARKING
    assert goal.parking_operation == "park_out"
    assert goal.parking_direction == "left"
    assert goal.candidates[0].page_id == "uog_app_list1"
    assert goal.candidates[0].match_source == "parking_entry"


@pytest.mark.asyncio
async def test_parking_can_be_middle_goal_and_anchors_following_page_local(async_db):
    result = await _parking_resolver(async_db).resolve(
        "打开能源管理，然后向前泊出，然后在页内打开蓝牙"
    )

    assert result.validation_error is None
    assert [goal.goal_type for goal in result.sub_goals] == [
        GoalType.NAVIGATE,
        GoalType.ASSISTED_PARKING,
        GoalType.IN_PAGE_ACTION,
    ]
    assert result.sub_goals[2].anchor_goal_order == 2


@pytest.mark.asyncio
async def test_multiple_parking_goals_are_rejected_before_execution(async_db):
    result = await _parking_resolver(async_db).resolve(
        "向左泊出，然后向右泊出"
    )

    assert result.validation_error == "一个任务最多只能包含一个辅助泊车子目标"


@pytest.mark.asyncio
async def test_parking_annotations_validate_but_do_not_create_goal(async_db):
    resolver = _parking_resolver(async_db)
    conflict = await resolver.resolve(
        "向左泊出",
        parking_operation="park_out",
        parking_direction="right",
    )
    absent = await resolver.resolve(
        "打开能源管理",
        parking_operation="park_out",
        parking_direction="left",
    )

    assert conflict.validation_error == "任务文本与 parking_direction 参数冲突"
    assert "没有明确的泊车动作" in absent.validation_error


def test_parking_classification_is_disabled_by_default(async_db):
    goals = _resolver(async_db)._decompose_goals("向左自动泊出")

    assert len(goals) == 1
    assert goals[0]["goal_type"] == GoalType.NAVIGATE.value
