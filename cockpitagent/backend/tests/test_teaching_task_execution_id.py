"""Tests for TeachingTask.last_execution_task_id field

This test verifies that the TeachingTask model has the last_execution_task_id field
which stores the ID of the most recent pressure test task executed from this teaching task.
"""
import pytest
import uuid
from sqlalchemy import select

from database.base import get_db
from database.models.teaching_task import TeachingTask


@pytest.mark.asyncio
async def test_teaching_task_has_last_execution_task_id():
    """Test that TeachingTask model has last_execution_task_id field"""
    async with get_db() as db:
        # Create a teaching task
        task_id = str(uuid.uuid4())
        task = TeachingTask(
            id=task_id,
            name="Test Task",
            description="Test description",
            initial_screen_state=None,
            steps="[]",
            total_steps=0,
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)

        try:
            # Verify last_execution_task_id field exists and is None by default
            assert hasattr(task, 'last_execution_task_id'), \
                "TeachingTask should have last_execution_task_id attribute"
            assert task.last_execution_task_id is None, \
                "last_execution_task_id should be None by default"
        finally:
            # Clean up
            await db.delete(task)
            await db.commit()


@pytest.mark.asyncio
async def test_teaching_task_can_update_last_execution_task_id():
    """Test that last_execution_task_id can be updated"""
    async with get_db() as db:
        # Create a teaching task
        task_id = str(uuid.uuid4())
        task = TeachingTask(
            id=task_id,
            name="Test Task",
            description="Test description",
            initial_screen_state=None,
            steps="[]",
            total_steps=0,
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)

        try:
            # Update last_execution_task_id
            task.last_execution_task_id = "pressure_test_123"
            await db.commit()
            await db.refresh(task)

            # Verify the value was updated
            assert task.last_execution_task_id == "pressure_test_123", \
                "last_execution_task_id should be updated to pressure_test_123"

            # Retrieve from database and verify persistence
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            retrieved_task = result.scalar_one_or_none()

            assert retrieved_task is not None, "Task should exist in database"
            assert retrieved_task.last_execution_task_id == "pressure_test_123", \
                "last_execution_task_id should persist in database"
        finally:
            # Clean up
            await db.delete(task)
            await db.commit()
