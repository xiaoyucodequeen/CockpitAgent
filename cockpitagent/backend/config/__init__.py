"""配置模块"""
from .settings import (
    BASE_DIR,
    DATABASE_URL,
    TEACHING_DIR,
    VERIFICATION_IMAGES_DIR,
    CONTEXT_FILE,
    CONTEXT_TEXT_FILE,
    ELEMENTS_TEXT_FILE,
    # 模型配置
    MODEL_BASE_URL,
    MODEL_ID,
    MODEL_API_KEY,
    HOST,
    PORT,
    LOG_LEVEL,
    CORS_ORIGINS,
)

__all__ = [
    "BASE_DIR",
    "DATABASE_URL",
    "TEACHING_DIR",
    "VERIFICATION_IMAGES_DIR",
    "CONTEXT_FILE",
    "CONTEXT_TEXT_FILE",
    "ELEMENTS_TEXT_FILE",
    # 模型配置
    "MODEL_BASE_URL",
    "MODEL_ID",
    "MODEL_API_KEY",
    "HOST",
    "PORT",
    "LOG_LEVEL",
    "CORS_ORIGINS",
]
