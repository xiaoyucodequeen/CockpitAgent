"""屏幕相关路由 - 使用 SQLAlchemy ORM 重构版"""
import ast
import base64
import json
import logging
import random
from datetime import datetime

from agents.screen_agents import screen_state_verify_agent
from agno.media import Image
from database import get_db, model_to_dict
from database.models.screen_bbox import ScreenBbox
from fastapi import APIRouter
from models.schemas import (CheckBlackScreenRequest, HistoryOperation,
                            IdentifyScreenRequest, RandomTestScreenRequest,
                            ScreenBboxRequest, ScreenBboxResponse,
                            VerifyScreenStateRequest)
from rich.pretty import pprint
from sqlalchemy import delete, select
from utils.screen_utils import error_screen_detection, identify_screen

router = APIRouter(prefix="/api", tags=["screen"])
logger = logging.getLogger(__name__)


@router.post("/identify_screen")
async def api_identify_screen(request: IdentifyScreenRequest):
    """识别屏幕API"""
    try:
        image_bytes = base64.b64decode(request.image_base64)
        max_attempts = 3
        screen_content = None

        for attempt in range(max_attempts):
            screen_content = await identify_screen(image_bytes)

            # 检查返回结果中是否包含 "unknown" 关键字（不区分大小写）
            if screen_content and "unknown" in screen_content.lower():
                if attempt < max_attempts - 1:
                    logger.warning(f"识别屏幕返回 unknown，第 {attempt + 1} 次尝试，将重试...")
                    continue
                else:
                    logger.error(f"识别屏幕三次尝试均返回 unknown")
                    return {
                        "success": False,
                        "error": "识别屏幕失败：三次尝试均返回 unknown 状态",
                        "content": screen_content
                    }
            else:
                # 成功识别，返回结果
                return {
                    "success": True,
                    "content": screen_content
                }

        # 如果循环结束仍未返回，说明三次都是 unknown
        return {
            "success": False,
            "error": "识别屏幕失败：三次尝试均返回 unknown 状态",
            "content": screen_content
        }
    except Exception as e:
        logger.error(f"识别屏幕API错误: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.post("/check_blackscreen")
async def api_check_blackscreen(request: CheckBlackScreenRequest):
    """检测黑屏API"""
    try:
        image_bytes = base64.b64decode(request.image_base64)
        detection_result = await error_screen_detection(image_bytes)
        if detection_result != "normal":
            return {
                "success": False,
                "error": detection_result
            }
        else:
            return {
                "success": True,
                "result": detection_result
            }
    except Exception as e:
        logger.error(f"黑屏检测API错误: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.post("/verify_screen_state")
async def api_verify_screen_state(request: VerifyScreenStateRequest):
    """验证屏幕状态API"""
    try:
        image_bytes = base64.b64decode(request.image_base64)
        open("image00.jpg", "wb").write(image_bytes)

        # 直接使用 Agno Agent
        detection_result = await screen_state_verify_agent.run(
            f"分析以下内容中的page_name是否与用户给定的图片中的屏幕：{request.expected_screen_state}",
            images=[Image(content=image_bytes)],
            detail="high",
            stream=False
        )

        if detection_result and detection_result.content:
            pprint(detection_result.content)

        # 处理AI返回的内容，可能包含单引号的JSON
        json_content = {}
        if detection_result and detection_result.content:
            try:
                # 首先尝试直接解析
                json_content = json.loads(detection_result.content)
            except json.JSONDecodeError:
                try:
                    # 如果失败，尝试将单引号替换为双引号
                    fixed_content = detection_result.content.replace("'", '"')
                    json_content = json.loads(fixed_content)
                except json.JSONDecodeError:
                    try:
                        # 如果还是失败，尝试使用 ast.literal_eval
                        json_content = ast.literal_eval(detection_result.content)
                    except (ValueError, SyntaxError) as e:
                        logger.error(f"无法解析AI返回的内容: {detection_result.content}, 错误: {e}")
                        json_content = {"success": False, "message": "AI返回内容解析失败"}
        return {
            "success": True,
            "is_consistent": json_content.get("success", False),
            "current_state": json_content.get("content", ""),
            "expected_state": request.expected_screen_state,
            "message": json_content.get("message", "")
        }
    except Exception as e:
        logger.error(f"验证屏幕状态失败: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.post("/random_test_screen")
async def api_random_test_screen(request: RandomTestScreenRequest):
    """随机测试屏幕API（不调用大模型，直接随机生成操作）"""
    try:
        # 这里不再调用大模型，而是直接随机生成一个操作步骤
        # 坐标使用 0~1000 的逻辑坐标，前端会按 4000x3000 进行缩放
        # 同时需要保证坐标落在数据库中存储的屏幕区域 bbox 内

        # 简单利用历史操作数量，增加一点"随机性"，但不做复杂分析
        history_count = len(request.history_operations or [])
        # logger.info(f"随机测试生成步骤，历史操作数量: {history_count}")

        # 从数据库获取最新的屏幕区域 bbox（4000×3000 坐标系）
        bbox_1000 = None
        try:
            async with get_db() as db:
                result = await db.execute(
                    select(ScreenBbox)
                    .order_by(ScreenBbox.created_at.desc())
                    .limit(1)
                )
                latest_bbox = result.scalar_one_or_none()

                if latest_bbox:
                    # 将 4000×3000 的 bbox 转换为 0~1000 的逻辑坐标范围
                    x_4000 = latest_bbox.x_4000
                    y_3000 = latest_bbox.y_3000
                    width_4000 = latest_bbox.width_4000
                    height_3000 = latest_bbox.height_3000

                    x_min = int(x_4000 * 1000 / 4000)
                    y_min = int(y_3000 * 1000 / 3000)
                    x_max = int((x_4000 + width_4000) * 1000 / 4000)
                    y_max = int((y_3000 + height_3000) * 1000 / 3000)

                    # 做一下边界和宽高的保护
                    x_min = max(0, min(1000, x_min))
                    y_min = max(0, min(1000, y_min))
                    x_max = max(0, min(1000, x_max))
                    y_max = max(0, min(1000, y_max))

                    if x_max <= x_min:
                        x_max = min(1000, x_min + 10)
                    if y_max <= y_min:
                        y_max = min(1000, y_min + 10)

                    bbox_1000 = (x_min, y_min, x_max, y_max)
        except Exception as e:
            logger.warning(f"获取屏幕 bbox 失败: {e}，使用默认值")

        # 如果没有获取到 bbox，使用默认值 (0, 0, 1000, 1000)
        if not bbox_1000:
            bbox_1000 = (0, 0, 1000, 1000)

        x_min, y_min, x_max, y_max = bbox_1000

        # 随机选择操作类型：CLICK 70%, DOUBLE_CLICK 20%, SWIPE 10%
        rand = random.random()
        if rand < 0.7:
            step_type = "CLICK"
        elif rand < 0.9:
            step_type = "DOUBLE_CLICK"
        else:
            step_type = "SWIPE"

        # 在 bbox 范围内随机生成坐标
        if step_type in ("CLICK", "DOUBLE_CLICK"):
            x = random.randint(x_min, x_max)
            y = random.randint(y_min, y_max)
            return {
                "success": True,
                "step": {"step_type": step_type, "coordinates": {"x": x, "y": y}},
            }
        else:  # SWIPE
            x1 = random.randint(x_min, x_max)
            y1 = random.randint(y_min, y_max)
            x2 = random.randint(x_min, x_max)
            y2 = random.randint(y_min, y_max)
            # 确保 x2 > x1 或 y2 > y1，避免零长度滑动
            if abs(x2 - x1) < 10:
                x2 = min(x_max, x1 + 10)
            if abs(y2 - y1) < 10:
                y2 = min(y_max, y1 + 10)
            return {
                "success": True,
                "step": {
                    "step_type": step_type,
                    "coordinates": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                },
            }
    except Exception as e:
        logger.error(f"随机测试屏幕API错误: {e}")
        return {
            "success": False,
            "error": str(e)
        }

@router.post("/save_screen_bbox")
async def api_save_screen_bbox(request: ScreenBboxRequest):
    """保存屏幕Bbox API"""
    try:
        async with get_db() as db:
            # 先删除旧的bbox（只保留最新的一个）
            await db.execute(delete(ScreenBbox))

            # 插入新的bbox
            new_bbox = ScreenBbox(
                x_960=request.x_960,
                y_720=request.y_720,
                width_960=request.width_960,
                height_720=request.height_720,
                x_4000=request.x_4000,
                y_3000=request.y_3000,
                width_4000=request.width_4000,
                height_3000=request.height_3000,
            )
            db.add(new_bbox)

        return {
            "success": True,
            "message": "Bbox保存成功"
        }
    except Exception as e:
        logger.error(f"保存屏幕Bbox API错误: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.get("/get_screen_bbox")
async def api_get_screen_bbox():
    """获取屏幕Bbox API"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(ScreenBbox)
                .order_by(ScreenBbox.created_at.desc())
                .limit(1)
            )
            bbox = result.scalar_one_or_none()

            if bbox:
                return {
                    "success": True,
                    "bbox": {
                        "id": bbox.id,
                        "x_960": bbox.x_960,
                        "y_720": bbox.y_720,
                        "width_960": bbox.width_960,
                        "height_720": bbox.height_720,
                        "x_4000": bbox.x_4000,
                        "y_3000": bbox.y_3000,
                        "width_4000": bbox.width_4000,
                        "height_3000": bbox.height_3000,
                        "created_at": bbox.created_at.isoformat() if bbox.created_at else None
                    }
                }
            else:
                return {
                    "success": True,
                    "bbox": None
                }
    except Exception as e:
        logger.error(f"获取屏幕Bbox API错误: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.post("/detect_screen_roi")
async def api_detect_screen_roi(request: IdentifyScreenRequest):
    """
    自动检测屏幕 ROI 区域

    调用 ROI 算法识别屏幕区域，返回识别结果供用户确认
    不会自动保存，用户确认后才调用 /save_screen_bbox 保存
    """
    try:
        import cv2
        import numpy as np
        import sys
        import os
        # 添加项目根目录到路径
        current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        project_root = os.path.dirname(current_dir)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)

        from hardware.screen_roi_extractor import ScreenROIDetector

        # 解码图像
        image_bytes = base64.b64decode(request.image_base64)
        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if frame is None:
            return {
                "success": False,
                "error": "图像解码失败"
            }

        h, w = frame.shape[:2]

        # 运行 ROI 检测
        detector = ScreenROIDetector()
        bbox = detector.detect_screen(frame)

        if bbox is None:
            return {
                "success": False,
                "error": "未能识别到屏幕区域"
            }

        # 转换为多种坐标系
        x, y, bw, bh = bbox

        # 当前帧像素坐标 -> 4000x3000 坐标系
        scale_x = 4000 / w
        scale_y = 3000 / h

        bbox_4000 = {
            "x": int(x * scale_x),
            "y": int(y * scale_y),
            "width": int(bw * scale_x),
            "height": int(bh * scale_y)
        }

        # 960x720 坐标系（前端显示用）
        scale_x_960 = 960 / w
        scale_y_720 = 720 / h

        bbox_960 = {
            "x": int(x * scale_x_960),
            "y": int(y * scale_y_720),
            "width": int(bw * scale_x_960),
            "height": int(bh * scale_y_720)
        }

        logger.info(f"ROI 自动识别成功: frame={w}x{h}, bbox={bbox}, bbox_4000={bbox_4000}")

        return {
            "success": True,
            "bbox_frame": {"x": x, "y": y, "width": bw, "height": bh},
            "bbox_4000": bbox_4000,
            "bbox_960": bbox_960,
            "frame_size": {"width": w, "height": h}
        }

    except Exception as e:
        logger.error(f"ROI 自动识别失败: {e}")
        return {
            "success": False,
            "error": str(e)
        }
