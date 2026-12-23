"""LLM 测试会话和动作记录的数据库模型"""
from datetime import datetime
from sqlalchemy import Column, String, Integer, Text, Boolean, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSON
from database.base import Base


class LLMTestSession(Base):
    """LLM 测试会话"""
    __tablename__ = "llm_test_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, unique=True, index=True, nullable=False)

    # 任务信息
    user_instruction = Column(Text, nullable=False)
    initial_plan = Column(JSON, nullable=True)

    # 执行状态
    status = Column(String, nullable=False)  # pending, running, completed, failed
    total_steps = Column(Integer, default=0)
    completed_steps = Column(Integer, default=0)

    # 结果
    final_status = Column(String, nullable=True)  # success, failure
    failure_reason = Column(Text, nullable=True)

    # 任务类型（用于历史成功率查询，专利权利要求8）
    task_type = Column(String, nullable=True, default="atomic")

    # 时间戳
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class LLMTestAction(Base):
    """LLM 测试动作记录"""
    __tablename__ = "llm_test_actions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, ForeignKey("llm_test_sessions.session_id"), nullable=False)
    step_number = Column(Integer, nullable=False)

    # LLM 决策信息
    thought = Column(Text, nullable=True)
    action_desc = Column(Text, nullable=True)
    action_type = Column(String, nullable=False)  # click, swipe, wait, replan, terminate, check

    # 动作参数
    arguments = Column(JSON, nullable=True)
    component_name = Column(String, nullable=True)
    coordinate = Column(JSON, nullable=True)

    # 执行结果
    success = Column(Boolean, nullable=True)
    error_message = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0)

    # 屏幕快照
    screenshot_path = Column(String, nullable=True)

    timestamp = Column(DateTime, default=datetime.utcnow)


class ChatSession(Base):
    """AI测试聊天会话"""
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String, unique=True, index=True, nullable=False)
    title = Column(String, nullable=False, default="新会话")
    status = Column(String, nullable=False, default="active")  # active, archived
    test_session_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ChatMessage(Base):
    """AI测试聊天消息"""
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(String, unique=True, index=True, nullable=False)
    session_id = Column(String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False)  # user, assistant
    content = Column(Text, nullable=False)
    message_type = Column(String, nullable=False, default="text")  # text, progress
    msg_metadata = Column(JSON, nullable=True)
    test_session_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
