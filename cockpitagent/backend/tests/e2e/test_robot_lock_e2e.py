"""End-to-end tests for robot lock system"""
import pytest
import asyncio
from managers.robot_lock_manager import RobotLockManager
from managers.pressure_test_manager import PressureTestManager
from managers.random_test_manager import RandomTestManager
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager


@pytest.mark.asyncio
async def test_pressure_blocks_random():
    """Test that pressure test blocks random test"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    pressure_manager = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    random_manager = RandomTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )

    # Start pressure test
    teaching_content = {"steps": [{"type": "click", "coordinates": {"x": 100, "y": 100}}]}
    pressure_task_id = await pressure_manager.start_task(
        session_id="test",
        loop_count=2,
        verification_strategy="none",
        teaching_content=teaching_content
    )

    # Try to start random test - should fail
    with pytest.raises(ValueError, match="无法启动任务"):
        await random_manager.start_task(
            mode="steps",
            duration=None,
            steps=10,
            black_screen_check_interval=5
        )

    # Cleanup
    await pressure_manager.cancel_task(pressure_task_id)
    await asyncio.sleep(0.5)

    # Now random test should succeed
    random_task_id = await random_manager.start_task(
        mode="steps",
        duration=None,
        steps=10,
        black_screen_check_interval=5
    )

    assert random_task_id is not None
    await random_manager.cancel_task(random_task_id)


@pytest.mark.asyncio
async def test_random_blocks_pressure():
    """Test that random test blocks pressure test"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    pressure_manager = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    random_manager = RandomTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )

    # Start random test
    random_task_id = await random_manager.start_task(
        mode="steps",
        duration=None,
        steps=10,
        black_screen_check_interval=5
    )

    # Try to start pressure test - should fail
    teaching_content = {"steps": [{"type": "click", "coordinates": {"x": 100, "y": 100}}]}

    with pytest.raises(ValueError, match="无法启动任务.*随机测试"):
        await pressure_manager.start_task(
            session_id="test",
            loop_count=2,
            verification_strategy="none",
            teaching_content=teaching_content
        )

    # Cleanup
    await random_manager.cancel_task(random_task_id)


@pytest.mark.asyncio
async def test_concurrent_pressure_tests():
    """Test that concurrent pressure tests are blocked"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    pressure_manager1 = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    pressure_manager2 = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )

    # Start first pressure test
    teaching_content1 = {"steps": [{"type": "click", "coordinates": {"x": 100, "y": 100}}]}
    task_id1 = await pressure_manager1.start_task(
        session_id="test1",
        loop_count=2,
        verification_strategy="none",
        teaching_content=teaching_content1
    )

    # Try to start second pressure test - should fail
    teaching_content2 = {"steps": [{"type": "click", "coordinates": {"x": 200, "y": 200}}]}
    with pytest.raises(ValueError, match="无法启动任务"):
        await pressure_manager2.start_task(
            session_id="test2",
            loop_count=3,
            verification_strategy="none",
            teaching_content=teaching_content2
        )

    # Cleanup
    await pressure_manager1.cancel_task(task_id1)


@pytest.mark.asyncio
async def test_concurrent_random_tests():
    """Test that concurrent random tests are blocked"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    random_manager1 = RandomTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    random_manager2 = RandomTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )

    # Start first random test
    task_id1 = await random_manager1.start_task(
        mode="steps",
        duration=None,
        steps=10,
        black_screen_check_interval=5
    )

    # Try to start second random test - should fail
    with pytest.raises(ValueError, match="无法启动任务"):
        await random_manager2.start_task(
            mode="steps",
            duration=None,
            steps=15,
            black_screen_check_interval=5
        )

    # Cleanup
    await random_manager1.cancel_task(task_id1)


@pytest.mark.asyncio
async def test_lock_release_and_reacquire():
    """Test that lock is properly released and can be reacquired"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    pressure_manager = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    random_manager = RandomTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )

    # Start and complete pressure test
    teaching_content = {"steps": [{"type": "click", "coordinates": {"x": 100, "y": 100}}]}
    pressure_task_id = await pressure_manager.start_task(
        session_id="test",
        loop_count=1,
        verification_strategy="none",
        teaching_content=teaching_content
    )

    # Cancel task to release lock
    await pressure_manager.cancel_task(pressure_task_id)

    # Give time for lock release
    await asyncio.sleep(0.5)

    # Now random test should succeed
    random_task_id = await random_manager.start_task(
        mode="steps",
        duration=None,
        steps=5,
        black_screen_check_interval=5
    )

    assert random_task_id is not None
    await random_manager.cancel_task(random_task_id)


@pytest.mark.asyncio
async def test_lock_status_tracking():
    """Test lock status tracking"""
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    robot_lock_manager = RobotLockManager(connection_manager)

    # Initially not locked
    status = robot_lock_manager.get_lock_status()
    assert status["locked"] is False
    assert status["lock_holder"] is None

    # Start pressure test
    pressure_manager = PressureTestManager(
        connection_manager, operation_manager, robot_lock_manager
    )
    teaching_content = {"steps": [{"type": "click", "coordinates": {"x": 100, "y": 100}}]}
    pressure_task_id = await pressure_manager.start_task(
        session_id="test",
        loop_count=1,
        verification_strategy="none",
        teaching_content=teaching_content
    )

    # Check lock status
    status = robot_lock_manager.get_lock_status()
    assert status["locked"] is True
    assert status["lock_type"] == "pressure_test"
    assert status["lock_holder"] == pressure_task_id

    # Cleanup
    await pressure_manager.cancel_task(pressure_task_id)
