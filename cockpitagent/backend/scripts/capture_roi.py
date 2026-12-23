"""
在系统运行时截取当前 ROI 区域并保存。

用法:
    cd cockpitagent/backend/scripts
    python capture_roi.py

要求:
    - 后端系统正在运行（WebSocket 帧流活跃）
    - PostgreSQL 数据库可访问
    - 已安装 websockets、psycopg2-binary、opencv-python、numpy
"""

import asyncio
import base64
import os
import sys
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import psycopg2
import ssl
import websockets
from dotenv import load_dotenv

# 配置
ROOT = Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")

WS_URL = os.getenv("WS_URL", os.getenv("WEBSOCKET_URL", "ws://localhost:8081/ws"))
DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    raise RuntimeError(
        "请设置 DATABASE_URL 环境变量，例如："
        "postgresql://user:pass@localhost:5532/probe_testing"
    )
TARGET_SIZE = (960, 720)

# 自签名证书需要禁用验证（或加载 cert/localhost.pem）
_SSL_CONTEXT = ssl._create_unverified_context()


def get_screen_bbox_from_db():
    """从数据库获取最新的 screen_bbox (4000x3000 坐标系)"""
    conn = psycopg2.connect(DB_URL)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT x_4000, y_3000, width_4000, height_3000
                FROM screen_bbox
                ORDER BY created_at DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            if row:
                return row  # (x, y, w, h)
            return None
    finally:
        conn.close()


def extract_roi(frame: np.ndarray, bbox_4000: tuple, target_size: tuple = None) -> np.ndarray:
    """从原始帧中提取 ROI（不再缩放到固定尺寸，保持原始裁剪尺寸）"""
    h, w = frame.shape[:2]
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

    roi = frame[y : y + bh, x : x + bw]

    print(f"  原始帧: {w}x{h}, 裁剪区域: ({x},{y},{bw},{bh}), 输出: {bw}x{bh} (原始裁剪尺寸，未缩放)")
    return roi


async def capture_frame() -> bytes:
    """通过 WebSocket 连接获取一帧图像数据"""
    print(f"正在连接 WebSocket: {WS_URL} ...")
    async with websockets.connect(WS_URL, ssl=_SSL_CONTEXT if WS_URL.startswith("wss://") else None) as ws:
        print("已连接，等待接收帧数据...")

        # 等待 FRAME: 消息，超时 10 秒
        try:
            while True:
                message = await asyncio.wait_for(ws.recv(), timeout=10)
                if isinstance(message, str) and message.startswith("FRAME:"):
                    print("收到帧数据")
                    base64_data = message.split("FRAME:")[1]
                    return base64.b64decode(base64_data)
        except asyncio.TimeoutError:
            print("错误: 10 秒内未收到帧数据。请确认系统正在运行且有 agent 连接。")
            sys.exit(1)


def save_roi(image_bytes: bytes, bbox: tuple) -> str:
    """裁剪 ROI 并保存到 UOG_manual 目录"""
    script_dir = Path(__file__).parent
    output_dir = script_dir / "UOG_manual" / "images_20260703"
    output_dir.mkdir(exist_ok=True)

    # 解码原始帧
    nparr = np.frombuffer(image_bytes, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        print("错误: 图像解码失败")
        sys.exit(1)

    # 裁剪 ROI
    roi_img = extract_roi(frame, bbox, TARGET_SIZE)

    # 生成文件名
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"ROI_{timestamp}.jpg"
    filepath = output_dir / filename

    # 保存
    cv2.imwrite(str(filepath), roi_img)
    return str(filepath)


async def main():
    print("=" * 50)
    print("ROI 截取工具")
    print("=" * 50)

    # 1. 从数据库获取 bbox
    print("\n[1/3] 从数据库读取 screen_bbox...")
    bbox = get_screen_bbox_from_db()
    if bbox is None:
        print("错误: 数据库中没有 screen_bbox 配置")
        sys.exit(1)
    print(f"  获取成功: x={bbox[0]}, y={bbox[1]}, w={bbox[2]}, h={bbox[3]}")

    # 2. 从 WebSocket 获取帧
    print("\n[2/3] 从 WebSocket 获取当前帧...")
    image_bytes = await capture_frame()
    print(f"  原始图像大小: {len(image_bytes)} bytes")

    # 3. 裁剪并保存 ROI
    print("\n[3/3] 裁剪 ROI 并保存...")
    filepath = save_roi(image_bytes, bbox)

    print(f"\n保存成功: {filepath}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已取消")
        sys.exit(0)
    except Exception as e:
        print(f"\n错误: {e}")
        sys.exit(1)
