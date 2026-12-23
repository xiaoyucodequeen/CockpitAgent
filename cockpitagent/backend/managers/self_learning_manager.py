"""自主学习（UOG探索）任务管理器

重构后：复用 UITARSTestManager 的 AI 测试架构 + CVExplorer 可插拔探索模块。
SelfLearningManager 仅作为薄包装层，负责：
- 启动/停止探索任务
- 获取机械臂锁
- WebSocket 广播进度
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Dict, Optional

from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager

logger = logging.getLogger(__name__)


# 探索指令（传给 AI 测试 Agent）
EXPLORATION_INSTRUCTION = """任务：构建车机 UI 的 UOG（Universal Operation Graph），发现车机系统的所有页面和导航关系。

探索优先级（广度优先）：
1. 全局 UI 结构：底部 Dock 栏、顶部状态栏、主页布局
2. 系统级功能入口：设置、导航、车辆控制、能源管理、全景影像、蓝牙电话、系统升级、应用管理
3. APP 内部结构：每个 APP 的主要功能页面

每次操作必须：
1. 判断当前页面是什么（截图中的内容）
2. 记录可交互元素（按钮、图标、列表项）
3. 执行操作后观察页面是否变化（新页面 or 状态变化）
4. 若页面变化，记录是从哪个页面跳转到哪个页面
5. 若连续 3 步在同一页面无新发现，回退并探索其他路径

优先发现：
- 新页面（从未见过的界面）
- 新导航关系（从 A 页面到 B 页面的跳转）
- 系统入口（设置、应用列表等全局导航）
- 状态变化（开关、滑动条、选项切换）

避免：
- 长时间停留在单个 APP 内部
- 无限滚动（列表上下滑动不视为新页面）
- 内容消费（看视频、听音乐、浏览图片）
- 重复点击已点过的元素
- 重复页面循环（A→B→A→B）

允许滑动：
- 应用列表页面：可左右滑动查看更多应用
- 设置页面：可上下滑动查看设置项
- 主页：可左右滑动切换背景（但这不算新页面）
- 列表页面：可上下滑动查看更多内容

导航常识：
- 底部 Dock 栏最左侧"主页图标"（小房子）可返回主页面
- 底部 Dock 栏最右侧"应用列表图标"（四个小方格）可打开应用列表
- 左上角"返回箭头"通常可返回上一页

终止条件：
- 当连续 10 步没有发现新页面或新导航关系时，调用 agent.done() 标记探索完成
"""


class SelfLearningManager:
    """自主学习探索任务管理器（薄包装层，复用 CVExplorer）"""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        operation_manager: OperationManager,
        db_session_factory,
        robot_lock_manager=None,
        uitars_test_manager=None,
        cv_explorer=None,
    ):
        self.connection_manager = connection_manager
        self.operation_manager = operation_manager
        self.db_session_factory = db_session_factory
        self.robot_lock_manager = robot_lock_manager
        self.uitars_test_manager = uitars_test_manager
        self.cv_explorer = cv_explorer
        self.running_tasks: Dict[str, asyncio.Task] = {}
        self.session_states: Dict[str, dict] = {}
        self._cancelled_sessions: set[str] = set()

    async def start_exploration(
        self,
        max_steps: int = 50,
        name: Optional[str] = None,
        device_id: str = "default",
    ) -> str:
        """启动自主学习探索任务"""
        if not getattr(self.connection_manager, "agent_connections", []):
            raise ValueError("Agent 未连接，无法启动 UOG 自动探索")
        if getattr(self.connection_manager, "latest_frame", None) is None:
            raise ValueError("尚未收到车机画面，请等待 Agent 相机画面连接后重试")

        session_id = f"sl_{uuid.uuid4().hex[:16]}"

        # 尝试获取机器人锁
        if self.robot_lock_manager:
            lock_acquired = await self.robot_lock_manager.acquire_lock(
                task_type="self_learning",
                task_info={
                    "task_id": session_id,
                    "name": name or "UOG 自动探索",
                    "page": "UOG 自动探索",
                    "page_path": "/self-learning",
                },
            )
            if not lock_acquired:
                current_lock = self.robot_lock_manager.get_lock_status()
                holder_info = current_lock.get("task_info", {})
                raise ValueError(
                    f"无法启动任务：{holder_info.get('page', '未知页面')} "
                    f"任务 '{holder_info.get('name', current_lock.get('lock_holder', ''))}' 正在执行中"
                )

        # 初始化状态
        self.session_states[session_id] = {
            "status": "running",
            "current_step": 0,
            "max_steps": max_steps,
            "name": name,
            "device_id": device_id,
            "new_pages": 0,
            "transitions": 0,
            "started_at": datetime.now().isoformat(),
        }

        # 广播启动消息
        await self._broadcast_progress(session_id, "started", {
            "message": name or "UOG 自动探索已启动",
            "max_steps": max_steps,
            "stats": {"steps": 0, "new_pages": 0, "transitions": 0},
        })

        # 创建后台任务
        task = asyncio.create_task(
            self._run_exploration(session_id, max_steps, device_id)
        )
        self.running_tasks[session_id] = task
        return session_id

    async def stop_exploration(self, session_id: str) -> bool:
        """停止探索任务"""
        self._cancelled_sessions.add(session_id)

        # 通知 CVExplorer 停止（如果存在）
        if self.cv_explorer:
            await self.cv_explorer.stop(session_id)

        # 通知 UITARSTestManager 取消
        if self.uitars_test_manager:
            self.uitars_test_manager.cancel_session(session_id)

        # 取消 asyncio Task
        if session_id in self.running_tasks:
            task = self.running_tasks[session_id]
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=10.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            del self.running_tasks[session_id]

        if session_id in self.session_states:
            self.session_states[session_id]["status"] = "cancelled"

        await self._broadcast_progress(session_id, "cancelled", {
            "message": "探索已停止",
            "stats": self._get_stats(session_id),
        })
        if self.robot_lock_manager:
            await self.robot_lock_manager.release_lock(session_id)
        return True

    async def get_status(self, session_id: str) -> Optional[dict]:
        """获取任务状态"""
        state = self.session_states.get(session_id)
        if state is None:
            return None

        payload = dict(state)
        if self.cv_explorer is not None:
            try:
                exploration_state = self.cv_explorer.state_summary(session_id)
            except KeyError:
                exploration_state = None
            if exploration_state is not None:
                payload["exploration_state"] = exploration_state
                payload["current_step"] = exploration_state.get(
                    "observation_count",
                    payload.get("current_step", 0),
                )
                payload["new_pages"] = len(
                    exploration_state.get("new_pages") or []
                )
                payload["transitions"] = len(
                    exploration_state.get("confirmed_transitions") or []
                )
        return payload

    async def check_clip_health(self) -> dict:
        return {"healthy": True}

    # ===== 内部方法 =====

    def _get_stats(self, session_id: str) -> dict:
        state = self.session_states.get(session_id, {})
        return {
            "steps": state.get("current_step", 0),
            "new_pages": state.get("new_pages", 0),
            "transitions": state.get("transitions", 0),
        }

    async def _query_uog_stats(self, device_id: str) -> dict:
        """从数据库查询 UOG 最新统计（SQLAlchemy 2.x select() 风格）"""
        try:
            from database.models.knowledge import KnowledgePage, KnowledgeElement, KnowledgeTransition
            from sqlalchemy import func, select
            async with self.db_session_factory() as db:
                page_count = await db.scalar(
                    select(func.count()).select_from(KnowledgePage)
                    .where(KnowledgePage.device_id == device_id)
                )
                element_count = await db.scalar(
                    select(func.count()).select_from(KnowledgeElement)
                    .where(KnowledgeElement.device_id == device_id)
                )
                transition_count = await db.scalar(
                    select(func.count()).select_from(KnowledgeTransition)
                    .where(KnowledgeTransition.device_id == device_id)
                )
                return {
                    "new_pages": page_count or 0,
                    "transitions": transition_count or 0,
                    "current_step": element_count or 0,
                }
        except Exception as e:
            logger.warning(f"查询 UOG 统计失败: {e}")
            return {"new_pages": 0, "transitions": 0, "current_step": 0}

    async def _run_exploration(self, session_id: str, max_steps: int, device_id: str):
        """后台执行探索：复用 UITARSTestManager + CVExplorer"""
        if self.uitars_test_manager is None:
            raise RuntimeError("UITARSTestManager 未注入，无法启动探索")

        try:
            await self._broadcast_progress(session_id, "step_start", {
                "message": "开始探索",
                "stats": self._get_stats(session_id),
            })

            # 如果 CVExplorer 存在，先启动它
            if self.cv_explorer:
                await self.cv_explorer.start(
                    device_id=device_id,
                    max_steps=max_steps,
                    session_id=session_id,
                    name=f"探索-{session_id}",
                )
                logger.info(f"[CVExplorer] 已启动探索 session={session_id}")

            # 调用 UITARSTestManager 执行探索任务
            # 启用 PSE 和局部上下文（Phase 3+ 集成）
            await self.uitars_test_manager.execute_test(
                instruction=EXPLORATION_INSTRUCTION,
                session_id=session_id,
                max_steps=max_steps,
                check_black_screen=False,
                enable_knowledge=False,   # 探索阶段不需要已有知识
                enable_safety=True,       # 保留安全门
                execution_mode="physical",
                noise_level_mm=0,
                task_type="exploration",
                device_id=device_id,
                enable_local_context=True,  # Phase 3: 启用局部上下文
                enable_pse=True,            # Phase 3: 启用 PSE
            )

            # 探索完成，从数据库查询最新统计
            stats = await self._query_uog_stats(device_id)
            self.session_states[session_id].update({"status": "completed", **stats})
            await self._broadcast_progress(session_id, "completed", {
                "message": "探索完成",
                "stats": self._get_stats(session_id),
            })

        except asyncio.CancelledError:
            stats = await self._query_uog_stats(device_id)
            self.session_states[session_id].update({"status": "cancelled", **stats})
            await self._broadcast_progress(session_id, "cancelled", {
                "message": "探索已取消",
                "stats": self._get_stats(session_id),
            })
        except Exception as e:
            logger.error(f"[{session_id}] 探索失败: {e}", exc_info=True)
            stats = await self._query_uog_stats(device_id)
            self.session_states[session_id].update({"status": "error", **stats})
            await self._broadcast_progress(session_id, "error", {
                "message": str(e),
                "stats": self._get_stats(session_id),
            })
        finally:
            if self.robot_lock_manager:
                await self.robot_lock_manager.release_lock(session_id)
            if session_id in self.running_tasks:
                del self.running_tasks[session_id]
            if session_id in self._cancelled_sessions:
                self._cancelled_sessions.discard(session_id)

    async def _broadcast_progress(self, session_id: str, stage: str, data: dict):
        """通过 WebSocket 广播探索进度到所有客户端"""
        msg = {
            "type": "self_learning_progress",
            "data": {
                "session_id": session_id,
                "stage": stage,
                **data,
            },
        }
        try:
            await self.connection_manager.broadcast(json.dumps(msg, ensure_ascii=False))
        except Exception as e:
            logger.warning(f"广播进度失败: {e}")
