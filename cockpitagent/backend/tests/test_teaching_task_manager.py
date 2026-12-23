"""Tests for TeachingTaskManager.execute_task() saving last_execution_task_id

This test verifies that when execute_task() is called, it saves the pressure test
task ID to the teaching task's last_execution_task_id field.
"""
import json
import pytest
import uuid
from sqlalchemy import select

from database.base import get_db
from database.models.teaching_task import TeachingTask
from managers.teaching_task_manager import TeachingTaskManager
from managers.teaching_manager import TeachingManager
from managers.pressure_test_manager import PressureTestManager
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager


@pytest.mark.asyncio
async def test_execute_task_saves_last_execution_task_id():
    """Test that execute_task saves the pressure test task ID to teaching task"""
    # Create manager instances
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    teaching_manager = TeachingManager()
    pressure_test_manager = PressureTestManager(
        connection_manager=connection_manager,
        operation_manager=operation_manager
    )

    teaching_task_manager = TeachingTaskManager(
        teaching_manager=teaching_manager,
        pressure_test_manager=pressure_test_manager,
    )

    async with get_db() as db:
        # Create a teaching task with steps
        task_id = str(uuid.uuid4())
        teaching_task = TeachingTask(
            id=task_id,
            name="Test Task",
            description="Test task for execution",
            initial_screen_state=None,
            steps=json.dumps([
                {
                    "step_type": "click",
                    "timestamp": 1000,
                    "coordinates": {
                        "x": 100,
                        "y": 200,
                        "description": "Test click"
                    }
                }
            ]),
            total_steps=1
        )
        db.add(teaching_task)
        await db.commit()
        await db.refresh(teaching_task)

        try:
            # Execute the teaching task
            loop_count = 2
            verification_strategy = "per_operation"

            execution_task_id = await teaching_task_manager.execute_task(
                task_id,
                loop_count,
                verification_strategy
            )

            # Verify execution task ID is returned
            assert execution_task_id is not None, "execute_task should return a task ID"
            assert execution_task_id.startswith("pressure_test_"), \
                f"Task ID should start with 'pressure_test_', got: {execution_task_id}"

            # Verify the teaching task's last_execution_task_id is updated
            # Need to refresh from database
            await db.refresh(teaching_task)
            assert teaching_task.last_execution_task_id == execution_task_id, \
                f"last_execution_task_id should be {execution_task_id}, " \
                f"but got {teaching_task.last_execution_task_id}"

            # Also verify by querying from database
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            updated_task = result.scalar_one_or_none()
            assert updated_task is not None, "Task should exist in database"
            assert updated_task.last_execution_task_id == execution_task_id, \
                "last_execution_task_id should persist in database"

        finally:
            # Clean up
            await db.delete(teaching_task)
            await db.commit()


@pytest.mark.asyncio
async def test_get_execution_status_returns_pressure_test_status():
    """Test that get_execution_status returns correct execution status"""
    # Create manager instances
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    teaching_manager = TeachingManager()
    pressure_test_manager = PressureTestManager(
        connection_manager=connection_manager,
        operation_manager=operation_manager
    )

    teaching_task_manager = TeachingTaskManager(
        teaching_manager=teaching_manager,
        pressure_test_manager=pressure_test_manager,
    )

    async with get_db() as db:
        # Create a teaching task
        task_id = str(uuid.uuid4())
        teaching_task = TeachingTask(
            id=task_id,
            name="Test Task",
            description="Test task for execution status",
            initial_screen_state=None,
            steps=json.dumps([
                {
                    "step_type": "click",
                    "timestamp": 1000,
                    "coordinates": {
                        "x": 100,
                        "y": 200,
                        "description": "Test click"
                    }
                }
            ]),
            total_steps=1
        )
        db.add(teaching_task)
        await db.commit()
        await db.refresh(teaching_task)

        try:
            # Execute the task to set last_execution_task_id
            execution_task_id = await teaching_task_manager.execute_task(
                teaching_task.id,
                loop_count=2,
                verification_strategy="per_operation"
            )

            # Get execution status
            status = await teaching_task_manager.get_execution_status(teaching_task.id)

            # Verify status structure
            assert status is not None, "get_execution_status should return status"
            assert status["task_id"] == execution_task_id, \
                f"task_id should be {execution_task_id}, got {status['task_id']}"
            assert status["status"] in ["pending", "running", "completed", "failed"], \
                f"status should be valid, got {status['status']}"
            assert "current_loop" in status, "status should contain current_loop"
            assert "total_loops" in status, "status should contain total_loops"
            assert "current_step" in status, "status should contain current_step"
            assert "total_steps" in status, "status should contain total_steps"
            assert status["total_loops"] == 2, f"total_loops should be 2, got {status['total_loops']}"
            assert status["total_steps"] == 1, f"total_steps should be 1, got {status['total_steps']}"

        finally:
            # Clean up
            await db.delete(teaching_task)
            await db.commit()


@pytest.mark.asyncio
async def test_get_execution_status_returns_none_when_no_execution():
    """Test that get_execution_status returns None when task has never been executed"""
    # Create manager instances
    connection_manager = ConnectionManager()
    operation_manager = OperationManager()
    teaching_manager = TeachingManager()
    pressure_test_manager = PressureTestManager(
        connection_manager=connection_manager,
        operation_manager=operation_manager
    )

    teaching_task_manager = TeachingTaskManager(
        teaching_manager=teaching_manager,
        pressure_test_manager=pressure_test_manager,
    )

    async with get_db() as db:
        # Create a teaching task
        task_id = str(uuid.uuid4())
        teaching_task = TeachingTask(
            id=task_id,
            name="Test Task",
            description="Test task for no execution",
            initial_screen_state=None,
            steps=json.dumps([]),
            total_steps=0
        )
        db.add(teaching_task)
        await db.commit()
        await db.refresh(teaching_task)

        try:
            # Get execution status without executing
            status = await teaching_task_manager.get_execution_status(teaching_task.id)

            # Should return None when no execution exists
            assert status is None, f"get_execution_status should return None, got {status}"

        finally:
            # Clean up
            await db.delete(teaching_task)
            await db.commit()
