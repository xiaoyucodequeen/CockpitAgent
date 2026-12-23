"""压力测试任务管理器"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Optional, Dict, List
from pathlib import Path

from sqlalchemy import select, update, delete
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import DATABASE_URL, TEACHING_DIR
from database import get_db
from database.models.settings import TestSettings
from database.models.pressure_test import PressureTestTask, PressureTestLog
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from routers.screen import api_check_blackscreen, api_verify_screen_state, CheckBlackScreenRequest, VerifyScreenStateRequest

logger = logging.getLogger(__name__)


class PressureTestManager:
    """压力测试任务管理器"""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        operation_manager: OperationManager,
        robot_lock_manager = None,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.robot_lock_manager = robot_lock_manager
        self.running_tasks: Dict[str, asyncio.Task] = {}

    async def start_task(
        self,
        session_id: str,
        loop_count: int,
        verification_strategy: str,
        teaching_content: dict = None,
    ) -> str:
        """启动压力测试任务

        Args:
            session_id: 会话ID（用于标识，可以是task_id）
            loop_count: 循环次数
            verification_strategy: 验证策略
            teaching_content: 示教内容（直接传入，不再从文件读取）
        """
        task_id = f"pressure_test_{uuid.uuid4().hex[:16]}"

        try:
            # 如果没有传入 teaching_content，尝试从文件读取（向后兼容）
            if teaching_content is None:
                file_path = Path(TEACHING_DIR) / f"teaching_{session_id}.json"
                if not file_path.exists():
                    raise ValueError(f"示教文件 {session_id} 不存在，且未提供 teaching_content")

                with open(file_path, "r", encoding="utf-8") as f:
                    teaching_content = json.load(f)

            if not teaching_content or "steps" not in teaching_content:
                raise ValueError(f"示教内容无效")

            total_steps = len(teaching_content["steps"])

            # 尝试获取机器人锁
            if self.robot_lock_manager:
                task_info = {
                    "task_id": task_id,
                    "name": f"压力测试-循环{loop_count}次",
                    "page": "压力测试",
                    "page_path": "/pressure"
                }

                lock_acquired = await self.robot_lock_manager.acquire_lock(
                    task_type="pressure_test",
                    task_info=task_info
                )

                if not lock_acquired:
                    current_lock = self.robot_lock_manager.get_lock_status()
                    holder_info = current_lock.get("task_info", {})
                    raise ValueError(
                        f"无法启动任务：{holder_info.get('page', '未知页面')} "
                        f"任务 '{holder_info.get('name', current_lock.get('lock_holder', ''))}' "
                        f"正在执行中"
                    )

            # 保存任务到数据库
            async with get_db() as db:
                new_task = PressureTestTask(
                    task_id=task_id,
                    session_id=session_id,
                    loop_count=loop_count,
                    verification_strategy=verification_strategy,
                    status="pending",
                    current_loop=0,
                    total_loops=loop_count,
                    current_step=0,
                    total_steps=total_steps,
                )
                db.add(new_task)
                # 提交任务到数据库，以便后续日志可以正确设置外键
                await db.commit()

            # 记录初始日志（在任务提交后）
            await self._add_log(
                task_id, "info", f"压力测试任务已创建: 循环 {loop_count} 次，每轮 {total_steps} 步"
            )

            # 启动后台任务
            task = asyncio.create_task(
                self._execute_pressure_test(
                    task_id,
                    session_id,
                    loop_count,
                    verification_strategy,
                    teaching_content,
                )
            )
            self.running_tasks[task_id] = task

            logger.info(f"压力测试任务 {task_id} 已启动")
            return task_id

        except Exception as e:
            logger.error(f"启动压力测试任务失败: {e}")
            raise

    async def _execute_pressure_test(
        self,
        task_id: str,
        session_id: str,
        loop_count: int,
        verification_strategy: str,
        teaching_content: dict,
    ):
        """执行压力测试任务（后台运行）"""
        try:
            # 更新任务状态为运行中
            async with get_db() as db:
                await db.execute(
                    update(PressureTestTask)
                    .where(PressureTestTask.task_id == task_id)
                    .values(
                        status="running",
                        started_at=datetime.now(),
                        current_loop=0,
                        current_step=0,
                    )
                )
                await self._add_log(task_id, "success", f"压力测试开始执行")
                logger.info(f"[{task_id}] 压力测试开始执行")

            steps = teaching_content.get("steps", [])
            initial_screen_state = teaching_content.get("initial_screen_state")

            # 验证初始屏幕状态
            if initial_screen_state:
                await self._add_log(task_id, "info", "开始验证初始屏幕状态...")
                is_valid = await self._validate_initial_screen_state(
                    task_id, initial_screen_state
                )
                if not is_valid:
                    # 初始屏幕状态验证失败时，总是停止任务（不根据设置）
                    await self._update_task_status(task_id, "failed", "初始屏幕状态验证失败")
                    logger.error(f"[{task_id}] 初始屏幕状态验证失败")
                    return

            # 检查是否所有步骤都是 click 类型
            all_clicks = all(step.get("type") == "click" for step in steps)

            # 执行压力测试循环
            for loop in range(loop_count):
                # 检查任务是否被取消
                task_status = await self._get_task_status(task_id)
                if task_status and task_status.get("status") in ["cancelled", "failed"]:
                    await self._add_log(task_id, "warning", "压力测试任务已取消或失败")
                    logger.info(f"[{task_id}] 任务状态为 {task_status.get('status')}，停止执行")
                    return

                # 更新当前循环
                async with get_db() as db:
                    await db.execute(
                        update(PressureTestTask)
                        .where(PressureTestTask.task_id == task_id)
                        .values(current_loop=loop + 1, updated_at=datetime.now())
                    )

                await self._add_log(
                    task_id, "info", f"开始第 {loop + 1}/{loop_count} 轮循环"
                )
                logger.info(f"[{task_id}] 开始第 {loop + 1}/{loop_count} 轮循环")

                if all_clicks and verification_strategy == "per_loop":
                    # 批量点击模式
                    await self._execute_batch_clicks(task_id, steps, loop + 1, loop_count)
                else:
                    # 逐个执行步骤
                    for step_idx, step in enumerate(steps):
                        # 检查任务状态
                        task_status = await self._get_task_status(task_id)
                        if task_status and task_status.get("status") in [
                            "cancelled",
                            "failed",
                        ]:
                            return

                        # 更新当前步骤
                        async with get_db() as db:
                            await db.execute(
                                update(PressureTestTask)
                                .where(PressureTestTask.task_id == task_id)
                                .values(current_step=step_idx + 1, updated_at=datetime.now())
                            )

                        should_continue = await self._execute_step(
                            task_id,
                            step,
                            step_idx,
                            verification_strategy,
                            loop + 1,
                            loop_count,
                            len(steps),
                        )

                        # 如果步骤执行返回False，表示需要停止
                        if not should_continue:
                            # 再次检查任务状态
                            task_status = await self._get_task_status(task_id)
                            if task_status and task_status.get("status") in [
                                "cancelled",
                                "failed",
                            ]:
                                return

                        # 步骤间延迟
                        await asyncio.sleep(0.1)

                # 每轮循环后的验证
                if verification_strategy == "per_loop":
                    should_continue = await self._check_black_screen(task_id, loop + 1)
                    if not should_continue:
                        return

                # 循环间延迟
                if loop < loop_count - 1:
                    await asyncio.sleep(0.5)

            # 任务完成
            await self._update_task_status(task_id, "completed", "压力测试完成")
            await self._add_log(
                task_id,
                "success",
                f"压力测试完成：共执行 {loop_count} 轮循环，{loop_count * len(steps)} 步操作",
            )
            logger.info(f"[{task_id}] 压力测试完成")

        except Exception as e:
            logger.error(f"[{task_id}] 执行压力测试任务失败: {e}", exc_info=True)
            await self._update_task_status(task_id, "failed", str(e))
            await self._add_log(task_id, "error", f"压力测试执行失败: {str(e)}")
        finally:
            # 释放机器人锁
            if self.robot_lock_manager:
                await self.robot_lock_manager.release_lock(task_id)

            # 从运行任务列表中移除
            if task_id in self.running_tasks:
                del self.running_tasks[task_id]

    async def _execute_batch_clicks(
        self, task_id: str, steps: List[dict], current_loop: int, total_loops: int
    ):
        """执行批量点击"""
        try:
            coordinates = [
                [step["coordinates"]["x"], step["coordinates"]["y"]] for step in steps
            ]
            steps_count = len(steps)
            logger.info(f"[{task_id}] 执行批量点击：{steps_count} 个坐标")

            # 通过operation_manager执行批量点击
            start_time = datetime.now()
            operation_id = str(uuid.uuid4())
            self.operation_manager.create_operation(operation_id)

            # 构建批量点击消息
            coordinates_str = ";".join([f"{coord[0]},{coord[1]}" for coord in coordinates])
            message = f"CLICK_MULTI:{coordinates_str}:{operation_id}"
            success = await self.connection_manager.broadcast_to_agents(message)
            logger.info(f"[{task_id}] 批量点击 broadcast_to_agents 返回: {success}")

            if not success:
                await self._add_log(task_id, "error", "批量点击操作失败: 没有可用的agent连接")
                logger.error(f"[{task_id}] 批量点击操作失败: 没有可用的agent连接")
                return

            # 等待操作完成
            result = await self.operation_manager.wait_for_operation(operation_id)
            end_time = datetime.now()
            duration = int((end_time - start_time).total_seconds() * 1000)

            if result["success"]:
                await self._add_log(
                    task_id,
                    "success",
                    f"批量点击操作完成：共 {steps_count} 个坐标 - {result['message']} ({duration}ms)",
                )
                logger.info(
                    f"[{task_id}] 批量点击操作完成：{steps_count} 个坐标，耗时 {duration}ms"
                )
            else:
                await self._add_log(task_id, "error", f"批量点击操作失败: {result['message']}")
                logger.error(f"[{task_id}] 批量点击操作失败: {result['message']}")
        except Exception as e:
            logger.error(f"[{task_id}] 批量点击操作异常: {str(e)}", exc_info=True)
            await self._add_log(task_id, "error", f"批量点击操作异常: {str(e)}")

    async def _execute_step(
        self,
        task_id: str,
        step: dict,
        step_idx: int,
        verification_strategy: str,
        current_loop: int,
        total_loops: int,
        steps_per_loop: int,
    ) -> bool:
        """执行单个步骤，返回True表示继续执行，False表示需要停止"""
        step_type = step.get("type")
        coords = step.get("coordinates", {})

        try:
            operation_id = str(uuid.uuid4())
            self.operation_manager.create_operation(operation_id)
            start_time = datetime.now()

            # 执行操作
            if step_type == "click":
                message = f"CLICK:{coords['x']},{coords['y']}:{operation_id}"
            elif step_type == "double_click":
                message = f"DOUBLE_CLICK:{coords['x']},{coords['y']}:{operation_id}"
            elif step_type == "swipe":
                message = f"SWIPE:{coords['startX']},{coords['startY']},{coords['endX']},{coords['endY']}:{operation_id}"
            elif step_type == "light_lever":
                # 灯光拨杆操作，使用 SERIAL_COMMAND
                command = coords.get('command', '')
                message = f"SERIAL_COMMAND:{command}:{operation_id}"
            elif step_type == "pedal":
                # 踏板操作，使用 SERIAL_COMMAND
                command = coords.get('command', '')
                message = f"SERIAL_COMMAND:{command}:{operation_id}"
            else:
                await self._add_log(task_id, "warning", f"未知的操作类型: {step_type}")
                logger.warning(f"[{task_id}] 未知的操作类型: {step_type}")
                return True  # 未知类型继续执行

            logger.debug(f"[{task_id}] 步骤 {step_idx + 1} 发送消息: {message}")
            success = await self.connection_manager.broadcast_to_agents(message)

            if not success:
                await self._add_log(
                    task_id, "error", f"操作失败 [{step_type}]: 没有可用的agent连接"
                )
                logger.error(f"[{task_id}] 操作失败 [{step_type}]: 没有可用的agent连接")
                return True  # 连接失败时根据设置决定是否继续，这里默认继续

            # 等待操作完成
            result = await self.operation_manager.wait_for_operation(operation_id)
            duration = int((datetime.now() - start_time).total_seconds() * 1000)

            if result["success"]:
                await self._add_log(
                    task_id,
                    "success",
                    f"操作完成 [{step_type}]: {result['message']} ({duration}ms)",
                )
                logger.debug(
                    f"[{task_id}] 步骤 {step_idx + 1} 操作完成，耗时 {duration}ms"
                )
            else:
                await self._add_log(task_id, "error", f"操作失败 [{step_type}]: {result['message']}")
                logger.error(f"[{task_id}] 步骤 {step_idx + 1} 操作失败: {result['message']}")
                # 操作失败时根据设置决定是否继续
                settings = await self._get_test_settings()
                if settings.get("exitOnError", False):
                    await self._update_task_status(task_id, "failed", f"操作失败: {result['message']}")
                    return False
                return True

            # 根据验证策略进行验证
            if verification_strategy == "per_operation":
                should_continue = await self._check_black_screen(task_id, current_loop)
                return should_continue
            else:
                return True

        except Exception as e:
            logger.error(f"[{task_id}] 执行步骤失败: {str(e)}", exc_info=True)
            await self._add_log(task_id, "error", f"执行步骤失败: {str(e)}")
            # 异常时根据设置决定是否继续
            settings = await self._get_test_settings()
            if settings.get("exitOnError", False):
                await self._update_task_status(task_id, "failed", f"执行步骤异常: {str(e)}")
                return False
            return True

    async def _validate_initial_screen_state(self, task_id: str, expected_state: dict) -> bool:
        """验证初始屏幕状态"""
        try:
            # 从连接管理器获取最新帧
            latest_frame = self.connection_manager.latest_frame
            if not latest_frame or not latest_frame.startswith("FRAME:"):
                await self._add_log(task_id, "warning", "无法获取当前屏幕图像进行验证")
                logger.warning(f"[{task_id}] 无法获取当前屏幕图像进行验证")
                return False

            # 提取base64数据
            base64_data = latest_frame.split("FRAME:")[1]

            request = VerifyScreenStateRequest(
                image_base64=base64_data, expected_screen_state=expected_state
            )
            response = await api_verify_screen_state(request)

            if response.get("success") and response.get("is_consistent"):
                await self._add_log(task_id, "success", "初始屏幕状态验证通过")
                logger.info(f"[{task_id}] 初始屏幕状态验证通过")
                return True
            else:
                await self._add_log(
                    task_id,
                    "error",
                    f"初始屏幕状态验证失败: {response.get('message', '未知错误')}",
                )
                logger.error(f"[{task_id}] 初始屏幕状态验证失败")
                return False
        except Exception as e:
            logger.error(f"[{task_id}] 验证初始屏幕状态异常: {str(e)}", exc_info=True)
            await self._add_log(task_id, "error", f"验证初始屏幕状态异常: {str(e)}")
            return False

    async def _check_black_screen(self, task_id: str, current_loop: int) -> bool:
        """检查黑屏，返回True表示继续执行，False表示停止"""
        try:
            latest_frame = self.connection_manager.latest_frame
            if not latest_frame or not latest_frame.startswith("FRAME:"):
                await self._add_log(task_id, "warning", "无法获取当前屏幕图像进行黑屏检测")
                return True  # 无法检测时继续执行

            base64_data = latest_frame.split("FRAME:")[1]
            request = CheckBlackScreenRequest(image_base64=base64_data)
            response = await api_check_blackscreen(request)

            if response.get("success"):
                await self._add_log(task_id, "info", "黑屏检测通过")
                logger.debug(f"[{task_id}] 黑屏检测通过")
                return True
            else:
                settings = await self._get_test_settings()
                await self._add_log(
                    task_id,
                    "error",
                    f"第 {current_loop} 轮循环后检测到黑屏: {response.get('error', '未知错误')}",
                )
                logger.error(f"[{task_id}] 第 {current_loop} 轮检测到黑屏")
                if settings.get("exitOnError", False):
                    await self._add_log(task_id, "error", "根据设置，遇到错误退出测试")
                    await self._update_task_status(task_id, "failed", "检测到黑屏或异常状态")
                    return False
                else:
                    await self._add_log(task_id, "info", "根据设置，遇到错误继续执行测试")
                    return True
        except Exception as e:
            logger.error(f"[{task_id}] 黑屏检测异常: {str(e)}", exc_info=True)
            await self._add_log(task_id, "error", f"黑屏检测异常: {str(e)}")
            # 异常时根据设置决定是否继续
            settings = await self._get_test_settings()
            if settings.get("exitOnError", False):
                await self._update_task_status(task_id, "failed", f"黑屏检测异常: {str(e)}")
                return False
            return True

    async def _get_test_settings(self) -> dict:
        """获取测试设置（从数据库读取）"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(TestSettings.exit_on_error).where(TestSettings.id == 1)
                )
                exit_on_error = result.scalar_one_or_none()

                if exit_on_error is not None:
                    return {"exitOnError": exit_on_error}
                else:
                    # 如果没有记录，返回默认值
                    return {"exitOnError": False}
        except Exception as e:
            logger.error(f"获取测试设置失败: {e}")
            # 出错时返回默认值
            return {"exitOnError": False}

    async def _verify_screen_state(self, task_id: str, expected_state: dict) -> bool:
        """验证屏幕状态"""
        try:
            latest_frame = self.connection_manager.latest_frame
            if not latest_frame or not latest_frame.startswith("FRAME:"):
                await self._add_log(task_id, "warning", "无法获取当前屏幕图像进行验证")
                logger.warning(f"[{task_id}] 无法获取当前屏幕图像进行验证")
                return False

            base64_data = latest_frame.split("FRAME:")[1]
            request = VerifyScreenStateRequest(
                image_base64=base64_data, expected_screen_state=expected_state
            )
            response = await api_verify_screen_state(request)

            if response.get("success") and response.get("is_consistent"):
                logger.debug(f"[{task_id}] 屏幕状态验证通过")
                return True
            else:
                logger.error(f"[{task_id}] 屏幕状态验证失败")
                return False
        except Exception as e:
            logger.error(f"[{task_id}] 屏幕状态验证异常: {str(e)}", exc_info=True)
            await self._add_log(task_id, "error", f"屏幕状态验证异常: {str(e)}")
            return False

    async def _update_task_status(
        self, task_id: str, status: str, error_message: Optional[str] = None
    ):
        """更新任务状态"""
        try:
            async with get_db() as db:
                if status == "completed":
                    await db.execute(
                        update(PressureTestTask)
                        .where(PressureTestTask.task_id == task_id)
                        .values(
                            status=status,
                            completed_at=datetime.now(),
                            updated_at=datetime.now(),
                        )
                    )
                elif status == "failed":
                    await db.execute(
                        update(PressureTestTask)
                        .where(PressureTestTask.task_id == task_id)
                        .values(
                            status=status,
                            error_message=error_message,
                            completed_at=datetime.now(),
                            updated_at=datetime.now(),
                        )
                    )
                else:
                    await db.execute(
                        update(PressureTestTask)
                        .where(PressureTestTask.task_id == task_id)
                        .values(status=status, updated_at=datetime.now())
                    )
            logger.debug(f"[{task_id}] 任务状态已更新为: {status}")
        except Exception as e:
            logger.error(f"[{task_id}] 更新任务状态失败: {e}")

    async def _get_task_status(self, task_id: str) -> Optional[dict]:
        """获取任务状态"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PressureTestTask).where(PressureTestTask.task_id == task_id)
                )
                task = result.scalar_one_or_none()

                if task:
                    return {
                        "task_id": task_id,
                        "status": task.status,
                        "current_loop": task.current_loop,
                        "total_loops": task.total_loops,
                        "current_step": task.current_step,
                        "total_steps": task.total_steps,
                        "started_at": task.started_at.isoformat() if task.started_at else None,
                        "completed_at": task.completed_at.isoformat()
                        if task.completed_at
                        else None,
                        "error_message": task.error_message,
                    }
                return None
        except Exception as e:
            logger.error(f"[{task_id}] 获取任务状态失败: {e}")
            return None

    async def _add_log(self, task_id: str, log_level: str, message: str):
        """添加日志"""
        try:
            async with get_db() as db:
                log = PressureTestLog(
                    task_id=task_id, log_level=log_level, message=message
                )
                db.add(log)
            logger.debug(f"[{task_id}] 添加日志: [{log_level}] {message}")
        except Exception as e:
            logger.error(f"[{task_id}] 添加日志失败: {e}")

    async def get_task_status(self, task_id: str) -> Optional[dict]:
        """获取任务状态（公开方法）"""
        return await self._get_task_status(task_id)

    async def get_task_logs(self, task_id: str, limit: int = 500) -> List[dict]:
        """获取任务日志"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PressureTestLog)
                    .where(PressureTestLog.task_id == task_id)
                    .order_by(PressureTestLog.created_at.asc())
                    .limit(limit)
                )
                logs = result.scalars().all()

                return [
                    {
                        "id": log.id,
                        "task_id": task_id,
                        "log_level": log.log_level,
                        "message": log.message,
                        "created_at": log.created_at.isoformat(),
                    }
                    for log in logs
                ]
        except Exception as e:
            logger.error(f"获取任务日志失败: {e}")
            return []

    async def get_latest_task_id(self) -> Optional[str]:
        """获取最近一次任务的ID"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PressureTestTask.task_id)
                    .order_by(PressureTestTask.created_at.desc())
                    .limit(1)
                )
                task_id = result.scalar_one_or_none()
                return task_id
        except Exception as e:
            logger.error(f"获取最近任务ID失败: {e}")
            return None

    async def clear_all_logs(self) -> bool:
        """删除所有压力测试日志"""
        try:
            async with get_db() as db:
                # 先删除日志
                await db.execute(delete(PressureTestLog))
                logger.info("所有压力测试日志已清空")
                return True
        except Exception as e:
            logger.error(f"清空压力测试日志失败: {e}")
            return False

    async def cancel_task(self, task_id: str) -> bool:
        """取消任务"""
        try:
            # 更新数据库状态
            async with get_db() as db:
                await db.execute(
                    update(PressureTestTask)
                    .where(PressureTestTask.task_id == task_id)
                    .where(PressureTestTask.status.in_(["pending", "running"]))
                    .values(status="cancelled", updated_at=datetime.now())
                )

            # 取消后台任务
            if task_id in self.running_tasks:
                task = self.running_tasks[task_id]
                task.cancel()
                del self.running_tasks[task_id]

            await self._add_log(task_id, "warning", "压力测试任务已取消")
            logger.info(f"[{task_id}] 压力测试任务已取消")
            return True
        except Exception as e:
            logger.error(f"取消任务失败: {e}")
            return False
