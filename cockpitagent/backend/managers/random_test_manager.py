"""随机测试任务管理器"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Optional, Dict, List

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import DATABASE_URL
from database import get_db
from database.models.settings import TestSettings
from database.models.random_test import RandomTestTask, RandomTestLog
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from routers.screen import api_check_blackscreen, api_random_test_screen, CheckBlackScreenRequest, RandomTestScreenRequest

logger = logging.getLogger(__name__)


class RandomTestManager:
    """随机测试任务管理器"""

    def __init__(self, connection_manager: ConnectionManager, operation_manager: OperationManager, robot_lock_manager = None):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.robot_lock_manager = robot_lock_manager
        self.running_tasks: Dict[str, asyncio.Task] = {}

    async def start_task(
        self,
        mode: str,
        duration: Optional[int],
        steps: Optional[int],
        black_screen_check_interval: int,
        task_id: Optional[str] = None,
        name: Optional[str] = None
    ) -> str:
        """启动随机测试任务"""
        reuse_task = task_id is not None

        if not reuse_task:
            task_id = f"random_test_{uuid.uuid4().hex[:16]}"

        try:
            # 如果没有提供名称，生成任务名称
            if not name:
                task_counter = await self._get_next_task_counter()
                if mode == 'duration':
                    name = f"随机测试-时长模式-{duration}分钟-#{task_counter:03d}"
                else:
                    name = f"随机测试-步数模式-{steps}步-#{task_counter:03d}"

            # 尝试获取机器人锁
            if self.robot_lock_manager:
                task_info = {
                    "task_id": task_id,
                    "name": name,
                    "page": "随机测试",
                    "page_path": "/bus-pressure-test"
                }

                lock_acquired = await self.robot_lock_manager.acquire_lock(
                    task_type="random_test",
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

            # 保存或更新任务到数据库
            async with get_db() as db:
                if reuse_task:
                    # 更新现有任务状态 - 不重置 total_executions
                    await db.execute(
                        update(RandomTestTask)
                        .where(RandomTestTask.task_id == task_id)
                        .values(
                            status='pending',
                            current_steps=0,
                            updated_at=datetime.now()
                        )
                    )
                    # 确保更新已提交
                    await db.flush()
                else:
                    # 创建新任务
                    new_task = RandomTestTask(
                        task_id=task_id,
                        name=name,
                        description=None,
                        mode=mode,
                        duration=duration,
                        steps=steps,
                        black_screen_check_interval=black_screen_check_interval,
                        status='pending',
                        total_executions=0,
                    )
                    db.add(new_task)
                    # Flush to ensure the task is inserted before adding logs
                    await db.flush()

                # 记录初始日志（在任务插入之后）
                mode_text = '按持续时间' if mode == 'duration' else '按测试步数'
                action = '重新启动' if reuse_task else '创建'
                await self._add_log(task_id, 'info', f'随机测试任务已{action}: {mode_text}')

            # 启动后台任务
            task = asyncio.create_task(
                self._execute_random_test(
                    task_id, mode, duration, steps, black_screen_check_interval
                )
            )
            self.running_tasks[task_id] = task

            logger.info(f"随机测试任务 {task_id} 已启动")
            return task_id

        except Exception as e:
            logger.error(f"启动随机测试任务失败: {e}")
            raise

    async def _get_task_status(self, task_id: str) -> Optional[dict]:
        """获取任务状态"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(RandomTestTask)
                    .where(RandomTestTask.task_id == task_id)
                )
                task = result.scalar_one_or_none()

                if task:
                    return {
                        'task_id': task_id,
                        'status': task.status,
                        'current_steps': task.current_steps,
                        'total_steps': task.steps,
                        'started_at': task.started_at.isoformat() if task.started_at else None,
                        'completed_at': task.completed_at.isoformat() if task.completed_at else None,
                        'error_message': task.error_message
                    }
                return None
        except Exception as e:
            logger.error(f"[{task_id}] 获取任务状态失败: {e}")
            return None

    async def _add_log(self, task_id: str, log_level: str, message: str):
        """添加日志"""
        try:
            async with get_db() as db:
                log = RandomTestLog(
                    task_id=task_id,
                    log_level=log_level,
                    message=message
                )
                db.add(log)
            logger.debug(f"[{task_id}] 添加日志: [{log_level}] {message}")
        except Exception as e:
            logger.error(f"[{task_id}] 添加日志失败: {e}")

    async def _update_task_status(self, task_id: str, status: str, error_message: Optional[str] = None):
        """更新任务状态"""
        try:
            from sqlalchemy import text
            async with get_db() as db:
                if status == 'completed':
                    # 正常完成：使用原始SQL递增执行次数
                    await db.execute(
                        text("""
                            UPDATE random_test_tasks
                            SET status = 'completed',
                                completed_at = NOW(),
                                total_executions = total_executions + 1,
                                updated_at = NOW()
                            WHERE task_id = :task_id
                        """),
                        {"task_id": task_id}
                    )
                elif status == 'failed':
                    # 失败：也递增执行次数（因为任务已经开始执行）
                    await db.execute(
                        text("""
                            UPDATE random_test_tasks
                            SET status = 'failed',
                                error_message = :error_message,
                                completed_at = NOW(),
                                total_executions = total_executions + 1,
                                updated_at = NOW()
                            WHERE task_id = :task_id
                        """),
                        {"task_id": task_id, "error_message": error_message}
                    )
                elif status == 'cancelled':
                    # 取消：也递增执行次数（因为任务已经开始执行）
                    await db.execute(
                        text("""
                            UPDATE random_test_tasks
                            SET status = 'cancelled',
                                completed_at = NOW(),
                                total_executions = total_executions + 1,
                                updated_at = NOW()
                            WHERE task_id = :task_id
                        """),
                        {"task_id": task_id}
                    )
                else:
                    await db.execute(
                        update(RandomTestTask)
                        .where(RandomTestTask.task_id == task_id)
                        .values(status=status, updated_at=datetime.now())
                    )
            logger.debug(f"[{task_id}] 任务状态已更新为: {status}")
        except Exception as e:
            logger.error(f"[{task_id}] 更新任务状态失败: {e}")

    async def _get_test_settings(self) -> dict:
        """获取测试设置（从数据库读取）"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(TestSettings.exit_on_error)
                    .where(TestSettings.id == 1)
                )
                exit_on_error = result.scalar_one_or_none()

                if exit_on_error is not None:
                    return {'exitOnError': exit_on_error}
                else:
                    # 如果没有记录,返回默认值
                    return {'exitOnError': False}
        except Exception as e:
            logger.error(f"获取测试设置失败: {e}")
            # 出错时返回默认值
            return {'exitOnError': False}

    async def _check_black_screen(self, task_id: str) -> bool:
        """检查黑屏"""
        try:
            latest_frame = self.connection_manager.latest_frame
            if not latest_frame or not latest_frame.startswith('FRAME:'):
                await self._add_log(task_id, 'warning', '无法获取当前屏幕图像进行黑屏检测')
                logger.warning(f"[{task_id}] 无法获取当前屏幕图像进行黑屏检测")
                return True

            base64_data = latest_frame.split('FRAME:')[1]
            request = CheckBlackScreenRequest(image_base64=base64_data)
            response = await api_check_blackscreen(request)

            logger.debug(f"[{task_id}] 黑屏检测响应: success={response.get('success')}, result={response.get('result')}")

            if response.get('success') and response.get('result') == 'normal':
                await self._add_log(task_id, 'info', '黑屏检测: 屏幕正常')
                logger.info(f"[{task_id}] 黑屏检测: 屏幕正常")
                return True
            else:
                error_msg = response.get('error', response.get('result', '未知错误'))
                await self._add_log(task_id, 'warning', f'黑屏检测失败: {error_msg}')
                logger.warning(f"[{task_id}] 黑屏检测失败: {error_msg}")
                return False
        except Exception as e:
            logger.error(f"[{task_id}] 黑屏检测异常: {str(e)}", exc_info=True)
            await self._add_log(task_id, 'error', f'黑屏检测异常: {str(e)}')
            return False

    async def _execute_random_test(
        self,
        task_id: str,
        mode: str,
        duration: Optional[int],
        steps: Optional[int],
        black_screen_check_interval: int
    ):
        """执行随机测试任务（后台运行）"""
        history_operations = []  # 用于AI分析的上下文历史（最多保留3条）
        all_steps = []  # 用于记录所有执行步骤
        last_black_screen_check_time = None
        last_black_screen_check_step = 0

        try:
            # 更新任务状态为运行中
            async with get_db() as db:
                result = await db.execute(
                    update(RandomTestTask)
                    .where(RandomTestTask.task_id == task_id)
                    .values(status='running', started_at=datetime.now(), current_steps=0)
                )
                await self._add_log(task_id, 'success', '随机测试开始执行')

            start_time = datetime.now()
            logger.info(f"[{task_id}] 随机测试任务开始执行,mode={mode}, duration={duration}, steps={steps}")

            # 主循环
            while True:
                # 检查任务是否被取消
                task_status = await self._get_task_status(task_id)
                if task_status and task_status.get('status') in ['cancelled', 'failed']:
                    await self._add_log(task_id, 'warning', '随机测试任务已取消或失败')
                    logger.info(f"[{task_id}] 任务状态为 {task_status.get('status')},停止执行")
                    return

                # 检查是否达到时间限制（duration模式）
                if mode == 'duration' and duration:
                    elapsed_minutes = (datetime.now() - start_time).total_seconds() / 60
                    if elapsed_minutes >= duration:
                        await self._add_log(task_id, 'info', f'达到测试时间限制（{duration}分钟）,停止测试')
                        logger.info(f"[{task_id}] 达到测试时间限制（{duration}分钟）,停止测试")
                        break

                # 检查是否达到步数限制（steps模式）
                if mode == 'steps' and steps:
                    current_steps = task_status.get('current_steps', 0) if task_status else 0
                    if current_steps >= steps:
                        await self._add_log(task_id, 'info', f'达到测试步数限制（{steps}步）,停止测试')
                        logger.info(f"[{task_id}] 达到测试步数限制（{steps}步）,停止测试")
                        break

                # 检查是否需要执行黑屏检测
                should_check = False
                if mode == 'duration':
                    if last_black_screen_check_time is None:
                        should_check = True
                    else:
                        elapsed_minutes = (datetime.now() - last_black_screen_check_time).total_seconds() / 60
                        if elapsed_minutes >= black_screen_check_interval:
                            should_check = True
                else:  # steps模式
                    current_steps = task_status.get('current_steps', 0) if task_status else 0
                    steps_since_check = current_steps - last_black_screen_check_step
                    if steps_since_check >= black_screen_check_interval:
                        should_check = True

                if should_check:
                    await self._add_log(task_id, 'info', '执行黑屏检测...')
                    logger.info(f"[{task_id}] 执行黑屏检测...")
                    check_start_time = datetime.now()
                    is_normal = await self._check_black_screen(task_id)
                    check_end_time = datetime.now()
                    duration = int((check_end_time - check_start_time).total_seconds() * 1000)

                    # 添加黑屏检测步骤到执行列表
                    step_record = {
                        'page_name': '',
                        'element_name': '黑屏检测',
                        'element': '黑屏检测',
                        'step_type': 'BLACK_SCREEN_CHECK',
                        'coordinates': {},
                        'timestamp': int(datetime.now().timestamp() * 1000),
                        'duration_ms': duration,
                        'result': 'normal' if is_normal else 'abnormal'
                    }
                    all_steps.append(step_record)

                    if not is_normal:
                        settings = await self._get_test_settings()
                        await self._add_log(task_id, 'warning', '检测到黑屏或异常状态')
                        logger.warning(f"[{task_id}] 检测到黑屏或异常状态")
                        if settings.get('exitOnError', False):
                            # 退出前保存已执行的步骤到数据库
                            async with get_db() as db:
                                steps_json = json.dumps(all_steps, ensure_ascii=False)
                                await db.execute(
                                    update(RandomTestTask)
                                    .where(RandomTestTask.task_id == task_id)
                                    .values(
                                        last_execution_steps=steps_json,
                                        last_execution_at=datetime.now()
                                    )
                                )
                            await self._add_log(task_id, 'error', '根据设置,遇到错误退出测试')
                            await self._update_task_status(task_id, 'failed', '检测到黑屏或异常状态')
                            return
                        else:
                            await self._add_log(task_id, 'info', '根据设置,遇到错误继续执行测试')

                    # 更新黑屏检测时间/步数
                    if mode == 'duration':
                        last_black_screen_check_time = datetime.now()
                    else:
                        current_steps = task_status.get('current_steps', 0) if task_status else 0
                        last_black_screen_check_step = current_steps

                # 执行一次随机测试步骤
                success = await self._execute_random_test_step(task_id, history_operations, all_steps)

                if success:
                    # 更新步数和执行步骤到数据库
                    async with get_db() as db:
                        result = await db.execute(
                            select(RandomTestTask.current_steps)
                            .where(RandomTestTask.task_id == task_id)
                        )
                        current_steps = result.scalar() or 0

                        # 立即将所有已执行的步骤保存到数据库
                        steps_json = json.dumps(all_steps, ensure_ascii=False)

                        await db.execute(
                            update(RandomTestTask)
                            .where(RandomTestTask.task_id == task_id)
                            .values(
                                current_steps=current_steps + 1,
                                last_execution_steps=steps_json,
                                last_execution_at=datetime.now()
                            )
                        )

                # 等待一段时间后继续下一次操作
                await asyncio.sleep(1)

            # 任务完成 - 更新任务状态
            final_steps = task_status.get('current_steps', 0) if task_status else 0
            await self._update_task_status(task_id, 'completed')
            await self._add_log(task_id, 'success', f'随机测试完成：已执行 {final_steps} 步')
            logger.info(f"[{task_id}] 随机测试完成：已执行 {final_steps} 步，步骤已保存")

        except Exception as e:
            logger.error(f"[{task_id}] 执行随机测试任务失败: {e}", exc_info=True)
            await self._update_task_status(task_id, 'failed', str(e))
            await self._add_log(task_id, 'error', f'随机测试执行失败: {str(e)}')
        finally:
            # 释放机器人锁
            if self.robot_lock_manager:
                await self.robot_lock_manager.release_lock(task_id)

            # 从运行任务列表中移除
            if task_id in self.running_tasks:
                del self.running_tasks[task_id]

    async def _execute_random_test_step(self, task_id: str, history_operations: List[dict], all_steps: List[dict]) -> bool:
        """执行一次随机测试步骤"""
        try:
            # 从连接管理器获取最新帧
            latest_frame = self.connection_manager.latest_frame
            logger.debug(f"[{task_id}] latest_frame 状态: {'有数据' if latest_frame else 'None'}, 长度: {len(latest_frame) if latest_frame else 0}")

            if not latest_frame or not latest_frame.startswith('FRAME:'):
                await self._add_log(task_id, 'warning', '无法获取屏幕截图,跳过本次操作')
                logger.warning(f"[{task_id}] 无法获取屏幕截图,跳过本次操作")
                return True  # 继续执行,等待下次

            # 提取base64数据
            base64_data = latest_frame.split('FRAME:')[1]
            logger.debug(f"[{task_id}] 获取到屏幕图像数据,base64 长度: {len(base64_data)}")

            # 调用随机测试API获取操作步骤
            # 将dict列表转换为HistoryOperation对象列表
            from models.schemas import HistoryOperation
            history_ops = [
                HistoryOperation(
                    page_name=op.get('page_name', ''),
                    element_name=op.get('element_name', ''),
                    step_type=op.get('step_type', ''),
                    coordinates=op.get('coordinates', {}),
                    timestamp=op.get('timestamp', 0)
                )
                for op in history_operations[:3]  # 最多保留3条历史操作
            ]
            request = RandomTestScreenRequest(
                image_base64=base64_data,
                history_operations=history_ops
            )
            logger.debug(f"[{task_id}] 调用 api_random_test_screen...")
            response = await api_random_test_screen(request)
            logger.debug(f"[{task_id}] api_random_test_screen 响应: success={response.get('success')}, step={response.get('step')}")

            if not response.get('success'):
                error_msg = response.get('error', '未知错误')
                await self._add_log(task_id, 'error', f'获取随机测试步骤失败: {error_msg}')
                logger.error(f"[{task_id}] 获取随机测试步骤失败: {error_msg}")
                settings = await self._get_test_settings()
                if settings.get('exitOnError', False):
                    return False
                return True

            # 解析返回的操作步骤
            step = response.get('step', {})
            if not step:
                await self._add_log(task_id, 'warning', '未获取到有效的操作步骤')
                logger.warning(f"[{task_id}] 未获取到有效的操作步骤")
                return True

            step_type = step.get('step_type', '').upper()
            coords = step.get('coordinates', {})
            logger.info(f"[{task_id}] 执行操作: {step_type}, 坐标: {coords}")

            # 执行操作
            operation_id = str(uuid.uuid4())
            self.operation_manager.create_operation(operation_id)
            start_time = datetime.now()

            if step_type == 'CLICK':
                # 将坐标从1000×1000转换为4000×3000
                x = int(coords.get('x', 0) * 4000 / 1000)
                y = int(coords.get('y', 0) * 3000 / 1000)
                message = f"CLICK:{x},{y}:{operation_id}"
                logger.info(f"[{task_id}] 发送 CLICK 消息: {message}")
                success = await self.connection_manager.broadcast_to_agents(message)
            elif step_type == 'DOUBLE_CLICK':
                x = int(coords.get('x', 0) * 4000 / 1000)
                y = int(coords.get('y', 0) * 3000 / 1000)
                message = f"DOUBLE_CLICK:{x},{y}:{operation_id}"
                logger.info(f"[{task_id}] 发送 DOUBLE_CLICK 消息: {message}")
                success = await self.connection_manager.broadcast_to_agents(message)
            elif step_type == 'SWIPE':
                x1 = int(coords.get('x1', 0) * 4000 / 1000)
                y1 = int(coords.get('y1', 0) * 3000 / 1000)
                x2 = int(coords.get('x2', 0) * 4000 / 1000)
                y2 = int(coords.get('y2', 0) * 3000 / 1000)
                message = f"SWIPE:{x1},{y1},{x2},{y2}:{operation_id}"
                logger.info(f"[{task_id}] 发送 SWIPE 消息: {message}")
                success = await self.connection_manager.broadcast_to_agents(message)
            else:
                await self._add_log(task_id, 'warning', f'未知的操作类型: {step_type}')
                logger.warning(f"[{task_id}] 未知的操作类型: {step_type}")
                return True

            logger.info(f"[{task_id}] broadcast_to_agents 返回: {success}")

            if not success:
                await self._add_log(task_id, 'error', f'操作失败 [{step_type.lower()}]: 没有可用的agent连接')
                logger.error(f"[{task_id}] 操作失败 [{step_type.lower()}]: 没有可用的agent连接")
                settings = await self._get_test_settings()
                if settings.get('exitOnError', False):
                    return False
                return True

            # 等待操作完成
            logger.debug(f"[{task_id}] 等待操作完成...")
            result = await self.operation_manager.wait_for_operation(operation_id)
            end_time = datetime.now()
            duration = int((end_time - start_time).total_seconds() * 1000)

            logger.info(f"[{task_id}] 操作完成: success={result.get('success')}, message={result.get('message')}, duration={duration}ms")

            if result["success"]:
                await self._add_log(task_id, 'success',
                    f'操作完成 [{step_type.lower()}]: {result["message"]} ({duration}ms)')

                # 构建步骤记录
                step_record = {
                    'page_name': step.get('page_name', ''),
                    'element_name': step.get('element', ''),
                    'element': step.get('element', ''),
                    'step_type': step_type,
                    'coordinates': coords,
                    'timestamp': int(datetime.now().timestamp() * 1000),
                    'duration_ms': duration
                }

                # 添加到所有步骤列表（用于保存到数据库）
                all_steps.append(step_record)

                # 添加到历史操作列表（用于AI分析上下文，最多保留3条）
                history_operations.append(step_record)
                if len(history_operations) > 3:
                    history_operations.pop(0)

                return True
            else:
                await self._add_log(task_id, 'error', f'操作失败 [{step_type.lower()}]: {result["message"]}')
                logger.error(f"[{task_id}] 操作失败 [{step_type.lower()}]: {result.get('message', '')}")
                settings = await self._get_test_settings()
                if settings.get('exitOnError', False):
                    return False
                return True

        except Exception as e:
            logger.error(f"[{task_id}] 执行随机测试步骤失败: {str(e)}", exc_info=True)
            await self._add_log(task_id, 'error', f'执行随机测试步骤失败: {str(e)}')
            settings = await self._get_test_settings()
            if settings.get('exitOnError', False):
                return False
            return True

    async def get_task_status(self, task_id: str) -> Optional[dict]:
        """获取任务状态（公开方法）"""
        return await self._get_task_status(task_id)

    async def get_task_logs(self, task_id: str, limit: int = 500) -> List[dict]:
        """获取任务日志"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(RandomTestLog)
                    .where(RandomTestLog.task_id == task_id)
                    .order_by(RandomTestLog.created_at.asc())
                    .limit(limit)
                )
                logs = result.scalars().all()

                return [
                    {
                        'id': log.id,
                        'task_id': task_id,
                        'log_level': log.log_level,
                        'message': log.message,
                        'created_at': log.created_at.isoformat()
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
                    select(RandomTestTask.task_id)
                    .order_by(RandomTestTask.created_at.desc())
                    .limit(1)
                )
                task_id = result.scalar_one_or_none()
                return task_id
        except Exception as e:
            logger.error(f"获取最近任务ID失败: {e}")
            return None

    async def clear_all_logs(self) -> bool:
        """删除所有随机测试日志"""
        try:
            async with get_db() as db:
                # 先删除日志
                from sqlalchemy import delete
                await db.execute(delete(RandomTestLog))
                logger.info("所有随机测试日志已清空")
                return True
        except Exception as e:
            logger.error(f"清空随机测试日志失败: {e}")
            return False

    async def cancel_task(self, task_id: str) -> bool:
        """取消任务"""
        try:
            from sqlalchemy import text
            # 更新数据库状态并递增执行次数
            async with get_db() as db:
                await db.execute(
                    text("""
                        UPDATE random_test_tasks
                        SET status = 'cancelled',
                            completed_at = NOW(),
                            total_executions = total_executions + 1,
                            updated_at = NOW()
                        WHERE task_id = :task_id
                        AND status IN ('pending', 'running')
                    """),
                    {"task_id": task_id}
                )

            # 取消后台任务
            if task_id in self.running_tasks:
                task = self.running_tasks[task_id]
                task.cancel()
                del self.running_tasks[task_id]

            await self._add_log(task_id, 'warning', '随机测试任务已取消')
            logger.info(f"[{task_id}] 随机测试任务已取消")
            return True
        except Exception as e:
            logger.error(f"取消任务失败: {e}")
            return False

    async def create_task(
        self,
        mode: str,
        duration: Optional[int],
        steps: Optional[int],
        black_screen_check_interval: int,
        description: Optional[str] = None
    ) -> str:
        """创建任务（仅保存，不执行）"""
        try:
            # 自动生成任务名称
            task_counter = await self._get_next_task_counter()
            if mode == 'duration':
                name = f"随机测试-时长模式-{duration}分钟-#{task_counter:03d}"
            else:
                name = f"随机测试-步数模式-{steps}步-#{task_counter:03d}"

            task_id = f"random_test_{uuid.uuid4().hex[:16]}"

            async with get_db() as db:
                task = RandomTestTask(
                    task_id=task_id,
                    name=name,
                    description=description,
                    mode=mode,
                    duration=duration,
                    steps=steps,
                    black_screen_check_interval=black_screen_check_interval,
                    status='saved',
                    total_executions=0,
                    current_steps=0
                )
                db.add(task)
                # Flush to ensure the task is inserted
                await db.flush()

            logger.info(f"随机测试任务已创建: {task_id}, name={name}")
            return task_id
        except Exception as e:
            logger.error(f"创建随机测试任务失败: {e}")
            raise

    async def get_tasks(
        self,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None
    ) -> dict:
        """获取任务列表"""
        try:
            from sqlalchemy import func

            async with get_db() as db:
                query = select(RandomTestTask)

                if search:
                    query = query.where(RandomTestTask.name.ilike(f"%{search}%"))

                # 获取总数
                count_subquery = query.subquery()
                count_query = select(func.count()).select_from(count_subquery)
                total_result = await db.execute(count_query)
                total = total_result.scalar() or 0

                # 分页查询
                query = query.order_by(RandomTestTask.created_at.desc())
                query = query.offset((page - 1) * page_size).limit(page_size)
                result = await db.execute(query)
                tasks = result.scalars().all()

                return {
                    'tasks': [self._task_to_dict(task) for task in tasks],
                    'total': total,
                    'page': page,
                    'page_size': page_size
                }
        except Exception as e:
            logger.error(f"获取任务列表失败: {e}")
            return {'tasks': [], 'total': 0, 'page': page, 'page_size': page_size}

    async def get_task_detail(self, task_id: str) -> Optional[dict]:
        """获取任务详情"""
        try:
            from sqlalchemy import text

            async with get_db() as db:
                # 使用原始 SQL 查询以绕过 ORM 缓存，确保获取最新数据
                query = text("""
                    SELECT
                        task_id, name, description, mode, duration, steps,
                        black_screen_check_interval, status, total_executions,
                        current_steps, started_at, completed_at, last_execution_at,
                        error_message, created_at, updated_at, last_execution_steps,
                        replay_status, replay_current_step, replay_total_steps
                    FROM random_test_tasks
                    WHERE task_id = :task_id
                """)
                result = await db.execute(query, {"task_id": task_id})
                row = result.fetchone()

                if row:
                    # 将数据库行转换为字典
                    detail = {
                        'task_id': row[0],
                        'name': row[1],
                        'description': row[2],
                        'mode': row[3],
                        'duration': row[4],
                        'steps': row[5],
                        'black_screen_check_interval': row[6],
                        'status': row[7],
                        'total_executions': row[8],
                        'current_steps': row[9],
                        'started_at': row[10].isoformat() if row[10] else None,
                        'completed_at': row[11].isoformat() if row[11] else None,
                        'last_execution_at': row[12].isoformat() if row[12] else None,
                        'error_message': row[13],
                        'created_at': row[14].isoformat() if row[14] else None,
                        'updated_at': row[15].isoformat() if row[15] else None,
                        'replay_status': row[17],
                        'replay_current_step': row[18],
                        'replay_total_steps': row[19]
                    }

                    # 解析步骤记录
                    if row[16]:  # last_execution_steps
                        try:
                            detail['last_execution_steps'] = json.loads(row[16])
                        except:
                            detail['last_execution_steps'] = []
                    else:
                        detail['last_execution_steps'] = []

                    return detail
                return None
        except Exception as e:
            logger.error(f"获取任务详情失败: {e}", exc_info=True)
            return None

    async def delete_task(self, task_id: str) -> bool:
        """删除任务"""
        try:
            from sqlalchemy import delete

            async with get_db() as db:
                # 先检查是否有正在运行的任务
                result = await db.execute(
                    select(RandomTestTask.status)
                    .where(RandomTestTask.task_id == task_id)
                )
                status = result.scalar_one_or_none()

                if status in ['running', 'pending']:
                    raise ValueError("无法删除正在运行的任务")

                # 删除任务（级联删除日志）
                await db.execute(
                    delete(RandomTestTask).where(RandomTestTask.task_id == task_id)
                )

            logger.info(f"随机测试任务已删除: {task_id}")
            return True
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"删除任务失败: {e}")
            return False

    async def execute_task(self, task_id: str) -> str:
        """执行已保存的任务"""
        try:
            # 获取任务配置
            async with get_db() as db:
                result = await db.execute(
                    select(RandomTestTask).where(RandomTestTask.task_id == task_id)
                )
                task = result.scalar_one_or_none()

                if not task:
                    raise ValueError("任务不存在")

                if task.status == 'running':
                    raise ValueError("任务正在运行中")

                # 检查是否有其他任务正在运行
                if self.running_tasks:
                    raise ValueError("有任务正在运行中，请等待完成后再试")

            # 直接启动任务，重用原任务ID
            await self.start_task(
                mode=task.mode,
                duration=task.duration,
                steps=task.steps,
                black_screen_check_interval=task.black_screen_check_interval,
                task_id=task_id,  # 重用原任务ID
                name=task.name     # 重用原任务名称
            )

            logger.info(f"任务已开始执行: {task_id}")
            return task_id
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"执行任务失败: {e}")
            raise

    async def replay_steps(
        self,
        task_id: str,
        from_step: int = 0,
        stop_on_error: bool = False
    ) -> str:
        """复现历史步骤"""
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(RandomTestTask.last_execution_steps)
                    .where(RandomTestTask.task_id == task_id)
                )
                steps_json = result.scalar_one_or_none()

                if not steps_json:
                    raise ValueError("没有可复现的步骤记录")

                steps = json.loads(steps_json)

                if from_step >= len(steps):
                    raise ValueError(f"起始步骤超出范围，共 {len(steps)} 步")

                # 先在数据库中初始化复现状态，这样前端可以立即看到
                actual_steps = steps[from_step:]
                result = await db.execute(
                    update(RandomTestTask)
                    .where(RandomTestTask.task_id == task_id)
                    .values(
                        replay_status='running',
                        replay_current_step=0,
                        replay_total_steps=len(actual_steps)
                    )
                )
                # get_db() 会在退出时自动 commit

            # 创建复现任务
            replay_id = f"replay_{uuid.uuid4().hex[:8]}"

            # 启动后台任务执行步骤
            task = asyncio.create_task(
                self._execute_replay(task_id, replay_id, actual_steps, stop_on_error)
            )
            self.running_tasks[replay_id] = task

            await self._add_log(task_id, 'info', f'开始复现步骤，从第 {from_step + 1} 步开始')

            return replay_id
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"复现步骤失败: {e}")
            raise

    async def _execute_replay(
        self,
        task_id: str,
        replay_id: str,
        steps: List[dict],
        stop_on_error: bool
    ):
        """执行复现步骤（后台运行）"""
        try:
            # 尝试获取机器人锁
            if self.robot_lock_manager:
                task_info = {
                    "task_id": replay_id,
                    "name": f"复现任务-{task_id[:8]}",
                    "page": "随机测试复现",
                    "page_path": "/bus-pressure-test"
                }

                lock_acquired = await self.robot_lock_manager.acquire_lock(
                    task_type="random_test_replay",
                    task_info=task_info
                )

                if not lock_acquired:
                    current_lock = self.robot_lock_manager.get_lock_status()
                    holder_info = current_lock.get("task_info", {})
                    await self._add_log(task_id, 'error',
                        f"无法启动复现：{holder_info.get('page', '未知页面')} "
                        f"任务 '{holder_info.get('name', current_lock.get('lock_holder', ''))}' "
                        f"正在执行中")
                    return

            await self._add_log(task_id, 'info', f'复现任务开始，共 {len(steps)} 步')

            for idx, step in enumerate(steps):
                # 更新当前执行的步骤
                async with get_db() as db:
                    result = await db.execute(
                        update(RandomTestTask)
                        .where(RandomTestTask.task_id == task_id)
                        .values(replay_current_step=idx)
                    )
                    # get_db() 会在退出时自动 commit
                try:
                    step_type = step.get('step_type', '').upper()

                    # 黑屏检测步骤：执行检测但不发送机器人命令
                    if step_type == 'BLACK_SCREEN_CHECK':
                        is_normal = await self._check_black_screen(task_id)
                        if is_normal:
                            await self._add_log(task_id, 'success',
                                f'复现步骤 {idx + 1}/{len(steps)}: 黑屏检测 - 屏幕正常')
                        else:
                            await self._add_log(task_id, 'warning',
                                f'复现步骤 {idx + 1}/{len(steps)}: 黑屏检测 - 检测到黑屏或异常')
                            if stop_on_error:
                                return
                        # 等待一段时间后继续
                        await asyncio.sleep(1)
                        continue

                    coords = step.get('coordinates', {})

                    # 创建操作
                    operation_id = str(uuid.uuid4())
                    self.operation_manager.create_operation(operation_id)

                    if step_type == 'CLICK':
                        x = int(coords.get('x', 0) * 4000 / 1000)
                        y = int(coords.get('y', 0) * 3000 / 1000)
                        message = f"CLICK:{x},{y}:{operation_id}"
                    elif step_type == 'DOUBLE_CLICK':
                        x = int(coords.get('x', 0) * 4000 / 1000)
                        y = int(coords.get('y', 0) * 3000 / 1000)
                        message = f"DOUBLE_CLICK:{x},{y}:{operation_id}"
                    elif step_type == 'SWIPE':
                        x1 = int(coords.get('x1', 0) * 4000 / 1000)
                        y1 = int(coords.get('y1', 0) * 3000 / 1000)
                        x2 = int(coords.get('x2', 0) * 4000 / 1000)
                        y2 = int(coords.get('y2', 0) * 3000 / 1000)
                        message = f"SWIPE:{x1},{y1},{x2},{y2}:{operation_id}"
                    else:
                        await self._add_log(task_id, 'warning', f'未知操作类型: {step_type}')
                        if stop_on_error:
                            return
                        continue

                    # 发送操作
                    success = await self.connection_manager.broadcast_to_agents(message)
                    if not success:
                        await self._add_log(task_id, 'error', '操作失败：没有可用的agent连接')
                        if stop_on_error:
                            return
                        continue

                    # 等待操作完成
                    result = await self.operation_manager.wait_for_operation(operation_id, timeout=30)
                    if result["success"]:
                        await self._add_log(task_id, 'success',
                            f'复现步骤 {idx + 1}/{len(steps)}: {step_type.lower()} 成功')
                    else:
                        await self._add_log(task_id, 'error',
                            f'复现步骤 {idx + 1}/{len(steps)}: {step_type.lower()} 失败 - {result.get("message")}')
                        if stop_on_error:
                            return

                    # 等待一段时间后继续
                    await asyncio.sleep(1)

                except Exception as e:
                    logger.error(f"[{task_id}] 复现步骤 {idx + 1} 失败: {e}", exc_info=True)
                    await self._add_log(task_id, 'error', f'复现步骤 {idx + 1} 失败: {str(e)}')
                    if stop_on_error:
                        return

            await self._add_log(task_id, 'success', f'复现完成，共执行 {len(steps)} 步')
            logger.info(f"[{task_id}] 复现完成，共 {len(steps)} 步")

        except Exception as e:
            logger.error(f"[{task_id}] 复现任务失败: {e}", exc_info=True)
            await self._add_log(task_id, 'error', f'复现任务失败: {str(e)}')
        finally:
            # 释放机器人锁（使用replay_id）
            if self.robot_lock_manager:
                await self.robot_lock_manager.release_lock(replay_id)

            # 清理复现状态
            async with get_db() as db:
                await db.execute(
                    update(RandomTestTask)
                    .where(RandomTestTask.task_id == task_id)
                    .values(replay_status='idle')
                )
                await db.commit()

            # 从运行任务列表中移除
            if replay_id in self.running_tasks:
                del self.running_tasks[replay_id]

    async def cancel_replay(self, task_id: str) -> bool:
        """停止复现任务"""
        try:
            # 查找正在运行的复现任务
            running_replay_id = None
            for rid, task in self.running_tasks.items():
                if rid.startswith('replay_'):
                    running_replay_id = rid
                    break

            if not running_replay_id:
                # 检查数据库中是否有正在运行的复现任务
                async with get_db() as db:
                    result = await db.execute(
                        select(RandomTestTask.replay_status)
                        .where(RandomTestTask.task_id == task_id)
                    )
                    replay_status = result.scalar_one_or_none()
                    if replay_status != 'running':
                        return False

            # 取消后台任务
            if running_replay_id and running_replay_id in self.running_tasks:
                task = self.running_tasks[running_replay_id]
                task.cancel()
                del self.running_tasks[running_replay_id]

            # 释放机器人锁（使用 replay_id）
            if self.robot_lock_manager and running_replay_id:
                await self.robot_lock_manager.release_lock(running_replay_id)

            # 更新数据库状态
            async with get_db() as db:
                await db.execute(
                    update(RandomTestTask)
                    .where(RandomTestTask.task_id == task_id)
                    .values(replay_status='idle')
                )
                await db.commit()

            await self._add_log(task_id, 'warning', '复现任务已停止')
            logger.info(f"[{task_id}] 复现任务已停止")
            return True
        except Exception as e:
            logger.error(f"停止复现任务失败: {e}")
            return False

    def _task_to_dict(self, task: RandomTestTask) -> dict:
        """将任务对象转换为字典"""
        return {
            'task_id': task.task_id,
            'name': task.name,
            'description': task.description,
            'mode': task.mode,
            'duration': task.duration,
            'steps': task.steps,
            'black_screen_check_interval': task.black_screen_check_interval,
            'status': task.status,
            'total_executions': task.total_executions,
            'current_steps': task.current_steps,
            'started_at': task.started_at.isoformat() if task.started_at else None,
            'completed_at': task.completed_at.isoformat() if task.completed_at else None,
            'last_execution_at': task.last_execution_at.isoformat() if task.last_execution_at else None,
            'error_message': task.error_message,
            'created_at': task.created_at.isoformat(),
            'updated_at': task.updated_at.isoformat(),
            'last_execution_steps': json.loads(task.last_execution_steps) if task.last_execution_steps else [],
            'replay_status': task.replay_status,
            'replay_current_step': task.replay_current_step,
            'replay_total_steps': task.replay_total_steps
        }

    async def _get_next_task_counter(self) -> int:
        """获取下一个任务编号"""
        try:
            from sqlalchemy import func

            async with get_db() as db:
                # 统计今天的任务数量
                result = await db.execute(
                    select(func.count()).select_from(RandomTestTask)
                )
                count = result.scalar() or 0
                return count + 1
        except Exception as e:
            logger.error(f"获取任务编号失败: {e}")
            return 1
