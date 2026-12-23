"""UITARS Simulator — 全流程模拟脚本

Oracle 模式：不调用物理机械臂，复用现有系统的完整智能链路。
所有业务逻辑组件通过 import backend.* 引用，与真实系统保持同步。
"""

__version__ = "0.1.0"

# ===== 路径设置 =====
# 只需将 backend/ 加入 sys.path，simulate 代码使用 from xxx 导入 backend 模块
# （而不是 from backend.xxx），避免同一文件被 Python 视为两个不同模块。
import os
import sys

_BACKEND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"
)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)
