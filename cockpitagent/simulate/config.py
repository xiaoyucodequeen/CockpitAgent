"""模拟脚本配置

所有配置从现有系统继承，支持环境变量覆盖。
路径设置见 simulate/__init__.py（backend/ 已加入 sys.path）。
"""
import os
from pathlib import Path

# 复用 backend 配置（backend/ 已在 sys.path 中，见 simulate/__init__.py）
from config.settings import (
    DATABASE_URL,
    MODEL_BASE_URL,
    MODEL_ID,
    MODEL_API_KEY,
    UITARS_BASE_URL,
    UITARS_MODEL_ID,
    UITARS_API_KEY,
)


class SimulateConfig:
    """模拟脚本配置（环境变量覆盖 backend 默认值）"""

    # 数据库（复用 backend）
    DATABASE_URL: str = DATABASE_URL

    # vLLM Worker（复用 backend 配置）
    VLLM_BASE_URL: str = os.getenv("VLLM_BASE_URL", UITARS_BASE_URL)
    VLLM_MODEL_ID: str = os.getenv("VLLM_MODEL_ID", UITARS_MODEL_ID)
    VLLM_API_KEY: str = os.getenv("VLLM_API_KEY", UITARS_API_KEY)

    # Doubao Vision（PageStateEstimator 的 ObservationEvaluator）
    DOUBAO_BASE_URL: str = os.getenv("DOUBAO_BASE_URL", MODEL_BASE_URL)
    DOUBAO_MODEL_ID: str = os.getenv("DOUBAO_MODEL_ID", MODEL_ID)
    DOUBAO_API_KEY: str = os.getenv("DOUBAO_API_KEY", MODEL_API_KEY)

    # 输出目录
    _output_dir = Path(os.getenv("SIMULATE_OUTPUT_DIR", "outputs/simulate"))
    OUTPUT_DIR: str = str(_output_dir if _output_dir.is_absolute() else Path(__file__).resolve().parents[2] / _output_dir)

    # 设备 ID（UOG 隔离）
    DEVICE_ID: str = os.getenv("DEVICE_ID", "default")

    # Web 服务端口
    WEB_PORT: int = int(os.getenv("SIMULATE_WEB_PORT", "8082"))

    # Oracle 模拟延迟（秒）
    ORACLE_DELAY: float = float(os.getenv("SIMULATE_ORACLE_DELAY", "0"))

    # Phase-3 开关环境默认值
    SIMULATE_ENABLE_LOCAL_CONTEXT: bool = (
        os.getenv("SIMULATE_ENABLE_LOCAL_CONTEXT", "true").lower() == "true"
    )
    SIMULATE_ENABLE_PSE: bool = (
        os.getenv("SIMULATE_ENABLE_PSE", "true").lower() == "true"
    )
