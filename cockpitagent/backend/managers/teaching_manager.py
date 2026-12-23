"""示教录制会话管理器（仅内存管理，不涉及文件存储）"""
import logging
import uuid
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


class TeachingManager:
    """示教录制会话管理器（仅内存管理）"""

    def __init__(self):
        self.teaching_sessions = {}  # {session_id: session_data}

    def start_teaching_session(self, initial_screen_state: Optional[dict] = None, task_id: Optional[str] = None) -> str:
        """开始示教录制会话"""
        session_id = str(uuid.uuid4())
        session_data = {
            "session_id": session_id,
            "task_id": task_id,
            "start_time": datetime.now().isoformat(),
            "initial_screen_state": initial_screen_state,
            "steps": []
        }
        self.teaching_sessions[session_id] = session_data
        logger.info(f"开始示教录制会话: {session_id}, task_id: {task_id}")
        return session_id

    def add_teaching_step(self, session_id: str, step_type: str, timestamp: int,
                         coordinates: dict, screen_state: Optional[dict] = None,
                         bus_verification: Optional[dict] = None) -> bool:
        """添加示教步骤"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return False

        step = {
            "step_type": step_type,
            "timestamp": timestamp,
            "coordinates": coordinates,
            "screen_state": screen_state
        }

        # 如果有总线验证配置，添加到步骤中
        if bus_verification:
            step["bus_verification"] = bus_verification

        self.teaching_sessions[session_id]["steps"].append(step)
        logger.info(f"添加示教步骤: {session_id}, 类型: {step_type}")
        return True

    def update_teaching_step(self, session_id: str, step_index: int,
                            screen_state: Optional[dict] = None) -> bool:
        """更新示教步骤的屏幕状态"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return False

        session_data = self.teaching_sessions[session_id]
        steps = session_data["steps"]

        if step_index < 0 or step_index >= len(steps):
            logger.error(f"步骤索引超出范围: {session_id}, step_index={step_index}, total_steps={len(steps)}")
            return False

        steps[step_index]["screen_state"] = screen_state
        logger.info(f"更新示教步骤屏幕状态: {session_id}, step_index={step_index}")
        return True

    def update_initial_screen_state(self, session_id: str,
                                    initial_screen_state: Optional[dict] = None) -> bool:
        """更新示教会话的初始屏幕状态"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return False

        self.teaching_sessions[session_id]["initial_screen_state"] = initial_screen_state
        logger.info(f"更新示教会话初始屏幕状态: {session_id}")
        return True

    def update_teaching_step_bus_verification(self, session_id: str, step_index: int,
                                              bus_verification: Optional[dict] = None) -> bool:
        """更新示教步骤的总线验证配置"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return False

        session_data = self.teaching_sessions[session_id]
        steps = session_data["steps"]

        if step_index < 0 or step_index >= len(steps):
            logger.error(f"步骤索引超出范围: {session_id}, step_index={step_index}, total_steps={len(steps)}")
            return False

        if bus_verification:
            steps[step_index]["bus_verification"] = bus_verification
        else:
            # 如果传入None，则删除总线验证配置
            steps[step_index].pop("bus_verification", None)

        logger.info(f"更新示教步骤总线验证配置: {session_id}, step_index={step_index}")
        return True

    def get_session_data(self, session_id: str) -> Optional[dict]:
        """获取会话数据（不删除会话）"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return None

        return self.teaching_sessions[session_id]

    def stop_teaching_session(self, session_id: str) -> Optional[dict]:
        """停止示教录制会话并返回会话数据"""
        if session_id not in self.teaching_sessions:
            logger.error(f"示教会话不存在: {session_id}")
            return None

        session_data = self.teaching_sessions[session_id]

        # 构建最终的录制数据
        recording_data = {
            "startTime": session_data["start_time"],
            "endTime": datetime.now().isoformat(),
            "totalSteps": len(session_data["steps"]),
            "initialScreenState": session_data["initial_screen_state"],
            "steps": session_data["steps"]
        }

        logger.info(f"示教录制会话完成: {session_id}, 步骤数: {recording_data['totalSteps']}")

        # 清理会话数据
        del self.teaching_sessions[session_id]

        return recording_data
