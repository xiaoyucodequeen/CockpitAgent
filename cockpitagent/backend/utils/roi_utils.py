"""ROI 处理工具 - 基于用户手动框选的屏幕区域"""
import base64
import logging
from typing import Optional, Tuple
import cv2
import numpy as np
from database import get_db
from database.models.screen_bbox import ScreenBbox
from sqlalchemy import select

logger = logging.getLogger(__name__)


async def get_screen_bbox_from_db() -> Optional[Tuple[int, int, int, int]]:
    """
    从数据库获取用户框选的屏幕区域 (4000×3000 坐标系)

    Returns:
        (x, y, w, h) 或 None
    """
    try:
        async with get_db() as db:
            result = await db.execute(
                select(ScreenBbox)
                .order_by(ScreenBbox.created_at.desc())
                .limit(1)
            )
            bbox = result.scalar_one_or_none()

            if bbox:
                return (bbox.x_4000, bbox.y_3000, bbox.width_4000, bbox.height_3000)
            else:
                logger.warning("数据库中没有屏幕区域配置")
                return None
    except Exception as e:
        logger.error(f"获取屏幕区域失败: {e}")
        return None


def extract_roi_from_frame(
    frame: np.ndarray,
    bbox_4000: Tuple[int, int, int, int],
    target_size: Tuple[int, int] = (960, 720)
) -> Tuple[np.ndarray, dict]:
    """
    从原始帧中提取 ROI 区域（不再缩放到固定尺寸，保持裁剪后的原始尺寸）

    Args:
        frame: 原始摄像头帧 (BGR格式)
        bbox_4000: 屏幕区域 (x, y, w, h) in 4000x3000
        target_size: 废弃参数，保留以兼容旧调用，不再使用

    Returns:
        (roi_img, info_dict)
        info_dict 包含:
            - bbox_4000: 原始 bbox
            - scale: (scale_x, scale_y) 从原始到 ROI 的缩放比例（始终为 1.0, 1.0）
            - offset: (offset_x, offset_y) ROI 相对于原始的偏移
    """
    h, w = frame.shape[:2]

    # 将 4000x3000 的 bbox 转换为当前帧的像素坐标
    scale_x = w / 4000
    scale_y = h / 3000

    x = int(bbox_4000[0] * scale_x)
    y = int(bbox_4000[1] * scale_y)
    bw = int(bbox_4000[2] * scale_x)
    bh = int(bbox_4000[3] * scale_y)

    # 边界检查
    x = max(0, x)
    y = max(0, y)
    bw = min(bw, w - x)
    bh = min(bh, h - y)

    # 裁剪 ROI（不再缩放，保持原始裁剪尺寸）
    roi = frame[y:y+bh, x:x+bw]

    info = {
        "bbox_4000": bbox_4000,
        "bbox_frame": (x, y, bw, bh),
        "frame_size": (w, h),
        "roi_size": (bw, bh),
        "scale": (1.0, 1.0),
        "offset": (x, y),
    }

    logger.debug(f"ROI 提取: frame={w}x{h}, bbox=({x},{y},{bw},{bh}), target={target_size}")
    return roi, info


def map_roi_coordinate_to_original(
    roi_x: int,
    roi_y: int,
    roi_info: dict,
    target_4000_3000: bool = True
) -> Tuple[int, int]:
    """
    将 ROI 坐标映射回原始图像坐标

    Args:
        roi_x, roi_y: ROI 图像中的坐标（像素）
        roi_info: extract_roi_from_frame 返回的 info
        target_4000_3000: 是否转换为 4000x3000 坐标系

    Returns:
        (x, y) 在原始图像或 4000x3000 坐标系中的坐标
    """
    # ROI 像素坐标 -> 原始帧像素坐标
    scale_x, scale_y = roi_info["scale"]
    offset_x, offset_y = roi_info["offset"]

    original_x = int(roi_x / scale_x) + offset_x
    original_y = int(roi_y / scale_y) + offset_y

    if target_4000_3000:
        # 转换为 4000x3000 坐标系
        w, h = roi_info["frame_size"]
        original_x = int(original_x * 4000 / w)
        original_y = int(original_y * 3000 / h)

    return (original_x, original_y)


async def get_frame_with_bbox_roi(
    latest_frame: str,
    target_size: Tuple[int, int] = (960, 720)
) -> Tuple[Optional[bytes], Optional[dict]]:
    """
    获取帧并裁剪为 ROI（基于数据库 bbox）

    Args:
        latest_frame: FRAME:base64 格式的帧数据
        target_size: 输出尺寸

    Returns:
        (roi_bytes, roi_info) 如果失败则返回 (None, None)
    """
    # 解码原始帧
    if not latest_frame or not latest_frame.startswith('FRAME:'):
        logger.warning("无效的帧数据")
        return None, None

    try:
        base64_data = latest_frame.split('FRAME:')[1]
        image_bytes = base64.b64decode(base64_data)

        # 解码图像
        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if frame is None:
            logger.error("图像解码失败")
            return None, None

        # 获取数据库中的 bbox
        bbox = await get_screen_bbox_from_db()
        if bbox is None:
            logger.warning("没有配置屏幕区域，返回原始图像")
            return image_bytes, None

        # 提取 ROI
        roi_img, roi_info = extract_roi_from_frame(frame, bbox, target_size)

        # 编码为 JPEG
        _, encoded = cv2.imencode('.jpg', roi_img)
        roi_bytes = encoded.tobytes()

        logger.debug(
            "ROI 裁剪成功: bbox=%s, 输出尺寸=%sx%s (原始裁剪尺寸，未缩放)",
            bbox,
            roi_img.shape[1],
            roi_img.shape[0],
        )
        return roi_bytes, roi_info

    except Exception as e:
        logger.error(f"ROI 处理失败: {e}")
        return None, None
