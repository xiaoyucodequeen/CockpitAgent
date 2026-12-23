"""ORM 模型

所有数据库表的 SQLAlchemy 模型定义
"""
# 导入所有模型以确保它们被注册到 Base.metadata
from .knowledge import (
    KnowledgeSystemInfo,
    KnowledgePage,
    KnowledgeElement,
    KnowledgeTransition,
)
from .screen_bbox import ScreenBbox
from .annotation import AnnotationBbox
from .settings import TestSettings
from .can_config import CanConfig
from .bus_protocol import BusMessage, BusSignal
from .pressure_test import PressureTestTask, PressureTestLog
from .random_test import RandomTestTask, RandomTestLog
from .todo_list import TodoListSession, TodoListStep
from .llm_test import LLMTestSession, LLMTestAction, ChatSession, ChatMessage
from .teaching_task import TeachingTask
from .robot_lock import RobotLock

__all__ = [
    # Knowledge
    "KnowledgeSystemInfo",
    "KnowledgePage",
    "KnowledgeElement",
    "KnowledgeTransition",
    # Screen
    "ScreenBbox",
    # Annotation
    "AnnotationBbox",
    # Settings
    "TestSettings",
    # CAN
    "CanConfig",
    # Bus Protocol
    "BusMessage",
    "BusSignal",
    # Pressure Test
    "PressureTestTask",
    "PressureTestLog",
    # Random Test
    "RandomTestTask",
    "RandomTestLog",
    # TODO List
    "TodoListSession",
    "TodoListStep",
    # LLM Test
    "LLMTestSession",
    "LLMTestAction",
    "ChatSession",
    "ChatMessage",
    # Teaching Task
    "TeachingTask",
    # Robot Lock
    "RobotLock",
]
