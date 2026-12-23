"""帧处理器：原始摄像头画面 → ROI 裁剪帧"""
import cv2
import numpy as np
from typing import Tuple, Optional

from utils.roi_utils import extract_roi_from_frame, get_screen_bbox_from_db


class FrameProcessor:
    """将原始摄像头画面裁剪为 ROI（复用现有 roi_utils 逻辑）"""

    async def process(
        self, image_bytes: bytes, enable_roi: bool = False
    ) -> Tuple[Optional[bytes], Optional[dict]]:
        """处理原始图像 → ROI 裁剪帧

        Args:
            image_bytes: 原始摄像头画面的 JPEG bytes
            enable_roi: 是否启用 ROI 裁剪。默认 False，直接返回原图。

        Returns:
            (roi_bytes, roi_info)
            roi_info: {
                "bbox_4000": (x, y, w, h),
                "bbox_frame": (x, y, bw, bh),
                "frame_size": (w, h),
                "roi_size": (bw, bh),
                "scale": (1.0, 1.0),
                "offset": (x, y),
            }
        """
        # 1. 解码图像
        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("图像解码失败，请检查是否为有效的 JPEG/PNG 文件")

        # 2. 如果禁用 ROI，直接返回原图和 identity roi_info
        if not enable_roi:
            h, w = frame.shape[:2]
            return image_bytes, {
                "bbox_4000": None,
                "bbox_frame": (0, 0, w, h),
                "frame_size": (w, h),
                "roi_size": (w, h),
                "scale": (1.0, 1.0),
                "offset": (0, 0),
            }

        # 3. 从 DB 获取 bbox（复用现有函数）
        bbox = await get_screen_bbox_from_db()
        if bbox is None:
            # 无 ROI 配置，返回原图（不做裁剪）
            h, w = frame.shape[:2]
            return image_bytes, {
                "bbox_4000": None,
                "bbox_frame": (0, 0, w, h),
                "frame_size": (w, h),
                "roi_size": (w, h),
                "scale": (1.0, 1.0),
                "offset": (0, 0),
            }

        # 3. 提取 ROI（复用现有函数，保持原始裁剪尺寸，不缩放）
        roi_img, roi_info = extract_roi_from_frame(frame, bbox)

        # 4. 编码为 JPEG
        _, encoded = cv2.imencode('.jpg', roi_img)
        roi_bytes = encoded.tobytes()

        return roi_bytes, roi_info

    def process_sync(
        self, image_bytes: bytes, enable_roi: bool = False
    ) -> Tuple[Optional[bytes], Optional[dict]]:
        """同步版本（用于 CLI 等非 async 场景）

        不查询 DB，使用默认 bbox 或返回原图。
        如果需要 DB 中的 bbox，请使用 async process()。
        """
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # 在已运行的事件循环中，使用 run_coroutine_threadsafe
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor() as pool:
                    future = pool.submit(
                        asyncio.run, self.process(image_bytes, enable_roi=enable_roi)
                    )
                    return future.result()
            else:
                return loop.run_until_complete(
                    self.process(image_bytes, enable_roi=enable_roi)
                )
        except RuntimeError:
            # 无事件循环，创建新的
            return asyncio.run(self.process(image_bytes, enable_roi=enable_roi))
