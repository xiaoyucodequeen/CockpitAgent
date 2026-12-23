"""Robot resource lock manager for mutual exclusion of robot operations"""
import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict
from sqlalchemy import delete
from managers.connection_manager import ConnectionManager
from database import get_db
from database.models.robot_lock import RobotLock

logger = logging.getLogger(__name__)


class RobotLockManager:
    """Manages global robot resource lock to prevent concurrent robot usage"""

    LOCK_TIMEOUT_MINUTES = 5  # Auto-release locks older than this

    def __init__(self, connection_manager: ConnectionManager):
        self.connection_manager = connection_manager
        self._lock = asyncio.Lock()  # In-memory lock for thread safety
        self._current_lock: Optional[Dict] = None

    async def acquire_lock(
        self,
        task_type: str,
        task_info: dict
    ) -> bool:
        """Attempt to acquire the robot lock"""
        async with self._lock:
            # Check if already locked
            if self._current_lock:
                logger.info(f"Robot already locked by {self._current_lock['lock_holder']}")
                return False

            # Create lock state
            lock_holder = task_info.get("task_id", f"unknown_{datetime.now().timestamp()}")
            now = datetime.now()
            expires_at = now + timedelta(minutes=self.LOCK_TIMEOUT_MINUTES)

            lock_state = {
                "locked": True,
                "lock_holder": lock_holder,
                "lock_type": task_type,
                "lock_acquired_at": now,
                "task_info": task_info
            }

            # Persist to database
            try:
                async with get_db() as db:
                    db_lock = RobotLock(
                        lock_holder=lock_holder,
                        lock_type=task_type,
                        task_info=task_info,
                        acquired_at=now,
                        expires_at=expires_at
                    )
                    db.add(db_lock)
                    await db.commit()

                self._current_lock = lock_state

                # Broadcast lock acquired
                await self._broadcast_lock_state(lock_state)

                logger.info(f"Robot lock acquired by {lock_holder} ({task_type})")
                return True

            except Exception as e:
                logger.error(f"Failed to persist robot lock: {e}")
                return False

    async def release_lock(self, task_id: str) -> bool:
        """Release the robot lock"""
        async with self._lock:
            if not self._current_lock:
                logger.warning("Attempted to release lock but no lock exists")
                return False

            if self._current_lock.get("lock_holder") != task_id:
                logger.warning(
                    f"Attempted to release lock by {task_id} "
                    f"but held by {self._current_lock.get('lock_holder')}"
                )
                return False

            lock_holder = self._current_lock["lock_holder"]

            # Remove from database
            try:
                async with get_db() as db:
                    await db.execute(
                        delete(RobotLock).where(RobotLock.lock_holder == lock_holder)
                    )
                    await db.commit()

                # Clear in-memory state
                self._current_lock = None

                # Broadcast lock released
                await self._broadcast_lock_state({"locked": False, "lock_holder": None})

                logger.info(f"Robot lock released by {lock_holder}")
                return True

            except Exception as e:
                logger.error(f"Failed to release robot lock: {e}")
                return False

    def get_lock_status(self) -> dict:
        """Get current lock status"""
        if not self._current_lock:
            return {
                "locked": False,
                "lock_holder": None,
                "lock_type": None,
                "lock_acquired_at": None,
                "task_info": None
            }

        return {
            "locked": True,
            "lock_holder": self._current_lock["lock_holder"],
            "lock_type": self._current_lock["lock_type"],
            "lock_acquired_at": self._current_lock["lock_acquired_at"].isoformat(),
            "task_info": self._current_lock["task_info"]
        }

    def is_locked(self) -> bool:
        """Quick check if robot is currently locked"""
        return self._current_lock is not None

    async def _broadcast_lock_state(self, state: dict):
        """Broadcast lock state change via WebSocket"""
        try:
            import json
            message_type = "robot_lock_acquired" if state.get("locked") else "robot_lock_released"

            # Convert datetime objects to ISO format strings for JSON serialization
            serializable_state = {}
            for key, value in state.items():
                if isinstance(value, datetime):
                    serializable_state[key] = value.isoformat()
                else:
                    serializable_state[key] = value

            message = json.dumps({
                "type": message_type,
                "data": serializable_state
            })
            await self.connection_manager.broadcast(message)
            logger.debug(f"Broadcasted {message_type}")
        except Exception as e:
            logger.error(f"Failed to broadcast lock state: {e}")

    async def cleanup_stale_locks(self):
        """Clean up stale locks from database (run on startup)"""
        try:
            timeout_threshold = datetime.now() - timedelta(minutes=self.LOCK_TIMEOUT_MINUTES)

            async with get_db() as db:
                # Find and delete stale locks
                result = await db.execute(
                    delete(RobotLock).where(RobotLock.acquired_at < timeout_threshold)
                )
                deleted_count = result.rowcount
                await db.commit()

                if deleted_count > 0:
                    logger.warning(f"Cleaned up {deleted_count} stale robot lock(s)")

            # Clear in-memory lock if exists
            if self._current_lock:
                acquired_time = self._current_lock.get("lock_acquired_at")
                if acquired_time and acquired_time < timeout_threshold:
                    logger.warning("Clearing stale in-memory lock")
                    await self._broadcast_lock_state({"locked": False, "lock_holder": None})
                    self._current_lock = None

        except Exception as e:
            logger.error(f"Failed to cleanup stale locks: {e}")
