"""路由模块"""
from .base import router as base_router
from .operations import router as operations_router
from .screen import router as screen_router
from .can import router as can_router

__all__ = [
    "base_router",
    "operations_router",
    "screen_router",
    "can_router",
]
