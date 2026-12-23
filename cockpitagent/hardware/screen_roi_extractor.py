import cv2
import numpy as np
from typing import Optional, Tuple, List
import base64


class ScreenROIDetector:
    def __init__(
        self,
        min_screen_ratio: float = 0.15,  # 提高最小比例，过滤小区域
        max_screen_ratio: float = 0.85,  # 降低最大比例，过滤包含边框的大区域
        min_aspect_ratio: float = 1.2,   # 提高最小宽高比，更接近实际屏幕
        max_aspect_ratio: float = 2.5,   # 降低最大宽高比，过滤太扁的区域
    ):
        self.min_screen_ratio = min_screen_ratio
        self.max_screen_ratio = max_screen_ratio
        self.min_aspect_ratio = min_aspect_ratio
        self.max_aspect_ratio = max_aspect_ratio

    # =========================
    # 主入口
    # =========================
    def detect_screen(
        self, image: np.ndarray
    ) -> Optional[Tuple[int, int, int, int]]:
        if image is None or image.size == 0:
            return None

        candidates = []

        # 1️⃣ 边缘路径
        edge_candidates = self._detect_by_edges(image)
        candidates.extend(edge_candidates)

        # 2️⃣ 亮度路径（fallback）
        thresh_candidates = self._detect_by_threshold(image)
        candidates.extend(thresh_candidates)

        # 3️⃣ 评分选择
        best_bbox = self._select_best(image, candidates)

        # 4️⃣ 最终兜底
        if best_bbox is None:
            return self._fallback_center(image)

        return best_bbox

    # =========================
    # 路径1：边缘检测
    # =========================
    def _detect_by_edges(self, image) -> List[np.ndarray]:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        # Sobel（比Canny更稳）
        grad_x = cv2.Sobel(gray, cv2.CV_16S, 1, 0)
        grad_y = cv2.Sobel(gray, cv2.CV_16S, 0, 1)
        grad = cv2.convertScaleAbs(grad_x + grad_y)

        blurred = cv2.GaussianBlur(grad, (5, 5), 0)

        _, edges = cv2.threshold(blurred, 30, 255, cv2.THRESH_BINARY)

        kernel = np.ones((3, 3), np.uint8)
        edges = cv2.dilate(edges, kernel, iterations=2)
        edges = cv2.erode(edges, kernel, iterations=1)

        contours, _ = cv2.findContours(
            edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        candidates = []

        for cnt in contours:
            if cv2.contourArea(cnt) < 1000:
                continue

            approx = cv2.approxPolyDP(
                cnt, 0.02 * cv2.arcLength(cnt, True), True
            )

            candidates.append(cnt)

        return candidates

    # =========================
    # 路径2：亮度分割
    # =========================
    def _detect_by_threshold(self, image) -> List[np.ndarray]:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        # 自适应阈值（适应黑屏/亮屏）
        thresh = cv2.adaptiveThreshold(
            gray,
            255,
            cv2.ADAPTIVE_THRESH_MEAN_C,
            cv2.THRESH_BINARY,
            15,
            -5,
        )

        kernel = np.ones((5, 5), np.uint8)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(
            thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        return contours

    # =========================
    # 候选评分
    # =========================
    def _select_best(self, image, contours):
        h, w = image.shape[:2]
        img_area = h * w

        best_score = 0
        best_bbox = None

        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 500:
                continue

            area_ratio = area / img_area

            if not (self.min_screen_ratio <= area_ratio <= self.max_screen_ratio):
                continue

            x, y, bw, bh = cv2.boundingRect(cnt)

            if bh == 0:
                continue

            aspect = bw / float(bh)

            if not (self.min_aspect_ratio <= aspect <= self.max_aspect_ratio):
                continue

            rect_area = bw * bh
            extent = area / rect_area if rect_area > 0 else 0

            # 矩形度过滤（关键）
            if extent < 0.5:
                continue

            # 是否接近四边形
            approx = cv2.approxPolyDP(
                cnt, 0.02 * cv2.arcLength(cnt, True), True
            )
            quad_bonus = 1.0 if len(approx) == 4 else 0.7

            # 综合评分
            score = (
                area_ratio * 2.0
                + extent * 2.0
                + quad_bonus * 1.0
            )

            if score > best_score:
                best_score = score
                best_bbox = (x, y, bw, bh)

        return best_bbox

    # =========================
    # fallback：中心区域
    # =========================
    def _fallback_center(self, image):
        h, w = image.shape[:2]

        x = int(w * 0.1)
        y = int(h * 0.2)
        bw = int(w * 0.8)
        bh = int(h * 0.6)

        return (x, y, bw, bh)

    # =========================
    # 裁剪
    # =========================
    def crop_screen(self, image, bbox, margin=5, shrink_border=0):
        """
        裁剪屏幕区域

        Args:
            image: 原始图像
            bbox: 检测到的边界框 (x, y, w, h)
            margin: 外扩边距（像素）
            shrink_border: 向内收缩的边距（像素），用于去除检测到的边框
        """
        x, y, w, h = bbox

        # 向内收缩，去除可能检测到的屏幕边框
        x += shrink_border
        y += shrink_border
        w -= 2 * shrink_border
        h -= 2 * shrink_border

        # 确保宽高有效
        w = max(10, w)
        h = max(10, h)

        x1 = max(0, x + margin)
        y1 = max(0, y + margin)
        x2 = min(image.shape[1], x + w - margin)
        y2 = min(image.shape[0], y + h - margin)

        return image[y1:y2, x1:x2]

    # =========================
    # 可视化
    # =========================
    def visualize_detection(self, image, bbox):
        result = image.copy()
        x, y, w, h = bbox

        cv2.rectangle(result, (x, y), (x + w, y + h), (0, 255, 0), 3)
        cv2.putText(
            result,
            f"{w}x{h}",
            (x, y - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (0, 255, 0),
            2,
        )

        return result


# =========================
# 便捷函数
# =========================
def extract_screen_roi(image: np.ndarray, margin: int = 5):
    detector = ScreenROIDetector()
    bbox = detector.detect_screen(image)

    if bbox is None:
        return None, None

    cropped = detector.crop_screen(image, bbox, margin)
    return cropped, bbox


def extract_roi_to_bytes(
    image: np.ndarray,
    margin: int = 5,
    bbox: Optional[Tuple[int, int, int, int]] = None,
    quality: int = 95,
) -> Optional[bytes]:
    """
    将 ROI 区域提取并转换为 base64 编码的 bytes

    Args:
        image: 输入图像（BGR 格式）
        margin: 裁剪边缘留白像素
        bbox: 边界框 (x, y, w, h)，如果为 None 则自动检测
        quality: JPEG 编码质量（1-100），数值越高质量越好，文件越大

    Returns:
        base64 编码的 bytes，如果检测失败返回 None

    Example:
        >>> image = cv2.imread('camera_frame.jpg')
        >>> roi_bytes = extract_roi_to_bytes(image)
        >>> # 可以直接发送给大模型 API
        >>> import base64
        >>> base64_str = base64.b64encode(roi_bytes).decode('utf-8')
    """
    detector = ScreenROIDetector()

    # 如果未提供 bbox，则自动检测
    if bbox is None:
        bbox = detector.detect_screen(image)
        if bbox is None:
            return None

    # 裁剪 ROI
    roi = detector.crop_screen(image, bbox, margin)

    if roi is None or roi.size == 0:
        return None

    # 编码为 JPEG 格式
    encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), quality]
    success, encoded_image = cv2.imencode(".jpg", roi, encode_param)

    if not success:
        return None

    # 返回 bytes（已经是 base64 可编码的二进制数据）
    return encoded_image.tobytes()


def extract_roi_to_base64(
    image: np.ndarray,
    margin: int = 5,
    bbox: Optional[Tuple[int, int, int, int]] = None,
    quality: int = 95,
    return_data_uri: bool = False,
) -> Optional[str]:
    """
    将 ROI 区域提取并转换为 base64 字符串

    Args:
        image: 输入图像（BGR 格式）
        margin: 裁剪边缘留白像素
        bbox: 边界框 (x, y, w, h)，如果为 None 则自动检测
        quality: JPEG 编码质量（1-100）
        return_data_uri: 是否返回 data URI 格式（默认 False，返回纯 base64 字符串）

    Returns:
        base64 字符串，如果检测失败返回 None

    Example:
        >>> image = cv2.imread('camera_frame.jpg')
        >>> # 获取纯 base64 字符串
        >>> base64_str = extract_roi_to_base64(image)
        >>>
        >>> # 获取 data URI 格式（适合直接嵌入 HTML/JSON）
        >>> data_uri = extract_roi_to_base64(image, return_data_uri=True)
    """
    # 获取 JPEG 编码的 bytes
    jpeg_bytes = extract_roi_to_bytes(image, margin, bbox, quality)

    if jpeg_bytes is None:
        return None

    # 转换为 base64 字符串
    base64_str = base64.b64encode(jpeg_bytes).decode("utf-8")

    if return_data_uri:
        return f"data:image/jpeg;base64,{base64_str}"

    return base64_str
