"""Migration to add last_execution_task_id field to teaching_tasks table

This migration adds the last_execution_task_id column to track the most recent
pressure test task executed from a teaching task.
"""
import asyncio
import sys
import os

# Add parent directory to path to allow imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from sqlalchemy import text
from database.base import async_session


async def upgrade():
    """Add last_execution_task_id column to teaching_tasks table"""
    async with async_session() as db:
        # Check if column already exists
        result = await db.execute(
            text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'teaching_tasks'
                AND column_name = 'last_execution_task_id'
            """)
        )

        if not result.fetchone():
            await db.execute(
                text("""
                    ALTER TABLE teaching_tasks
                    ADD COLUMN last_execution_task_id VARCHAR(200)
                """)
            )
            await db.commit()
            print("[OK] Successfully added last_execution_task_id column to teaching_tasks table")
        else:
            print("[INFO] Column last_execution_task_id already exists in teaching_tasks table")


async def downgrade():
    """Remove last_execution_task_id column from teaching_tasks table"""
    async with async_session() as db:
        await db.execute(
            text("""
                ALTER TABLE teaching_tasks
                DROP COLUMN IF EXISTS last_execution_task_id
            """)
        )
        await db.commit()
        print("[OK] Successfully removed last_execution_task_id column from teaching_tasks table")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "downgrade":
        asyncio.run(downgrade())
    else:
        asyncio.run(upgrade())
