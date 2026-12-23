"""Unit tests for RobotLockManager"""
import pytest
import asyncio
from datetime import datetime, timedelta
from unittest.mock import Mock, AsyncMock, patch
from managers.robot_lock_manager import RobotLockManager
from managers.connection_manager import ConnectionManager


@pytest.fixture
def mock_connection_manager():
    """Mock connection manager"""
    manager = Mock(spec=ConnectionManager)
    manager.broadcast = AsyncMock()
    return manager


@pytest.fixture
def lock_manager(mock_connection_manager):
    """Create lock manager instance"""
    return RobotLockManager(mock_connection_manager)


@pytest.mark.asyncio
async def test_acquire_lock_success(lock_manager):
    """Test successful lock acquisition"""
    task_type = "pressure_test"
    task_info = {"task_id": "test_123", "test_name": "test_pressure"}

    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        # Mock database session
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        result = await lock_manager.acquire_lock(task_type, task_info)

        # Verify lock was acquired
        assert result is True
        assert lock_manager.is_locked() is True

        # Verify database operations
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

        # Verify broadcast was called
        lock_manager.connection_manager.broadcast.assert_called_once()
        call_args = lock_manager.connection_manager.broadcast.call_args[0][0]
        assert "robot_lock_acquired" in call_args


@pytest.mark.asyncio
async def test_acquire_lock_already_locked(lock_manager):
    """Test acquiring lock when already locked"""
    task_type = "pressure_test"
    task_info = {"task_id": "test_123"}

    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        # First acquisition should succeed
        result1 = await lock_manager.acquire_lock(task_type, task_info)
        assert result1 is True

        # Second acquisition should fail
        result2 = await lock_manager.acquire_lock("other_task", {"task_id": "test_456"})
        assert result2 is False

        # Verify only one database commit
        assert mock_db.commit.call_count == 1


@pytest.mark.asyncio
async def test_release_lock_success(lock_manager):
    """Test successful lock release"""
    task_type = "pressure_test"
    task_info = {"task_id": "test_123"}

    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        # Acquire lock first
        await lock_manager.acquire_lock(task_type, task_info)
        assert lock_manager.is_locked() is True

        # Release lock
        result = await lock_manager.release_lock("test_123")

        # Verify release was successful
        assert result is True
        assert lock_manager.is_locked() is False

        # Verify database delete was called
        mock_db.execute.assert_called_once()
        # commit is called twice: once for acquire, once for release
        assert mock_db.commit.call_count == 2

        # Verify broadcast was called
        lock_manager.connection_manager.broadcast.assert_called()
        final_call = lock_manager.connection_manager.broadcast.call_args[0][0]
        assert "robot_lock_released" in final_call


@pytest.mark.asyncio
async def test_release_lock_wrong_holder(lock_manager):
    """Test releasing lock by wrong task fails"""
    task_type = "pressure_test"
    task_info = {"task_id": "test_123"}

    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        # Acquire lock
        await lock_manager.acquire_lock(task_type, task_info)

        # Try to release with wrong task_id
        result = await lock_manager.release_lock("wrong_task_id")

        # Verify release failed
        assert result is False
        assert lock_manager.is_locked() is True

        # Verify no database delete operation
        assert mock_db.execute.call_count == 0


@pytest.mark.asyncio
async def test_release_lock_no_lock_exists(lock_manager):
    """Test releasing lock when no lock exists"""
    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        # Try to release without acquiring
        result = await lock_manager.release_lock("test_123")

        # Verify release failed
        assert result is False

        # Verify no database operations
        mock_db.execute.assert_not_called()
        mock_db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_get_lock_status(lock_manager):
    """Test getting lock status"""
    # Test when no lock exists
    status = lock_manager.get_lock_status()
    assert status["locked"] is False
    assert status["lock_holder"] is None
    assert status["lock_type"] is None

    # Test when lock exists
    with patch('managers.robot_lock_manager.get_db') as mock_get_db:
        mock_db = AsyncMock()
        mock_get_db.return_value.__aenter__.return_value = mock_db

        await lock_manager.acquire_lock(
            "pressure_test",
            {"task_id": "test_123", "test_name": "test_pressure"}
        )

        status = lock_manager.get_lock_status()
        assert status["locked"] is True
        assert status["lock_holder"] == "test_123"
        assert status["lock_type"] == "pressure_test"
        assert status["task_info"]["test_name"] == "test_pressure"
        assert "lock_acquired_at" in status
