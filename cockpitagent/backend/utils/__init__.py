"""工具函数模块"""
from .context_loader import get_context
from .screen_utils import identify_screen, click_component, error_screen_detection

__all__ = [
    "get_context",
    "identify_screen",
    "click_component",
    "error_screen_detection",
]
