"""异步验证管理器 - 使用 SQLAlchemy ORM 重构版"""
import asyncio
import ast
import base64
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

from agno.media import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql import func

from config.settings import DATABASE_URL, VERIFICATION_IMAGES_DIR
from database import get_db
from database.models.async_verification import AsyncVerificationQueue, PressureTestStatus
from models.schemas import AsyncVerificationStatus

logger = logging.getLogger(__name__)


class AsyncVerificationManager:
    """异步验证管理器"""

    def __init__(self):
        self.images_dir = str(VERIFICATION_IMAGES_DIR)
        self.verification_thread: Optional[threading.Thread] = None
        self.stop_verification = False
        # 后台线程专用的数据库引擎和会话工厂（初始化为 None，在需要时创建）
        self._worker_engine = None
        self._worker_session = None

        # 确保图片目录存在
        if not os.path.exists(self.images_dir):
            os.makedirs(self.images_dir)
            logger.info(f"[AsyncVerificationManager] 创建图片目录: {self.images_dir}")
    
    def _get_worker_db_session(self):
        """为后台线程创建独立的数据库会话工厂"""
        if self._worker_engine is None:
            # 将 postgresql:// 转换为 postgresql+asyncpg://
            if DATABASE_URL.startswith("postgresql://"):
                async_database_url = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
            else:
                async_database_url = DATABASE_URL
            
            # 为后台线程创建独立的引擎
            self._worker_engine = create_async_engine(
                async_database_url,
                echo=False,
                pool_size=5,  # 后台线程使用较小的连接池
                max_overflow=10,
                pool_pre_ping=True,
                pool_recycle=3600,
            )
            self._worker_session = async_sessionmaker(
                self._worker_engine,
                expire_on_commit=False,
                autocommit=False,
                autoflush=False,
            )
            logger.debug("[AsyncVerificationManager] 已为后台线程创建独立的数据库引擎")
        return self._worker_session
    
    @asynccontextmanager
    async def _get_worker_db(self):
        """获取后台线程专用的数据库会话"""
        session_factory = self._get_worker_db_session()
        if session_factory is None:
            raise RuntimeError("数据库会话工厂未初始化")
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    async def add_verification_task(
        self,
        pressure_test_id: str,
        step_index: int,
        image_base64: str,
        expected_screen_state: dict,
    ) -> bool:
        """添加验证任务到队列"""
        log_prefix = f"[AsyncVerificationManager::{pressure_test_id}]"
        try:
            logger.info(f"{log_prefix} 添加验证任务, 步骤 {step_index}")

            # 保存图片到本地
            image_filename = f"{pressure_test_id}_{step_index}_{int(time.time())}.jpg"
            image_path = os.path.join(self.images_dir, image_filename)

            # 解码并保存图片
            image_data = base64.b64decode(image_base64)
            with open(image_path, "wb") as f:
                f.write(image_data)
            logger.debug(f"{log_prefix} 图片已保存: {image_path}")

            # 添加到数据库队列
            async with get_db() as db:
                # 创建验证任务
                new_task = AsyncVerificationQueue(
                    pressure_test_id=pressure_test_id,
                    step_index=step_index,
                    image_path=image_path,
                    expected_screen_state=expected_screen_state,
                    status="pending",
                )
                db.add(new_task)

                # 初始化压力测试状态（如果不存在）
                # 使用 on_conflict_do_nothing 模拟 ON CONFLICT DO NOTHING
                status_result = await db.execute(
                    select(PressureTestStatus).where(
                        PressureTestStatus.pressure_test_id == pressure_test_id
                    )
                )
                existing_status = status_result.scalar_one_or_none()

                if not existing_status:
                    new_status = PressureTestStatus(
                        pressure_test_id=pressure_test_id, has_failure=False
                    )
                    db.add(new_status)
                    logger.debug(f"{log_prefix} 初始化压力测试状态")

            logger.info(
                f"{log_prefix} 验证任务已添加到队列, 步骤 {step_index}, 图片: {image_path}"
            )
            return True
        except Exception as e:
            logger.error(f"{log_prefix} 添加验证任务失败: {e}", exc_info=True)
            return False

    async def get_pressure_test_status(
        self, pressure_test_id: str
    ) -> AsyncVerificationStatus:
        """获取压力测试的验证状态"""
        log_prefix = f"[AsyncVerificationManager::{pressure_test_id}]"
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(PressureTestStatus).where(
                        PressureTestStatus.pressure_test_id == pressure_test_id
                    )
                )
                status = result.scalar_one_or_none()

                if status:
                    logger.debug(
                        f"{log_prefix} 获取状态成功: has_failure={status.has_failure}"
                    )
                    return AsyncVerificationStatus(
                        pressure_test_id=pressure_test_id,
                        has_failure=status.has_failure,
                        failed_step_index=status.failed_step_index,
                        failure_message=status.failure_message,
                    )
                else:
                    logger.debug(f"{log_prefix} 状态不存在，返回默认值")
                    return AsyncVerificationStatus(
                        pressure_test_id=pressure_test_id, has_failure=False
                    )
        except Exception as e:
            logger.error(f"{log_prefix} 获取压力测试状态失败: {e}", exc_info=True)
            return AsyncVerificationStatus(
                pressure_test_id=pressure_test_id, has_failure=False
            )

    def start_verification_worker(self):
        """启动验证工作线程"""
        if self.verification_thread is None or not self.verification_thread.is_alive():
            self.stop_verification = False
            self.verification_thread = threading.Thread(target=self._verification_worker)
            self.verification_thread.daemon = True
            self.verification_thread.start()
            logger.info("[AsyncVerificationManager] 验证工作线程已启动")

    def stop_verification_worker(self):
        """停止验证工作线程"""
        logger.info("[AsyncVerificationManager] 正在停止验证工作线程...")
        self.stop_verification = True
        if self.verification_thread:
            self.verification_thread.join(timeout=5)
            if self.verification_thread.is_alive():
                logger.warning("[AsyncVerificationManager] 验证工作线程未能在5秒内停止")
            else:
                logger.info("[AsyncVerificationManager] 验证工作线程已停止")
        
        # 关闭后台线程专用的数据库引擎
        if self._worker_engine:
            try:
                # 在后台线程的事件循环中关闭引擎
                # 由于线程可能已经停止，我们需要创建一个临时事件循环来关闭引擎
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(self._worker_engine.dispose())
                    logger.debug("[AsyncVerificationManager] 后台数据库引擎已关闭")
                finally:
                    loop.close()
            except Exception as e:
                logger.error(f"[AsyncVerificationManager] 关闭后台数据库引擎时出错: {e}")
            finally:
                self._worker_engine = None
                self._worker_session = None

    def _verification_worker(self):
        """验证工作线程主循环"""
        logger.debug("[AsyncVerificationManager] 验证工作线程主循环开始")
        # 为这个线程创建独立的事件循环
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
        try:
            while not self.stop_verification:
                try:
                    # 使用 run_until_complete 而不是 asyncio.run()
                    # 这样可以重用同一个事件循环
                    loop.run_until_complete(self._process_verification_queue())
                except Exception as e:
                    logger.error(
                        f"[AsyncVerificationManager] 验证工作线程异常: {e}", exc_info=True
                    )
                # 只有在没有停止信号时才等待
                if not self.stop_verification:
                    time.sleep(1)  # 每秒检查一次
        finally:
            # 清理事件循环
            try:
                # 取消所有待处理的任务
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                if pending:
                    for task in pending:
                        task.cancel()
                    # 等待所有任务完成（忽略取消异常）
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception as e:
                logger.error(f"[AsyncVerificationManager] 清理事件循环时出错: {e}")
            finally:
                try:
                    loop.close()
                except Exception as e:
                    logger.error(f"[AsyncVerificationManager] 关闭事件循环时出错: {e}")
        logger.debug("[AsyncVerificationManager] 验证工作线程主循环结束")

    async def _process_verification_queue(self):
        """处理验证队列"""
        try:
            # 使用后台线程专用的数据库会话
            async with self._get_worker_db() as db:
                # 获取待处理的任务
                result = await db.execute(
                    select(AsyncVerificationQueue)
                    .where(AsyncVerificationQueue.status == "pending")
                    .order_by(AsyncVerificationQueue.created_at.asc())
                    .limit(10)
                )
                pending_tasks = result.scalars().all()

                if pending_tasks:
                    logger.debug(
                        f"[AsyncVerificationManager] 找到 {len(pending_tasks)} 个待处理任务"
                    )

                for task in pending_tasks:
                    task_prefix = (
                        f"[AsyncVerificationManager::{task.pressure_test_id}::step{task.step_index}]"
                    )

                    # 检查该压力测试是否已经有失败记录
                    status_result = await db.execute(
                        select(PressureTestStatus.has_failure).where(
                            PressureTestStatus.pressure_test_id == task.pressure_test_id
                        )
                    )
                    has_failure = status_result.scalar_one_or_none()

                    if has_failure:
                        # 如果已经有失败，跳过后续验证
                        logger.info(
                            f"{task_prefix} 压力测试已有失败记录，取消此验证任务"
                        )
                        task.status = "cancelled"
                        task.processed_at = datetime.now()
                        continue

                    # 执行验证
                    await self._verify_single_task(db, task)

        except Exception as e:
            logger.error(
                f"[AsyncVerificationManager] 处理验证队列失败: {e}", exc_info=True
            )

    async def _verify_single_task(
        self, db: AsyncSession, task: AsyncVerificationQueue
    ):
        """验证单个任务"""
        task_prefix = (
            f"[AsyncVerificationManager::{task.pressure_test_id}::step{task.step_index}]"
        )

        # 需要从agents模块导入，避免循环导入
        from agents.screen_agents import screen_state_verify_agent

        try:
            # 标记为处理中
            logger.debug(f"{task_prefix} 开始验证任务")
            task.status = "processing"
            task.processed_at = datetime.now()

            # 读取图片
            with open(task.image_path, "rb") as f:
                image_bytes = f.read()
            logger.debug(f"{task_prefix} 读取图片成功: {task.image_path}")

            # 直接使用 Agno Agent
            detection_result = await screen_state_verify_agent.arun(
                f"分析以下内容是否与用户给定的图片和描述的屏幕状态一致：{task.expected_screen_state}",
                images=[Image(content=image_bytes)],
                detail="high",
                stream=False,
            )

            # 解析结果
            json_content = {}
            if detection_result and detection_result.content:
                try:
                    json_content = json.loads(detection_result.content)
                except json.JSONDecodeError:
                    try:
                        fixed_content = detection_result.content.replace("'", '"')
                        json_content = json.loads(fixed_content)
                    except json.JSONDecodeError:
                        try:
                            json_content = ast.literal_eval(detection_result.content)
                        except (ValueError, SyntaxError):
                            logger.warning(
                                f"{task_prefix} AI返回内容解析失败: {detection_result.content[:100]}"
                            )
                            json_content = {"success": False, "message": "AI返回内容解析失败"}

            is_consistent = json_content.get("success", False)

            if is_consistent:
                # 验证通过
                logger.info(f"{task_prefix} 验证通过")
                task.status = "completed"
                task.verification_result = json_content
            else:
                # 验证失败
                failure_message = json_content.get("message", "屏幕状态验证失败")
                logger.warning(
                    f"{task_prefix} 验证失败: {failure_message}, AI返回: {json_content}"
                )

                task.status = "failed"
                task.verification_result = json_content
                task.error_message = failure_message

                # 更新压力测试状态
                status_result = await db.execute(
                    select(PressureTestStatus).where(
                        PressureTestStatus.pressure_test_id == task.pressure_test_id
                    )
                )
                status = status_result.scalar_one_or_none()

                if status:
                    status.has_failure = True
                    status.failed_step_index = task.step_index
                    status.failure_message = failure_message
                    status.updated_at = datetime.now()
                    logger.info(
                        f"{task_prefix} 更新压力测试状态: has_failure=True, failed_step_index={task.step_index}"
                    )

        except Exception as e:
            # 处理异常
            logger.error(f"{task_prefix} 验证任务异常: {e}", exc_info=True)
            task.status = "error"
            task.error_message = str(e)
