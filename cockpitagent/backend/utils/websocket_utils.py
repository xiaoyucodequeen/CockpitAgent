"""WebSocket 相关工具函数"""
import base64
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def get_frame_from_websocket(latest_frame: str | None) -> Optional[bytes]:
    """
    从 WebSocket 帧数据中解码图像

    Args:
        latest_frame: WebSocket 接收到的原始帧数据字符串

    Returns:
        图像字节数据，如果获取失败则返回 None
    """
    if latest_frame is None:
        return None

    if not latest_frame.startswith('FRAME:'):
        logger.warning("帧数据格式错误：不是以 'FRAME:' 开头")
        return None

    try:
        base64_data = latest_frame.split('FRAME:')[1]
        image_bytes = base64.b64decode(base64_data)
        return image_bytes
    except Exception as e:
        logger.error(f"解码帧数据失败: {e}")
        return None


def get_frame_with_roi(latest_frame: str | None) -> Optional[bytes]:
    """
    从 WebSocket 帧数据中解码图像（保留函数名兼容，实际返回原始图像）

    注意：ROI 提取已改为基于用户手动框选的数据库配置，
    此函数仅作为兼容层保留，实际 ROI 处理在 ai_test_tools.py 中完成

    Args:
        latest_frame: WebSocket 接收到的原始帧数据字符串

    Returns:
        图像字节数据
    """
    return get_frame_from_websocket(latest_frame)
