"""Tests for Teaching Task API endpoints

This test verifies that the teaching task API endpoint for execution status works correctly.
"""
import json
import pytest
import uuid
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from database.base import get_db
from database.models.teaching_task import TeachingTask
from managers.teaching_task_manager import TeachingTaskManager
from managers.teaching_manager import TeachingManager
from managers.pressure_test_manager import PressureTestManager
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager


@pytest.mark.asyncio
async def test_get_execution_status_endpoint():
    """Test GET /api/teaching/tasks/{task_id}/execution endpoint"""
    # Import app here to avoid initialization issues
    from main import app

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

    # Inject manager into router
    from routers.teaching_task import set_manager
    set_manager(teaching_task_manager)

    async with get_db() as db:
        # Create a teaching task with steps
        task_id = str(uuid.uuid4())
        task = TeachingTask(
            id=task_id,
            name="Test Task for Status",
            description="Test task for execution status API",
            initial_screen_state=None,
            steps=json.dumps([{"step_type": "click", "timestamp": 1000, "coordinates": {"x": 100, "y": 200}}]),
            total_steps=1,
            last_execution_task_id=None
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)

        try:
            # Execute the task to create a pressure test
            execution_task_id = await teaching_task_manager.execute_task(
                task_id,
                loop_count=2,
                verification_strategy="per_operation"
            )

            # Now test the API endpoint using AsyncClient
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get(f"/api/teaching/tasks/{task_id}/execution")

                # Verify response structure
                assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
                data = response.json()
                assert data["success"] is True
                assert "data" in data
                assert data["data"]["task_id"] == execution_task_id
                assert "status" in data["data"]
                assert "current_loop" in data["data"]
                assert "total_loops" in data["data"]
                assert "current_step" in data["data"]
                assert "total_steps" in data["data"]
                assert data["data"]["total_loops"] == 2
                assert data["data"]["total_steps"] == 1

        finally:
            # Clean up
            await db.delete(task)
            await db.commit()


@pytest.mark.asyncio
async def test_get_execution_status_returns_404_when_no_execution():
    """Test endpoint returns 404 when task has no execution"""
    from main import app

    # Create manager instances and inject into router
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

    from routers.teaching_task import set_manager
    set_manager(teaching_task_manager)

    async with get_db() as db:
        # Create teaching task without execution
        task_id = str(uuid.uuid4())
        task = TeachingTask(
            id=task_id,
            name="Test Task No Execution",
            description="Test task with no execution",
            initial_screen_state=None,
            steps=json.dumps([]),
            total_steps=0,
            last_execution_task_id=None
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)

        try:
            # Request execution status
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get(f"/api/teaching/tasks/{task_id}/execution")

                # Should return 404
                assert response.status_code == 404, f"Expected 404, got {response.status_code}: {response.text}"

        finally:
            # Clean up
            await db.delete(task)
            await db.commit()


@pytest.mark.asyncio
async def test_get_execution_status_returns_404_for_nonexistent_task():
    """Test endpoint returns 404 when task doesn't exist"""
    from main import app

    # Create manager instances and inject into router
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

    from routers.teaching_task import set_manager
    set_manager(teaching_task_manager)

    # Use a non-existent task ID
    fake_task_id = str(uuid.uuid4())

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/api/teaching/tasks/{fake_task_id}/execution")

        # Should return 404
        assert response.status_code == 404, f"Expected 404, got {response.status_code}: {response.text}"
