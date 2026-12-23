"""屏幕识别任务队列管理器（in-memory）"""
import asyncio
import base64
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from queue import Empty, Queue
from typing import Dict, Literal, Optional

from .teaching_manager import TeachingManager


def _get_screen_utils():
    """延迟导入 screen_utils 以避免循环导入"""
    from utils.screen_utils import identify_screen
    return identify_screen

logger = logging.getLogger(__name__)


TaskType = Literal["initial", "step"]


@dataclass
class ScreenIdentificationTask:
    """屏幕识别任务"""

    task_type: TaskType  # "initial" 或 "step"
    session_id: str
    image_base64: str
    step_index: Optional[int] = None
    created_at: datetime = datetime.now()


class ScreenIdentificationManager:
    """屏幕识别任务队列（内存队列 + 后台线程处理）

    设计目标：
    - 仅用于示教录制过程中的屏幕识别（初始状态 + 每一步）
    - 使用内存队列和单独线程，将耗时的 AI 识别从 HTTP 请求链路中移除
    - 避免前端频繁调用 /api/identify_screen 导致请求阻塞
    """

    def __init__(self, teaching_manager: TeachingManager):
        self._teaching_manager = teaching_manager
        self._queue: "Queue[ScreenIdentificationTask]" = Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._stop_flag = False
        self._lock = threading.Lock()
        # 每个 session 待处理任务计数（用于在 stop 时等待本会话任务完成）
        self._pending_by_session: Dict[str, int] = {}
        self._cond = threading.Condition(self._lock)

    # 对外接口 ------------------------------------------------------------
    def enqueue_initial_screen(
        self,
        session_id: str,
        image_base64: str,
    ) -> None:
        """加入"初始屏幕状态"识别任务"""
        # 记录接收到的数据长度和前100字符
        logger.info(
            "入队初始屏幕识别任务: session_id=%s, base64长度=%d, 前100字符=%s",
            session_id,
            len(image_base64) if image_base64 else 0,
            image_base64[:100] if image_base64 else 'None'
        )
        task = ScreenIdentificationTask(
            task_type="initial",
            session_id=session_id,
            image_base64=image_base64,
        )
        with self._lock:
            self._queue.put(task)
            self._pending_by_session[session_id] = (
                self._pending_by_session.get(session_id, 0) + 1
            )
            pending = self._pending_by_session[session_id]
        logger.info(
            "已加入初始屏幕识别任务: session_id=%s, 队列长度=%d, 本会话待处理=%d",
            session_id,
            self._queue.qsize(),
            pending,
        )

    def enqueue_step_screen(
        self,
        session_id: str,
        step_index: int,
        image_base64: str,
    ) -> None:
        """加入某一步骤的屏幕识别任务"""
        # 记录接收到的数据长度和前100字符
        logger.info(
            "入队步骤屏幕识别任务: session_id=%s, step_index=%d, base64长度=%d, 前100字符=%s",
            session_id,
            step_index,
            len(image_base64) if image_base64 else 0,
            image_base64[:100] if image_base64 else 'None'
        )
        task = ScreenIdentificationTask(
            task_type="step",
            session_id=session_id,
            step_index=step_index,
            image_base64=image_base64,
        )
        with self._lock:
            self._queue.put(task)
            self._pending_by_session[session_id] = (
                self._pending_by_session.get(session_id, 0) + 1
            )
            pending = self._pending_by_session[session_id]
        logger.info(
            "已加入步骤屏幕识别任务: session_id=%s, step_index=%d, 队列长度=%d, 本会话待处理=%d",
            session_id,
            step_index,
            self._queue.qsize(),
            pending,
        )

    def start_worker(self) -> None:
        """启动后台 worker 线程"""
        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive():
                logger.warning("屏幕识别 worker 已在运行，忽略重复启动")
                return

            self._stop_flag = False
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name="ScreenIdentificationWorker",
                daemon=True,
            )
            self._worker_thread.start()
            logger.info("屏幕识别 worker 线程已启动")

    def stop_worker(self) -> None:
        """停止后台 worker 线程"""
        with self._lock:
            self._stop_flag = True
            if self._worker_thread and self._worker_thread.is_alive():
                self._worker_thread.join(timeout=5)
                logger.info("屏幕识别 worker 线程已停止")

    def get_queue_size(self) -> int:
        """获取当前队列长度（仅用于监控/调试）"""
        return self._queue.qsize()

    def wait_for_session(self, session_id: str, timeout: float | None = None) -> None:
        """阻塞等待指定 session 的所有识别任务完成（用于 stop 之前）

        注意：这是一个同步阻塞方法，调用方应避免传入过大的 timeout。
        """
        end_time = None if timeout is None else time.time() + timeout

        with self._lock:
            while self._pending_by_session.get(session_id, 0) > 0:
                if timeout is None:
                    self._cond.wait()
                else:
                    remaining = (end_time - time.time()) if end_time is not None else None
                    if remaining is not None and remaining <= 0:
                        break
                    self._cond.wait(timeout=remaining)

            # 至少在当前时刻，本 session 已无待处理任务
            logger.info(
                "wait_for_session 结束: session_id=%s, 剩余待处理=%d",
                session_id,
                self._pending_by_session.get(session_id, 0),
            )

    # 内部实现 ------------------------------------------------------------
    def _worker_loop(self) -> None:
        logger.info("屏幕识别 worker 主循环开始运行")

        while not self._stop_flag:
            try:
                try:
                    task = self._queue.get(timeout=1.0)
                except Empty:
                    continue

                # 在线程中运行异步识别逻辑
                asyncio.run(self._process_task(task))
                self._queue.task_done()

            except Exception as e:  # pragma: no cover - 仅日志
                logger.error("处理屏幕识别任务时发生异常: %s", e, exc_info=True)

        logger.info("屏幕识别 worker 主循环已退出")

    async def _process_task(self, task: ScreenIdentificationTask) -> None:
        """处理单个任务：调用 identify_screen，并更新 TeachingManager 中的状态"""
        logger.info(
            "开始处理屏幕识别任务: type=%s, session_id=%s, step_index=%s",
            task.task_type,
            task.session_id,
            task.step_index,
        )

        try:
            image_bytes = base64.b64decode(task.image_base64)

            # 延迟导入 identify_screen
            identify_screen = _get_screen_utils()

            # 重用 /api/identify_screen 中的重试逻辑
            max_attempts = 3
            screen_content: Optional[str] = None

            for attempt in range(max_attempts):
                screen_content = await identify_screen(image_bytes)

                if screen_content and "unknown" in screen_content.lower():
                    if attempt < max_attempts - 1:
                        logger.warning(
                            "屏幕识别返回 unknown，第 %d 次尝试，将重试... session_id=%s, step_index=%s",
                            attempt + 1,
                            task.session_id,
                            task.step_index,
                        )
                        continue
                    else:
                        logger.error(
                            "屏幕识别三次尝试均返回 unknown: session_id=%s, step_index=%s",
                            task.session_id,
                            task.step_index,
                        )
                        screen_content = None
                        break
                else:
                    # 成功识别
                    break

            # 将识别结果转换为 screen_state（dict 或 str）
            screen_state = None
            if screen_content:
                try:
                    screen_state = json.loads(screen_content)
                except json.JSONDecodeError:
                    screen_state = screen_content

            # 根据任务类型更新 TeachingManager 中的数据
            if task.task_type == "initial":
                success = self._teaching_manager.update_initial_screen_state(
                    task.session_id,
                    screen_state if isinstance(screen_state, dict) else None,
                )
                if success:
                    logger.info(
                        "初始屏幕状态已更新: session_id=%s", task.session_id
                    )
                else:
                    logger.error(
                        "更新初始屏幕状态失败: session_id=%s", task.session_id
                    )

            elif task.task_type == "step" and task.step_index is not None:
                success = self._teaching_manager.update_teaching_step(
                    task.session_id,
                    task.step_index,
                    screen_state if isinstance(screen_state, dict) else None,
                )
                if success:
                    logger.info(
                        "步骤屏幕状态已更新: session_id=%s, step_index=%d",
                        task.session_id,
                        task.step_index,
                    )
                else:
                    logger.error(
                        "更新步骤屏幕状态失败: session_id=%s, step_index=%d",
                        task.session_id,
                        task.step_index,
                    )

        except Exception as e:  # pragma: no cover - 仅日志
            logger.error(
                "处理屏幕识别任务失败: session_id=%s, step_index=%s, error=%s",
                task.session_id,
                task.step_index,
                e,
                exc_info=True,
            )
        finally:
            # 无论成功与否，任务已处理完，更新待处理计数
            with self._lock:
                if task.session_id in self._pending_by_session:
                    self._pending_by_session[task.session_id] -= 1
                    if self._pending_by_session[task.session_id] <= 0:
                        self._pending_by_session.pop(task.session_id, None)
                self._cond.notify_all()
