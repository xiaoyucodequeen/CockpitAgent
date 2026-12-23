"""示教任务数据库管理器"""
import json
import logging
import uuid
from datetime import datetime
from typing import Optional, List, Dict

from sqlalchemy import select, delete, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from database.models.teaching_task import TeachingTask
from managers.teaching_manager import TeachingManager
from managers.pressure_test_manager import PressureTestManager

logger = logging.getLogger(__name__)


class TeachingTaskManager:
    """示教任务数据库管理器

    管理数据库中的示教任务，同时复用 TeachingManager 处理录制会话
    """

    def __init__(
        self,
        teaching_manager: TeachingManager,
        pressure_test_manager: PressureTestManager,
    ):
        self.teaching_manager = teaching_manager
        self.pressure_test_manager = pressure_test_manager

    async def create_task(
        self, name: str, description: str = None
    ) -> str:
        """创建新的示教任务

        Args:
            name: 任务名称
            description: 任务描述（可选）

        Returns:
            任务ID
        """
        task_id = str(uuid.uuid4())

        async with get_db() as db:
            task = TeachingTask(
                id=task_id,
                name=name,
                description=description,
                initial_screen_state=None,
                steps="[]",
                total_steps=0,
            )
            db.add(task)
            await db.commit()

        logger.info(f"创建示教任务: {task_id}, 名称: {name}")
        return task_id

    async def get_task(self, task_id: str) -> Optional[Dict]:
        """获取任务详情

        Args:
            task_id: 任务ID

        Returns:
            任务信息字典，如果不存在则返回 None
        """
        async with get_db() as db:
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()

            if not task:
                return None

            return {
                "id": task.id,
                "name": task.name,
                "description": task.description,
                "initial_screen_state": (
                    json.loads(task.initial_screen_state)
                    if task.initial_screen_state
                    else None
                ),
                "steps": json.loads(task.steps),
                "total_steps": task.total_steps,
                "last_execution_task_id": task.last_execution_task_id,
                "created_at": task.created_at.isoformat(),
                "updated_at": task.updated_at.isoformat(),
            }

    async def list_tasks(
        self,
        page: int = 1,
        page_size: int = 20,
        search: str = None,
    ) -> Dict:
        """获取任务列表

        Args:
            page: 页码（从1开始）
            page_size: 每页数量
            search: 搜索关键词（搜索任务名称）

        Returns:
            包含 data, total, page, page_size 的字典
        """
        async with get_db() as db:
            # 构建查询
            query = select(TeachingTask)

            # 搜索过滤
            if search:
                query = query.where(TeachingTask.name.ilike(f"%{search}%"))

            # 获取总数
            count_query = select(func.count()).select_from(TeachingTask)
            if search:
                count_query = count_query.where(TeachingTask.name.ilike(f"%{search}%"))

            total_result = await db.execute(count_query)
            total = total_result.scalar() or 0

            # 分页和排序
            query = query.order_by(TeachingTask.created_at.desc())
            query = query.offset((page - 1) * page_size).limit(page_size)

            result = await db.execute(query)
            tasks = result.scalars().all()

            return {
                "data": [
                    {
                        "id": task.id,
                        "name": task.name,
                        "description": task.description,
                        "total_steps": task.total_steps,
                        "last_execution_task_id": task.last_execution_task_id,
                        "created_at": task.created_at.isoformat(),
                        "updated_at": task.updated_at.isoformat(),
                    }
                    for task in tasks
                ],
                "total": total,
                "page": page,
                "page_size": page_size,
            }

    async def update_task(
        self, task_id: str, name: str = None, description: str = None
    ) -> bool:
        """更新任务信息

        Args:
            task_id: 任务ID
            name: 新名称（可选）
            description: 新描述（可选）

        Returns:
            是否成功
        """
        async with get_db() as db:
            # 构建更新数据
            update_data = {}
            if name is not None:
                update_data["name"] = name
            if description is not None:
                update_data["description"] = description

            if not update_data:
                return False

            result = await db.execute(
                update(TeachingTask)
                .where(TeachingTask.id == task_id)
                .values(**update_data)
            )
            await db.commit()

            return result.rowcount > 0

    async def delete_task(self, task_id: str) -> bool:
        """删除任务

        Args:
            task_id: 任务ID

        Returns:
            是否成功
        """
        async with get_db() as db:
            result = await db.execute(
                delete(TeachingTask).where(TeachingTask.id == task_id)
            )
            await db.commit()

            success = result.rowcount > 0
            if success:
                logger.info(f"删除示教任务: {task_id}")

            return success

    async def delete_step(self, task_id: str, step_index: int) -> Optional[Dict]:
        """删除指定步骤

        Args:
            task_id: 任务ID
            step_index: 步骤索引

        Returns:
            更新后的任务信息（包含新的 total_steps），失败返回 None
        """
        async with get_db() as db:
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()

            if not task:
                return None

            # 解析步骤
            steps = json.loads(task.steps)

            # 检查索引有效性
            if step_index < 0 or step_index >= len(steps):
                logger.error(
                    f"步骤索引超出范围: {task_id}, step_index={step_index}, total_steps={len(steps)}"
                )
                return None

            # 删除步骤
            steps.pop(step_index)

            # 更新数据库
            task.steps = json.dumps(steps)
            task.total_steps = len(steps)
            await db.commit()

            logger.info(
                f"删除示教任务步骤: {task_id}, step_index={step_index}, remaining_steps={len(steps)}"
            )

            return {
                "total_steps": task.total_steps,
                "steps": steps,
            }

    # ========== 录制会话方法（复用 TeachingManager）==========

    async def start_recording(
        self, task_id: str, initial_screen_state: dict = None
    ) -> Dict:
        """开始录制

        Args:
            task_id: 任务ID
            initial_screen_state: 初始屏幕状态

        Returns:
            包含 session_id 的字典
        """
        # 验证任务存在
        task = await self.get_task(task_id)
        if not task:
            raise ValueError(f"任务不存在: {task_id}")

        # 使用 TeachingManager 创建会话，传入 task_id
        session_id = self.teaching_manager.start_teaching_session(
            initial_screen_state=initial_screen_state,
            task_id=task_id
        )

        logger.info(f"开始录制: task_id={task_id}, session_id={session_id}")

        return {
            "session_id": session_id,
            "task_id": task_id,
        }

    async def add_step(
        self,
        task_id: str,
        step_type: str,
        timestamp: int,
        coordinates: dict,
        screen_state: dict = None,
        bus_verification: dict = None,
    ) -> Dict:
        """添加录制步骤

        Args:
            task_id: 任务ID
            step_type: 步骤类型（click, double_click, swipe 等）
            timestamp: 时间戳
            coordinates: 坐标信息
            screen_state: 屏幕状态
            bus_verification: 总线验证配置

        Returns:
            包含 step_index 的字典
        """
        # 先获取当前会话的步骤数，用于计算索引
        task = await self.get_task(task_id)
        if not task:
            raise ValueError(f"任务不存在: {task_id}")

        # 获取当前会话的步骤数（从 teaching_manager）
        session_id = None
        for sid, sdata in self.teaching_manager.teaching_sessions.items():
            if sdata.get("task_id") == task_id:
                session_id = sid
                break

        if not session_id:
            # 使用最新的会话
            if self.teaching_manager.teaching_sessions:
                session_id = list(self.teaching_manager.teaching_sessions.keys())[-1]
            else:
                raise ValueError("没有活动的录制会话")

        success = self.teaching_manager.add_teaching_step(
            session_id=session_id,
            step_type=step_type,
            timestamp=timestamp,
            coordinates=coordinates,
            screen_state=screen_state,
            bus_verification=bus_verification,
        )

        if not success:
            raise ValueError("添加步骤失败")

        # 计算步骤索引
        session_data = self.teaching_manager.teaching_sessions.get(session_id)
        step_index = len(session_data["steps"]) - 1

        return {
            "step_index": step_index,
            "session_id": session_id,
        }

    async def stop_recording(self, task_id: str, session_id: str) -> Dict:
        """停止录制并保存到数据库

        Args:
            task_id: 任务ID
            session_id: 会话ID

        Returns:
            保存结果
        """
        # 停止录制会话，获取录制数据
        recording_data = self.teaching_manager.stop_teaching_session(session_id)

        # 如果没有步骤，不更新数据库
        if recording_data is None:
            return {
                "success": True,
                "message": "录制已停止，但没有步骤",
                "total_steps": 0,
            }

        # 更新数据库
        async with get_db() as db:
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()

            if not task:
                raise ValueError(f"任务不存在: {task_id}")

            # 更新任务数据
            task.initial_screen_state = (
                json.dumps(recording_data.get("initialScreenState"))
                if recording_data.get("initialScreenState")
                else None
            )
            task.steps = json.dumps(recording_data.get("steps", []))
            task.total_steps = recording_data.get("totalSteps", 0)
            await db.commit()

        logger.info(f"录制完成: task_id={task_id}, total_steps={task.total_steps}")

        return {
            "success": True,
            "message": "录制已完成",
            "total_steps": task.total_steps,
            "task_id": task_id,
        }

    # ========== 任务执行（复用 PressureTestManager）==========

    async def execute_task(
        self,
        task_id: str,
        loop_count: int,
        verification_strategy: str,
    ) -> str:
        """执行示教任务的压力测试

        Args:
            task_id: 任务ID
            loop_count: 循环次数
            verification_strategy: 验证策略

        Returns:
            压力测试任务ID
        """
        # Query task once as ORM object
        async with get_db() as db:
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()

            if not task:
                raise ValueError(f"任务不存在: {task_id}")

            if task.total_steps == 0:
                raise ValueError(f"任务没有步骤: {task_id}")

            # 转换步骤格式以匹配压力测试管理器期望的格式
            # 数据库存储使用 step_type，但压力测试管理器期望 type
            task_steps = json.loads(task.steps)
            converted_steps = []
            for step in task_steps:
                converted_step = {
                    "type": step.get("step_type"),  # 转换 step_type -> type
                    "timestamp": step.get("timestamp"),
                    "coordinates": step.get("coordinates"),
                }
                # 可选字段
                if step.get("screen_state"):
                    converted_step["screen_state"] = step.get("screen_state")
                if step.get("bus_verification"):
                    converted_step["bus_verification"] = step.get("bus_verification")
                converted_steps.append(converted_step)

            # 构建类似 teaching JSON 文件的数据结构
            teaching_content = {
                "startTime": task.created_at.isoformat(),
                "endTime": task.updated_at.isoformat(),
                "totalSteps": task.total_steps,
                "initialScreenState": (
                    json.loads(task.initial_screen_state)
                    if task.initial_screen_state
                    else None
                ),
                "steps": converted_steps,
            }

            # Store task_id for later update
            # (can't keep task object across sessions due to SQLAlchemy detachment)

        # 使用 PressureTestManager 启动测试
        # 传入 teaching_content，不再使用文件读取
        test_task_id = await self.pressure_test_manager.start_task(
            session_id=task_id,
            loop_count=loop_count,
            verification_strategy=verification_strategy,
            teaching_content=teaching_content,
        )

        # Update last_execution_task_id in teaching task
        # Need to query again in a new session
        async with get_db() as db:
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()
            if task:
                task.last_execution_task_id = test_task_id
                await db.commit()

        logger.info(
            f"启动压力测试: task_id={task_id}, test_task_id={test_task_id}, loops={loop_count}"
        )

        return test_task_id

    async def get_execution_status(self, task_id: str) -> Optional[Dict]:
        """Get execution status of a teaching task's most recent execution

        Args:
            task_id: Teaching task ID

        Returns:
            Dictionary with execution status or None if no execution exists:
            {
                "task_id": str,  # Pressure test task ID
                "status": str,  # pending|running|completed|failed
                "current_loop": int,
                "total_loops": int,
                "current_step": int,
                "total_steps": int,
                "started_at": str,  # ISO datetime
                "error_message": Optional[str]
            }
        """
        async with get_db() as db:
            # Get teaching task
            result = await db.execute(
                select(TeachingTask).where(TeachingTask.id == task_id)
            )
            task = result.scalar_one_or_none()

            if not task:
                raise ValueError(f"Teaching task not found: {task_id}")

            # Check if task has been executed
            if not task.last_execution_task_id:
                return None

        # Get pressure test task status
        pressure_test_task = await self.pressure_test_manager.get_task_status(task.last_execution_task_id)
        if not pressure_test_task:
            return None

        # Return status information
        return {
            "task_id": pressure_test_task["task_id"],
            "status": pressure_test_task["status"],
            "current_loop": pressure_test_task["current_loop"],
            "total_loops": pressure_test_task["total_loops"],
            "current_step": pressure_test_task["current_step"],
            "total_steps": pressure_test_task["total_steps"],
            "started_at": pressure_test_task["started_at"],
            "error_message": pressure_test_task.get("error_message"),
        }
