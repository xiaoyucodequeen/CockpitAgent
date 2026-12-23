"""AI测试相关路由"""
import asyncio
import base64
import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

import cv2
import numpy as np
from agents.screen_agents import (
    bbox_agent,
    condition_check_agent,
)
from agno.agent import Agent
from agno.exceptions import RunCancelledException
from agno.media import Image
from agno.run import RunContext
from agno.run.cancel import raise_if_cancelled
from config.settings import MODEL_ID, MODEL_API_KEY
from database import get_db
from database.models.llm_test import ChatSession, ChatMessage
from decorators.robot_status import require_robot_ready
from fastapi import APIRouter, HTTPException, Query, Response
from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager
from managers.real_trajectory_collector import get_real_trajectory_collector
from models.schemas import (
    ChatSessionCreate, ChatSessionResponse, ChatMessageResponse, ChatHistoryResponse
)
from pydantic import BaseModel
from sqlalchemy import select, delete, update, desc
from utils.benchmark_catalog import (
    CATALOG_NAME as BENCHMARK_CATALOG_NAME,
    benchmark_instruction_matches,
    find_benchmark_tasks,
    get_benchmark_task,
)
from utils.task_timing import TaskRunTiming
from utils.websocket_utils import get_frame_with_roi as get_frame_from_websocket

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai-test", tags=["ai-test"])

# 全局管理器实例（将在main.py中注入）
manager: ConnectionManager = None  # type: ignore
operation_manager: OperationManager = None  # type: ignore
todo_list_manager = None  # type: ignore
uog_capture_manager = None  # type: ignore

# Formal timing remains in memory after a task ends.  It reaches the analysis
# JSONL files only after the operator explicitly accepts it in the frontend.
_pending_rq2_timings: dict[str, TaskRunTiming] = {}
_rq2_timing_decisions: dict[str, dict] = {}
_active_appagent_tasks: dict[str, asyncio.Task] = {}

# 调试数据保存目录
DEBUG_DATA_DIR = Path("tmp/ai_test_debug")
DEBUG_DATA_DIR.mkdir(parents=True, exist_ok=True)


def set_managers(mgr: ConnectionManager, op_mgr: OperationManager, td_mgr=None):
    """设置管理器实例"""
    global manager, operation_manager, todo_list_manager
    manager = mgr
    operation_manager = op_mgr
    todo_list_manager = td_mgr


def set_uog_capture_manager(capture_mgr):
    """注入 AI 测试 UOG 单步采集管理器。"""
    global uog_capture_manager
    uog_capture_manager = capture_mgr


async def get_debug_mode() -> bool:
    """
    从数据库获取调试模式设置

    Returns:
        bool: 如果调试模式开启返回True，否则返回False
    """
    try:
        from database import get_db
        from database.models.settings import TestSettings

        async with get_db() as db:
            result = await db.execute(
                select(TestSettings.debug_mode).where(TestSettings.id == 1)
            )
            debug_mode = result.scalar_one_or_none()

            if debug_mode is not None:
                return debug_mode
            else:
                # 如果没有记录，返回默认值False
                logger.warning("未找到测试设置记录，使用默认调试模式：False")
                return False
    except Exception as e:
        logger.error(f"获取调试模式设置失败: {e}，使用默认值：False")
        return False


class AITestRequest(BaseModel):
    """AI测试请求"""
    message: str
    chat_session_id: Optional[str] = None  # 关联的聊天会话ID
    check_black_screen_each_step: bool = False  # 是否每步检查黑屏（默认不检查）
    max_steps: int = 20  # 最大执行步数
    # 实验方法：正式任务实验使用 B1/B4，外部基线保留独立入口。
    baseline: str = "B4"  # B1, B4, B-Robo, B-AppAgent
    # 下列字段供兼容调用方和采集/调试流程使用；B1/B4 会由后端 Profile 覆盖。
    enable_knowledge: Optional[bool] = None
    enable_safety: Optional[bool] = None
    execution_mode: str = "physical"  # physical 或调试用 oracle
    noise_level_mm: int = 0  # 物理执行噪声等级
    task_type: str = "atomic"  # atomic / sequential / conditional / cross_app / long_horizon / exploration
    device_id: str = "default"  # 设备 ID（UOG 隔离）
    appagent_doc_source: Literal["auto_docs", "uog_replay_docs"] = "auto_docs"
    # Phase-3 PSE + UOG 局部上下文开关
    enable_pse: Optional[bool] = True  # PageStateEstimator 页面估计
    enable_local_context: Optional[bool] = True  # UOG 局部上下文注入
    model_size: Optional[str] = None  # UI-TARS model: 7B / 2B / quantized / quantized_minimal / ...
    terminate_verifier: str = "qwen"  # qwen / doubao, final terminate verification only
    # RQ2 metadata. task_id is optional because exact benchmark instructions
    # are resolved automatically from the active versioned benchmark catalog.
    task_id: Optional[str] = None
    repeat_index: int = 1
    timeout_ms: Optional[int] = None  # None/0 keeps the existing unlimited behavior
    enable_rq2_timing: bool = True
    # 完整泊车必须显式声明；仅凭“点击泊入/泊出”等自然语言不会启动车辆。
    parking_operation: Optional[Literal["park_in", "park_out"]] = None
    parking_direction: Optional[Literal["left", "forward", "right"]] = None


class AITestResponse(BaseModel):
    """AI测试响应"""
    success: bool
    message: str
    content: Optional[str] = None


@dataclass(frozen=True)
class ExperimentProfile:
    """Backend-authoritative runtime profile for a formal experiment method."""

    baseline: str
    name: str
    model_size: str
    enable_context: bool
    enable_safety: bool
    enable_action_verifier: bool
    direct_mode: bool
    use_distilled: bool
    enable_uog_controller: bool
    enable_pse: bool
    enable_local_context: bool
    execution_mode: str = "physical"
    allowed_model_sizes: tuple[str, ...] = ()


FORMAL_EXPERIMENT_PROFILES = {
    "B1": ExperimentProfile(
        baseline="B1",
        name="LLM-only",
        model_size="doubao",
        enable_context=False,
        enable_safety=True,
        enable_action_verifier=False,
        direct_mode=True,
        use_distilled=False,
        enable_uog_controller=False,
        enable_pse=False,
        enable_local_context=False,
    ),
    "B4": ExperimentProfile(
        baseline="B4",
        name="Full",
        model_size="doubao-distilled-2b",
        enable_context=False,
        enable_safety=True,
        enable_action_verifier=False,
        direct_mode=False,
        use_distilled=False,
        enable_uog_controller=True,
        enable_pse=True,
        enable_local_context=False,
        allowed_model_sizes=(
            "doubao-distilled-2b",
            "quantized-distilled-2b",
        ),
    ),
}

DEPRECATED_EXPERIMENT_BASELINES = {"B3", "B5", "B6"}


def get_formal_experiment_profile(
    baseline: str,
) -> Optional[ExperimentProfile]:
    """Return the fixed profile for a formal in-house experiment method."""

    return FORMAL_EXPERIMENT_PROFILES.get(str(baseline or "").upper())


class UOGCaptureStartRequest(BaseModel):
    instruction: str
    chat_session_id: Optional[str] = None
    model_size: str = "distilled-c"
    enable_safety: bool = True
    execution_mode: str = "physical"
    noise_level_mm: int = 0
    device_id: str = "default"


class UOGCapturePageSelection(BaseModel):
    page_id: Optional[str] = None
    new_page_name: Optional[str] = None


class UOGCaptureConfirmRequest(BaseModel):
    source: UOGCapturePageSelection
    target: UOGCapturePageSelection
    trigger_name: Optional[str] = None


def _require_uog_capture_manager():
    if uog_capture_manager is None:
        raise HTTPException(
            status_code=503,
            detail="UOG 单步采集管理器未初始化，请检查 CV-PSE 配置",
        )
    return uog_capture_manager


def _raise_capture_http_error(exc: Exception):
    from managers.uog_capture_manager import (
        UOGCaptureConflict,
        UOGCaptureError,
    )

    if isinstance(exc, KeyError):
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    if isinstance(exc, UOGCaptureConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, UOGCaptureError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    logger.exception("UOG 单步采集接口失败")
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/uog-capture/start")
async def start_uog_capture(request: UOGCaptureStartRequest):
    """启动一次且仅一次模型定位与点击，随后进入人工确认。"""
    capture_mgr = _require_uog_capture_manager()
    try:
        chat_session_id = request.chat_session_id
        if not chat_session_id:
            session = await _create_chat_session_internal(
                title=request.instruction
            )
            chat_session_id = session.session_id
        else:
            async with get_db() as db:
                result = await db.execute(
                    select(ChatSession).where(
                        ChatSession.session_id == chat_session_id
                    )
                )
                if result.scalar_one_or_none() is None:
                    db.add(
                        ChatSession(
                            session_id=chat_session_id,
                            title=request.instruction[:30] or "UOG 单步采集",
                        )
                    )
                    await db.commit()

        capture = await capture_mgr.start_capture(
            instruction=request.instruction,
            chat_session_id=chat_session_id,
            model_size=request.model_size,
            enable_safety=request.enable_safety,
            execution_mode=request.execution_mode,
            noise_level_mm=request.noise_level_mm,
            device_id=request.device_id,
        )
        try:
            await _update_chat_session_test(
                chat_session_id, capture["capture_id"]
            )
            await _save_chat_message(
                session_id=chat_session_id,
                role="user",
                content=request.instruction,
            )
            await _save_chat_message(
                session_id=chat_session_id,
                role="assistant",
                content="UOG 单步采集已启动，系统只会定位并点击一次。",
                message_type="progress",
                msg_metadata={
                    "mode": "uog_capture",
                    "capture_id": capture["capture_id"],
                },
                test_session_id=capture["capture_id"],
            )
        except Exception as exc:
            # Chat history is auxiliary. Never hide a live physical capture
            # from the caller merely because history persistence failed.
            logger.warning("UOG 单步采集聊天记录保存失败: %s", exc)
        return {
            "success": True,
            "chat_session_id": chat_session_id,
            **capture,
        }
    except HTTPException:
        raise
    except Exception as exc:
        _raise_capture_http_error(exc)


@router.get("/uog-capture/{capture_id}")
async def get_uog_capture(capture_id: str):
    capture_mgr = _require_uog_capture_manager()
    try:
        return await capture_mgr.get_capture(capture_id)
    except Exception as exc:
        _raise_capture_http_error(exc)


@router.get("/uog-capture/{capture_id}/image/{kind}")
async def get_uog_capture_image(capture_id: str, kind: str):
    capture_mgr = _require_uog_capture_manager()
    try:
        frame = await capture_mgr.get_image(capture_id, kind)
        return Response(
            content=frame,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        _raise_capture_http_error(exc)


@router.post("/uog-capture/{capture_id}/confirm")
async def confirm_uog_capture(
    capture_id: str,
    request: UOGCaptureConfirmRequest,
):
    capture_mgr = _require_uog_capture_manager()
    try:
        capture = await capture_mgr.confirm_capture(
            capture_id,
            source=request.source.model_dump(),
            target=request.target.model_dump(),
            trigger_name=request.trigger_name,
        )
        chat_session_id = capture.get("chat_session_id")
        if chat_session_id:
            try:
                await _save_chat_message(
                    session_id=chat_session_id,
                    role="assistant",
                    content=capture.get("stage_message") or "UOG 采集已确认",
                    msg_metadata={
                        "mode": "uog_capture",
                        "capture_id": capture_id,
                        "confirmed": True,
                    },
                    test_session_id=capture_id,
                )
            except Exception as exc:
                logger.warning("UOG 确认结果聊天记录保存失败: %s", exc)
        return {"success": True, **capture}
    except Exception as exc:
        _raise_capture_http_error(exc)


@router.post("/uog-capture/{capture_id}/analyze-target")
async def analyze_uog_capture_target(capture_id: str):
    capture_mgr = _require_uog_capture_manager()
    try:
        capture = await capture_mgr.analyze_target_as_new_page(capture_id)
        return {"success": True, **capture}
    except Exception as exc:
        _raise_capture_http_error(exc)


@router.post("/uog-capture/{capture_id}/discard")
async def discard_uog_capture(capture_id: str):
    capture_mgr = _require_uog_capture_manager()
    try:
        capture = await capture_mgr.discard_capture(capture_id)
        return {"success": True, **capture}
    except Exception as exc:
        _raise_capture_http_error(exc)


class RealTrajectoryCandidateRequest(BaseModel):
    """一次性真实轨迹候选请求。"""

    candidate_id: str


@router.get("/distillation/real-trajectory/{candidate_id}")
async def get_real_trajectory_candidate(candidate_id: str):
    """返回任务成功后待人工确认的Click+Wait+Done轨迹预览。"""
    try:
        collector = get_real_trajectory_collector()
        return await asyncio.to_thread(
            collector.get_candidate_preview, candidate_id.strip()
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/distillation/save-real-trajectory")
async def save_real_trajectory(request: RealTrajectoryCandidateRequest):
    """人工确认后一次性保存完整Click+Wait+Done轨迹。"""
    try:
        collector = get_real_trajectory_collector()
        result = await asyncio.to_thread(
            collector.save_candidate, request.candidate_id.strip()
        )
        return {"success": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/distillation/discard-real-trajectory")
async def discard_real_trajectory(request: RealTrajectoryCandidateRequest):
    """放弃候选，不写入任何训练数据。"""
    collector = get_real_trajectory_collector()
    discarded = collector.discard_candidate(request.candidate_id.strip())
    if not discarded:
        raise HTTPException(status_code=404, detail="采集候选不存在、已处理或已过期")
    return {"success": True, "discarded": True}


def save_debug_data(image_bytes: bytes, bbox: dict, component_name: str, step_input: str):
    """
    保存调试数据：图像和bbox信息
    
    Args:
        image_bytes: 图像字节数据
        bbox: bbox字典，包含x1, y1, x2, y2
        component_name: 组件名称
        step_input: 步骤输入内容
    """
    try:
        # 创建时间戳目录（包含毫秒以避免冲突）
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]  # 包含毫秒
        step_dir = DEBUG_DATA_DIR / timestamp
        step_dir.mkdir(parents=True, exist_ok=True)
        
        # 从字节数据加载图像
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if img is None:
            logger.error("无法解码图像数据")
            return
        
        # 获取实际图像尺寸（OpenCV格式：height, width）
        img_height, img_width = img.shape[:2]
        logger.debug(f"实际图像尺寸: {img_width}×{img_height}")
        
        # 获取bbox坐标
        # 注意：传入的bbox已经是1280×960的坐标了（在custom_execution_function中已从1000×1000转换）
        # 参考test_bbox.py的实现：bbox坐标是从1000×1000转换到1280×960的
        # 转换公式：x1 = bbox.x1 * 1280 / 1000, y1 = bbox.y1 * 960 / 1000
        x1_raw = bbox.get('x1', 0)
        y1_raw = bbox.get('y1', 0)
        x2_raw = bbox.get('x2', 0)
        y2_raw = bbox.get('y2', 0)
        
        # 参考test_bbox.py：直接使用浮点数坐标，不提前取整
        # 图像尺寸应该是1280×960（从agent.py发送的，在agent.py中resize到1280×960）
        # 参考test_bbox.py第114-117行：直接使用转换后的坐标，保持浮点数精度
        if img_width == 1280 and img_height == 960:
            # 图像尺寸正确，直接使用bbox坐标（保持浮点数精度）
            # 参考test_bbox.py：直接使用，不取整
            x1 = float(x1_raw)
            y1 = float(y1_raw)
            x2 = float(x2_raw)
            y2 = float(y2_raw)
        else:
            # 图像尺寸不匹配，按比例调整（虽然理论上不应该发生）
            scale_x = img_width / 1280.0
            scale_y = img_height / 960.0
            x1 = float(x1_raw) * scale_x
            y1 = float(y1_raw) * scale_y
            x2 = float(x2_raw) * scale_x
            y2 = float(y2_raw) * scale_y
            logger.warning(f"图像尺寸不匹配: 预期1280×960, 实际{img_width}×{img_height}, 已按比例调整bbox")
        
        # 确保bbox坐标在图像范围内（参考test_bbox.py第260-267行的验证逻辑）
        x1 = max(0, min(x1, img_width - 1))
        y1 = max(0, min(y1, img_height - 1))
        x2 = max(x1 + 1, min(x2, img_width))
        y2 = max(y1 + 1, min(y2, img_height))
        
        # 转换为整数用于绘制（在最后一步才取整，保持精度）
        x1_int = int(round(x1))
        y1_int = int(round(y1))
        x2_int = int(round(x2))
        y2_int = int(round(y2))
        
        # 计算中心点
        center_x = int(round((x1 + x2) / 2))
        center_y = int(round((y1 + y2) / 2))
        
        # 在图像上绘制bbox矩形框（绿色，线宽3）
        # 使用取整后的坐标进行绘制
        cv2.rectangle(img, (x1_int, y1_int), (x2_int, y2_int), (0, 255, 0), 3)
        
        # 绘制中心点（红色十字）
        cross_size = 10
        cv2.line(img, (center_x - cross_size, center_y), (center_x + cross_size, center_y), (0, 0, 255), 2)
        cv2.line(img, (center_x, center_y - cross_size), (center_x, center_y + cross_size), (0, 0, 255), 2)
        
        # 绘制中心点圆圈
        cv2.circle(img, (center_x, center_y), 5, (0, 0, 255), 2)
        
        # 添加文本标签
        label_text = f"{component_name}"
        coord_text = f"({center_x}, {center_y})"
        bbox_text = f"[{x1_int},{y1_int}]-[{x2_int},{y2_int}]"
        
        # 计算文本位置（bbox左上角上方）
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.6
        thickness = 2
        
        # 获取文本尺寸
        (label_width, label_height), baseline = cv2.getTextSize(label_text, font, font_scale, thickness)
        (coord_width, coord_height), _ = cv2.getTextSize(coord_text, font, font_scale, thickness)
        (bbox_width, bbox_height), _ = cv2.getTextSize(bbox_text, font, font_scale * 0.8, thickness)
        
        # 文本背景位置（使用取整后的坐标）
        text_x = x1_int
        text_y = y1_int - label_height - coord_height - bbox_height - 15
        
        # 如果文本超出图像上边界，放在bbox内部
        if text_y < 20:
            text_y = y1_int + 20
        
        # 绘制文本背景
        bg_height = label_height + coord_height + bbox_height + 10
        bg_width = max(label_width, coord_width, bbox_width) + 10
        cv2.rectangle(img, (text_x - 5, text_y - label_height - 5), 
                     (text_x + bg_width, text_y + bbox_height + 5), (0, 0, 0), -1)
        cv2.rectangle(img, (text_x - 5, text_y - label_height - 5), 
                     (text_x + bg_width, text_y + bbox_height + 5), (255, 255, 255), 1)
        
        # 绘制文本
        cv2.putText(img, label_text, (text_x, text_y), font, font_scale, (255, 255, 255), thickness)
        cv2.putText(img, coord_text, (text_x, text_y + label_height + 5), font, font_scale, (0, 255, 255), thickness)
        cv2.putText(img, bbox_text, (text_x, text_y + label_height + coord_height + 10), 
                   font, font_scale * 0.8, (200, 200, 200), thickness)
        
        # 保存标记后的图像
        image_filename = f"bbox_{component_name}_{timestamp}.jpg"
        image_path = step_dir / image_filename
        cv2.imwrite(str(image_path), img)
        
        # 保存bbox信息到JSON文件
        bbox_info = {
            "timestamp": timestamp,
            "component_name": component_name,
            "step_input": step_input,
            "bbox": {
                "x1": x1_int,
                "y1": y1_int,
                "x2": x2_int,
                "y2": y2_int
            },
            "bbox_raw": {
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2
            },
            "image_size": {
                "width": img_width,
                "height": img_height
            },
            "center": {
                "x": center_x,
                "y": center_y
            },
            "image_path": str(image_path.relative_to(DEBUG_DATA_DIR))
        }
        
        bbox_filename = f"bbox_info_{timestamp}.json"
        bbox_path = step_dir / bbox_filename
        with open(bbox_path, 'w', encoding='utf-8') as f:
            json.dump(bbox_info, f, ensure_ascii=False, indent=2)
        
        logger.info(f"调试数据已保存: {step_dir}")

    except Exception as e:
        logger.error(f"保存调试数据时出错: {e}", exc_info=True)


async def _notify_todo_list_update(session_id: str, level: str, message: str, steps: list = None, status: str = None):
    """通过WebSocket通知前端TODO LIST更新

    Args:
        session_id: TODO LIST会话ID
        level: 日志级别 (info, success, warning, error)
        message: 消息内容
        steps: 步骤列表（可选）
        status: 会话状态（可选）
    """
    try:
        # 使用全局的 todo_list_manager（在文件顶部已经导入）
        global todo_list_manager

        if manager and manager.active_connections and todo_list_manager:
            # 如果没有提供 steps 和 status，从数据库获取最新的会话信息
            if steps is None or status is None:
                session = await todo_list_manager.get_session(session_id)
                if session:
                    if steps is None:
                        # 获取步骤列表
                        step_list = await todo_list_manager.get_session_steps(session_id)
                        steps = [s.model_dump() if hasattr(s, 'model_dump') else s for s in step_list]
                        logger.info(f"从数据库获取到 {len(steps)} 个步骤")
                    if status is None:
                        status = session.status
                else:
                    logger.warning(f"无法找到 session: {session_id}")
                    return

            notification = {
                "type": "todo_list_update",
                "data": {
                    "session_id": session_id,
                    "level": level,
                    "message": message,
                    "steps": steps,
                    "status": status
                }
            }

            # 调试日志
            logger.debug(f"准备发送TODO LIST更新: session_id={session_id}, level={level}, steps_count={len(steps) if steps else 0}, status={status}")

            # 向所有活跃连接发送通知
            for connection in manager.active_connections:
                try:
                    await connection.send_text(json.dumps(notification, ensure_ascii=False))
                except Exception as e:
                    logger.error(f"发送TODO LIST更新到单个连接失败: {e}")

            logger.debug(f"已发送TODO LIST更新通知: {session_id} - {message} (status: {status})")
        else:
            logger.warning(f"无法发送TODO LIST更新: manager={manager is not None}, connections={len(manager.active_connections) if manager else 0}, todo_list_manager={todo_list_manager is not None}")
    except Exception as e:
        logger.error(f"发送TODO LIST更新通知失败: {e}", exc_info=True)


async def _offer_rq2_timing_for_confirmation(rq2_timing: TaskRunTiming) -> None:
    """Finalize in memory and ask the frontend whether to persist the run."""

    result = rq2_timing.finalize_staged(persist=False)
    if not rq2_timing.enabled or result is None or not rq2_timing.session_id:
        return

    session_id = rq2_timing.session_id
    _pending_rq2_timings[session_id] = rq2_timing
    run = result["run"]
    notification = {
        "type": "rq2_timing_pending",
        "data": {
            "session_id": session_id,
            "run_id": run["run_id"],
            "task_id": run.get("task_id"),
            "method": run.get("method"),
            "run_outcome": run.get("run_outcome"),
            "task_total_ms": run.get("task_total_ms"),
        },
    }
    if manager and manager.active_connections:
        await manager.broadcast(json.dumps(notification, ensure_ascii=False))


@router.get("/timing/{session_id}/pending")
async def get_pending_rq2_timing(session_id: str):
    """Recover a timing confirmation that may have missed its WebSocket delivery."""

    timing = _pending_rq2_timings.get(session_id)
    if timing is not None:
        result = timing.finalize_staged(persist=False)
        if result is not None:
            run = result["run"]
            return {
                "success": True,
                "pending": True,
                "data": {
                    "session_id": session_id,
                    "run_id": run["run_id"],
                    "task_id": run.get("task_id"),
                    "method": run.get("method"),
                    "run_outcome": run.get("run_outcome"),
                    "task_total_ms": run.get("task_total_ms"),
                },
            }
    return {
        "success": True,
        "pending": False,
        "decision": _rq2_timing_decisions.get(session_id),
    }


@router.post("/timing/{session_id}/save")
async def save_rq2_timing(session_id: str):
    """Persist one operator-approved timing run."""

    previous = _rq2_timing_decisions.get(session_id)
    if previous and previous["decision"] == "saved":
        return {"success": True, "already_decided": True, **previous}
    if previous and previous["decision"] == "discarded":
        raise HTTPException(status_code=409, detail="该计时记录已选择不写入")

    timing = _pending_rq2_timings.get(session_id)
    if timing is None:
        raise HTTPException(status_code=404, detail="没有待确认的计时记录")
    timing.persist_finalized()
    _pending_rq2_timings.pop(session_id, None)
    decision = {"decision": "saved", "run_id": timing.run_id}
    _rq2_timing_decisions[session_id] = decision
    return {"success": True, **decision}


@router.post("/timing/{session_id}/discard")
async def discard_rq2_timing(session_id: str):
    """Drop one rejected timing run without writing formal experiment data."""

    previous = _rq2_timing_decisions.get(session_id)
    if previous and previous["decision"] == "discarded":
        return {"success": True, "already_decided": True, **previous}
    if previous and previous["decision"] == "saved":
        raise HTTPException(status_code=409, detail="该计时记录已经写入")

    timing = _pending_rq2_timings.pop(session_id, None)
    if timing is None:
        raise HTTPException(status_code=404, detail="没有待确认的计时记录")
    decision = {"decision": "discarded", "run_id": timing.run_id}
    _rq2_timing_decisions[session_id] = decision
    return {"success": True, **decision}


# ===== 内部辅助函数 =====

async def _create_chat_session_internal(title: str = None) -> ChatSession:
    """内部函数：创建聊天会话"""
    session_id = str(uuid.uuid4())
    default_title = title[:20] + "..." if title and len(title) > 20 else (title or "新会话")

    async with get_db() as db:
        session = ChatSession(
            session_id=session_id,
            title=default_title,
            status="active"
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        return session


async def _save_chat_message(
    session_id: str,
    role: str,
    content: str,
    message_type: str = "text",
    msg_metadata: dict = None,
    test_session_id: str = None
) -> ChatMessage:
    """保存聊天消息到数据库"""
    message_id = str(uuid.uuid4())

    async with get_db() as db:
        message = ChatMessage(
            message_id=message_id,
            session_id=session_id,
            role=role,
            content=content,
            message_type=message_type,
            msg_metadata=msg_metadata,
            test_session_id=test_session_id
        )
        db.add(message)
        await db.commit()
        await db.refresh(message)
        return message


async def _update_chat_session_test(session_id: str, test_session_id: str):
    """更新聊天会话关联的测试会话"""
    async with get_db() as db:
        await db.execute(
            update(ChatSession)
            .where(ChatSession.session_id == session_id)
            .values(test_session_id=test_session_id, updated_at=datetime.utcnow())
        )
        await db.commit()


def _derive_ablation_flags(
    baseline: str,
    explicit_knowledge: Optional[bool],
    explicit_safety: Optional[bool],
) -> tuple[bool, bool, bool, bool, bool]:
    """兼容旧调用方的五元开关接口。

    正式实验的 B1/B4 由 ``FORMAL_EXPERIMENT_PROFILES`` 唯一定义；
    B2B 和外部 baseline 保留原有内部行为，不在前端正式消融中展示。

    Returns:
        (enable_context, enable_safety, enable_action_verifier, direct_mode, use_distilled)
    """
    baseline = baseline.upper()
    profile = get_formal_experiment_profile(baseline)
    if profile is not None:
        return (
            profile.enable_context,
            profile.enable_safety,
            profile.enable_action_verifier,
            profile.direct_mode,
            profile.use_distilled,
        )
    if baseline == "B2B":
        return True, True, True, True, True
    elif baseline == "B-ROBO":
        return True, True, True, False, False
    elif baseline == "B-APPAGENT":
        return False, False, False, False, False
    else:
        k = explicit_knowledge if explicit_knowledge is not None else True
        s = explicit_safety if explicit_safety is not None else True
        return k, s, True, False, False


def _parking_module_enabled_for_baseline(baseline: str) -> bool:
    """The dedicated CV/controller parking stack is a Full-only capability."""

    return str(baseline or "").strip().upper() == "B4"


async def ai_test_chat_advanced(request: AITestRequest):
    """高级模式 - UI-TARS / RoboTest 自主测试

    根据 baseline 自动选择 Manager：
    - B1/B4/B2B: UITARSTestManager（Agent S + UI-TARS）
    - B-Robo: RoboTestTestManager（CV+PoP-Center, exploration-only）
    - B-AppAgent: AppAgentTestManager
    """
    request_received_perf_ns = time.perf_counter_ns()
    request_received_timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
    baseline_upper = request.baseline.upper()
    parking_module_enabled = _parking_module_enabled_for_baseline(
        baseline_upper
    )
    direct_parking_intent = None
    if parking_module_enabled:
        from parking_assist.intent import infer_direct_parking_intent

        direct_parking_intent = infer_direct_parking_intent(request.message)
        if request.parking_operation is None and direct_parking_intent is not None:
            request.parking_operation = direct_parking_intent.operation.value
            request.parking_direction = (
                direct_parking_intent.direction.value
                if direct_parking_intent.direction is not None
                else None
            )
            logger.info(
                "[ParkingAssist] 由明确任务文本补齐标注 operation=%s direction=%s",
                request.parking_operation,
                request.parking_direction,
            )
    elif not parking_module_enabled:
        if request.parking_operation is not None:
            logger.info(
                "[ParkingAssist] baseline=%s 不使用专用泊车模块；任务交给原生模型链路",
                baseline_upper,
            )
        request.parking_operation = None
        request.parking_direction = None

    if baseline_upper in DEPRECATED_EXPERIMENT_BASELINES:
        return AITestResponse(
            success=False,
            message=(
                f"baseline '{request.baseline}' 已退出正式实验入口，"
                "请使用 B1 (LLM-only)、B4 (Full)、B-AppAgent 或 B-Robo"
            ),
        )

    formal_profile = get_formal_experiment_profile(baseline_upper)

    # 正式实验的功能开关由后端 Profile 固定。B1 固定模型，B4 允许在
    # 两个共享相同UOG流程的混合策略之间选择。
    if formal_profile is not None:
        allowed_models = formal_profile.allowed_model_sizes or (
            formal_profile.model_size,
        )
        if request.model_size is not None:
            requested_model = request.model_size.lower().replace("_", "-")
            if requested_model not in allowed_models:
                return AITestResponse(
                    success=False,
                    message=(
                        f"{formal_profile.name} 仅支持模型策略 "
                        f"{', '.join(allowed_models)}，不能使用 "
                        f"'{request.model_size}'"
                    ),
                )
            request.model_size = requested_model
        else:
            request.model_size = formal_profile.model_size

    # 非正式/外部路径保留原有模型校验。
    if request.model_size is not None and baseline_upper != "B-APPAGENT":
        normalized_model_size = request.model_size.lower().replace("_", "-")
        valid_driver_models = {
            "quantized",
            "doubao",
            "doubao-distilled-2b",
            "quantized-distilled-2b",
            "distilled-c",
            "uitars-2b-click-done",
        }
        if normalized_model_size not in valid_driver_models:
            return AITestResponse(
                success=False,
                message=(
                    f"不支持的驱动模型 '{request.model_size}'，"
                    f"请选择: {', '.join(sorted(valid_driver_models))}"
                ),
            )
        request.model_size = normalized_model_size
        if normalized_model_size in {
            "doubao-distilled-2b",
            "quantized-distilled-2b",
        } and formal_profile is None:
            # The combined option is a routing strategy built on UOG phases,
            # not a model-server ID. Keep the backend authoritative even if a
            # stale or custom client sends enable_knowledge=false.
            request.enable_knowledge = True

    # 验证 baseline 有效性
    valid_baselines = {"B1", "B4", "B2B", "B-ROBO", "B-APPAGENT"}
    terminate_verifier = request.terminate_verifier.lower()
    if terminate_verifier not in {"qwen", "doubao"}:
        logger.warning(
            "[TerminateVerifier] unsupported provider=%s, fallback=qwen",
            request.terminate_verifier,
        )
        terminate_verifier = "qwen"
    if baseline_upper not in valid_baselines:
        logger.warning(f"不支持的 baseline: {request.baseline}")
        return AITestResponse(
            success=False,
            message=f"baseline '{request.baseline}' 已废弃，请使用: {', '.join(sorted(valid_baselines))}"
        )

    if formal_profile is not None:
        enable_context = formal_profile.enable_context
        enable_safety = formal_profile.enable_safety
        enable_action_verifier = formal_profile.enable_action_verifier
        direct_mode = formal_profile.direct_mode
        use_distilled = formal_profile.use_distilled
        enable_uog_controller = formal_profile.enable_uog_controller
        enable_pse = formal_profile.enable_pse
        enable_local_context = formal_profile.enable_local_context
        execution_mode = formal_profile.execution_mode
    else:
        (
            enable_context,
            enable_safety,
            enable_action_verifier,
            direct_mode,
            use_distilled,
        ) = _derive_ablation_flags(
            request.baseline, request.enable_knowledge, request.enable_safety
        )
        enable_uog_controller = bool(request.enable_knowledge)
        if baseline_upper == "B-APPAGENT":
            enable_uog_controller = False
        enable_pse = (
            request.enable_pse if request.enable_pse is not None else True
        )
        enable_local_context = (
            request.enable_local_context
            if request.enable_local_context is not None
            else True
        )
        execution_mode = request.execution_mode

    benchmark_matches = find_benchmark_tasks(request.message)
    benchmark_task = benchmark_matches[0] if len(benchmark_matches) == 1 else None
    semantic_parking_task_id = None
    if (
        direct_parking_intent is not None
        and request.parking_operation == "park_out"
    ):
        semantic_parking_task_id = {
            "left": "T36",
            "right": "T37",
            "forward": "T38",
        }.get(
            direct_parking_intent.direction.value
            if direct_parking_intent.direction is not None
            else None
        )
        if benchmark_task is None and not benchmark_matches and semantic_parking_task_id:
            benchmark_task = get_benchmark_task(semantic_parking_task_id)
            logger.info(
                "[ParkingAssist] 泊出任务语义映射 task_id=%s instruction=%s",
                semantic_parking_task_id,
                request.message,
            )
    explicit_task_id = str(request.task_id or "").strip().upper() or None
    if explicit_task_id:
        catalog_by_id = get_benchmark_task(explicit_task_id)
        if catalog_by_id is None:
            return AITestResponse(
                success=False,
                message=(
                    f"未知实验编号 {explicit_task_id}；"
                    "请使用当前 benchmark 目录中存在的任务编号"
                ),
            )
        if (
            not benchmark_instruction_matches(catalog_by_id, request.message)
            and explicit_task_id != semantic_parking_task_id
        ):
            return AITestResponse(
                success=False,
                message=(
                    f"实验编号 {explicit_task_id} 与当前任务文本不一致；"
                    "请使用 benchmark 目录中的固定任务文本，或清空实验编号"
                ),
            )
        benchmark_task = catalog_by_id
    elif len(benchmark_matches) > 1:
        matching_ids = "、".join(task["task_id"] for task in benchmark_matches)
        return AITestResponse(
            success=False,
            message=(
                f"当前任务文本对应多个 benchmark 任务（{matching_ids}）；"
                "请填写实验编号以区分不同初始条件"
            ),
        )
    resolved_task_id = explicit_task_id or (
        str(benchmark_task["task_id"]) if benchmark_task is not None else None
    )

    use_robotest = baseline_upper == "B-ROBO"
    use_appagent = baseline_upper == "B-APPAGENT"
    use_uitars = baseline_upper in ("B1", "B4", "B2B")
    if request.parking_direction is not None and request.parking_operation != "park_out":
        return AITestResponse(
            success=False,
            message="parking_direction 只能与 parking_operation=park_out 一起使用",
        )
    if request.parking_operation is not None and baseline_upper != "B4":
        return AITestResponse(
            success=False,
            message="专用泊车模块只属于 B4 Full 执行链路",
        )

    if use_appagent:
        from managers.appagent_test_manager import get_appagent_test_manager
        test_manager = get_appagent_test_manager()
        manager_name = "AppAgentTestManager"
    elif use_robotest:
        from managers.robotest_test_manager import get_robotest_test_manager
        test_manager = get_robotest_test_manager()
        manager_name = "RoboTestTestManager"
    else:
        from managers.uitars_test_manager import get_uitars_test_manager
        test_manager = get_uitars_test_manager()
        manager_name = "UITARSTestManager"

    if test_manager is None:
        logger.error(f"{manager_name} 未初始化")
        return AITestResponse(
            success=False,
            message=f"{manager_name} 未初始化，请检查后端配置"
        )

    method_name = {
        "B1": "llm_only",
        "B4": "full",
        "B-APPAGENT": "appagent",
        "B-ROBO": "robotest",
    }.get(baseline_upper, baseline_upper.casefold())
    rq2_timing = TaskRunTiming(
        method=method_name,
        task_id=resolved_task_id,
        repeat_index=max(1, int(request.repeat_index or 1)),
        action_budget=request.max_steps,
        timeout_ms=request.timeout_ms if request.timeout_ms and request.timeout_ms > 0 else None,
        start_perf_ns=request_received_perf_ns,
        start_timestamp=request_received_timestamp,
        enabled=bool(request.enable_rq2_timing),
        configuration={
            "baseline": baseline_upper,
            "profile": formal_profile.name if formal_profile else baseline_upper,
            "manager": manager_name,
            "model_size": request.model_size or "default",
            "execution_mode": execution_mode,
            "task_type": request.task_type,
            "device_id": request.device_id,
            "enable_uog_controller": enable_uog_controller,
            "enable_pse": enable_pse,
            "enable_context": enable_context,
            "enable_local_context": enable_local_context,
            "enable_safety": enable_safety,
            "enable_action_verifier": enable_action_verifier,
            "parking_operation": request.parking_operation,
            "parking_direction": request.parking_direction,
            "direct_mode": direct_mode,
            "benchmark_catalog": BENCHMARK_CATALOG_NAME,
            "benchmark_task_type": benchmark_task.get("task_type") if benchmark_task else None,
            "benchmark_scenario": benchmark_task.get("scenario") if benchmark_task else None,
        },
    )

    try:
        chat_session_id = request.chat_session_id
        if not chat_session_id:
            session = await _create_chat_session_internal(title=request.message)
            chat_session_id = session.session_id
        else:
            # 前端传了 chat_session_id，先检查数据库是否存在，不存在则创建
            async with get_db() as db:
                result = await db.execute(
                    select(ChatSession).where(ChatSession.session_id == chat_session_id)
                )
                existing = result.scalar_one_or_none()
                if not existing:
                    logger.warning(f"chat_session_id={chat_session_id} 不存在，自动创建")
                    session = ChatSession(
                        session_id=chat_session_id,
                        title=request.message[:30] if request.message else "新会话",
                    )
                    db.add(session)
                    await db.commit()

        await _save_chat_message(
            session_id=chat_session_id,
            role="user",
            content=request.message
        )

        # 自动更新会话标题
        async with get_db() as db:
            result = await db.execute(
                select(ChatSession).where(ChatSession.session_id == chat_session_id)
            )
            chat_session = result.scalar_one_or_none()
            if chat_session and chat_session.title == "新会话":
                new_title = request.message[:20] + "..." if len(request.message) > 20 else request.message
                chat_session.title = new_title
                chat_session.updated_at = datetime.utcnow()
                await db.commit()

        # 创建 TODO session
        session_response = await todo_list_manager.create_session(
            user_instruction=request.message
        )
        session_id = session_response.session_id
        rq2_timing.bind(session_id=session_id, instruction=request.message)

        logger.info(
            "[ExperimentProfile] baseline=%s name=%s manager=%s model=%s "
            "uog=%s pse=%s context=%s local_context=%s safety=%s "
            "verifier=%s direct=%s mode=%s",
            baseline_upper,
            formal_profile.name if formal_profile else baseline_upper,
            manager_name,
            request.model_size or "default",
            enable_uog_controller,
            enable_pse,
            enable_context,
            enable_local_context,
            enable_safety,
            enable_action_verifier,
            direct_mode,
            execution_mode,
        )

        await _update_chat_session_test(chat_session_id, session_id)

        await _save_chat_message(
            session_id=chat_session_id,
            role="assistant",
            content=(
                f"开始 {request.baseline} 测试 "
                f"(context={enable_context}, safety={enable_safety}, "
                f"av={enable_action_verifier}, direct={direct_mode}, distilled={use_distilled})"
            ),
            message_type="progress",
            msg_metadata={
                "mode": "advanced",
                "session_id": session_id,
                "baseline": request.baseline,
            },
            test_session_id=session_id
        )

        await _notify_todo_list_update(
            session_id,
            "info",
            f"开始 {request.baseline} 测试: {request.message}",
            steps=[],
            status="running"
        )

        # 启动异步执行
        async def execute_test_task():
            try:
                async def run_with_timeout(coro):
                    if rq2_timing.timeout_ms:
                        return await asyncio.wait_for(
                            coro,
                            timeout=rq2_timing.timeout_ms / 1000,
                        )
                    return await coro

                if use_appagent:
                    await run_with_timeout(test_manager.execute_test(
                        instruction=request.message,
                        session_id=session_id,
                        max_steps=request.max_steps,
                        check_black_screen=request.check_black_screen_each_step,
                        chat_session_id=chat_session_id,
                        enable_knowledge=False,
                        enable_safety=False,
                        execution_mode=execution_mode,
                        noise_level_mm=request.noise_level_mm,
                        task_type=request.task_type or "exploration",
                        device_id=request.device_id,
                        appagent_doc_source=request.appagent_doc_source,
                        run_timing=rq2_timing,
                    ))
                elif use_robotest:
                    await run_with_timeout(test_manager.execute_test(
                        instruction=request.message,
                        session_id=session_id,
                        max_steps=request.max_steps,
                        check_black_screen=request.check_black_screen_each_step,
                        chat_session_id=chat_session_id,
                        enable_knowledge=False,
                        enable_safety=enable_safety,
                        execution_mode=execution_mode,
                        noise_level_mm=request.noise_level_mm,
                        task_type=request.task_type or "exploration",
                        device_id=request.device_id,
                    ))
                elif use_uitars:
                    await run_with_timeout(test_manager.execute_test(
                        instruction=request.message,
                        session_id=session_id,
                        max_steps=request.max_steps,
                        check_black_screen=request.check_black_screen_each_step,
                        chat_session_id=chat_session_id,
                        enable_knowledge=enable_uog_controller,
                        enable_safety=enable_safety,
                        execution_mode=execution_mode,
                        noise_level_mm=request.noise_level_mm,
                        task_type=request.task_type,
                        device_id=request.device_id,
                        enable_action_verifier=enable_action_verifier,
                        enable_context=enable_context,
                        direct_mode=direct_mode,
                        use_distilled=use_distilled,
                        model_size=request.model_size,
                        terminate_verifier=terminate_verifier,
                        enable_pse=enable_pse,
                        enable_local_context=enable_local_context,
                        run_timing=rq2_timing,
                        parking_operation=request.parking_operation,
                        parking_direction=request.parking_direction,
                        enable_assisted_parking=parking_module_enabled,
                    ))
                else:
                    await run_with_timeout(test_manager.execute_test(
                        instruction=request.message,
                        session_id=session_id,
                        max_steps=request.max_steps,
                        check_black_screen=request.check_black_screen_each_step,
                        chat_session_id=chat_session_id,
                    ))
                await _save_chat_message(
                    session_id=chat_session_id,
                    role="assistant",
                    content="测试执行完成",
                    message_type="text",
                    msg_metadata={"completed": True, "session_id": session_id},
                    test_session_id=session_id
                )
                await _offer_rq2_timing_for_confirmation(rq2_timing)
            except asyncio.CancelledError:
                logger.info("AppAgent 后台任务已立即取消: %s", session_id)
                rq2_timing.stage_terminal(
                    "failure", "cancelled", run_outcome="cancelled"
                )
                await _offer_rq2_timing_for_confirmation(rq2_timing)
                return
            except asyncio.TimeoutError:
                timeout_reason = f"任务超过配置的 {rq2_timing.timeout_ms}ms 超时限制"
                logger.error(timeout_reason)
                await _notify_todo_list_update(
                    session_id,
                    "error",
                    timeout_reason,
                    status="failed",
                )
                rq2_timing.stage_terminal(
                    "failure",
                    timeout_reason,
                    run_outcome="timeout",
                )
                await _offer_rq2_timing_for_confirmation(rq2_timing)
            except Exception as e:
                current_session = await todo_list_manager.get_session(session_id)
                was_cancelled = bool(
                    current_session and current_session.status == "cancelled"
                )
                if was_cancelled:
                    logger.info("测试会话已由用户停止: %s", session_id)
                    rq2_timing.stage_terminal(
                        "failure", "cancelled", run_outcome="cancelled"
                    )
                    await _offer_rq2_timing_for_confirmation(rq2_timing)
                    return
                logger.error(f"测试执行失败: {e}", exc_info=True)
                await _save_chat_message(
                    session_id=chat_session_id,
                    role="assistant",
                    content=f"测试执行失败: {str(e)}",
                    message_type="text",
                    msg_metadata={"error": True, "session_id": session_id},
                    test_session_id=session_id
                )
                await _notify_todo_list_update(
                    session_id,
                    "error",
                    f"测试执行失败: {str(e)}",
                    status="failed"
                )
                rq2_timing.stage_terminal("failure", f"执行异常: {e}")
                await _offer_rq2_timing_for_confirmation(rq2_timing)

        background_task = asyncio.create_task(execute_test_task())
        if use_appagent:
            _active_appagent_tasks[session_id] = background_task

            def clear_appagent_task(completed_task):
                if _active_appagent_tasks.get(session_id) is completed_task:
                    _active_appagent_tasks.pop(session_id, None)

            background_task.add_done_callback(clear_appagent_task)

        return AITestResponse(
            success=True,
            message=f"开始 {request.baseline} 测试",
            content=json.dumps({
                "mode": "advanced",
                "session_id": session_id,
                "chat_session_id": chat_session_id,
                "baseline": request.baseline,
            }, ensure_ascii=False)
        )

    except Exception as e:
        # No task session exists to ask for operator confirmation.  Finalize
        # only in memory and deliberately leave the formal dataset untouched.
        rq2_timing.finalize("failure", f"启动异常: {e}", persist=False)
        logger.error(f"启动测试失败: {e}", exc_info=True)
        return AITestResponse(
            success=False,
            message=f"启动 LLM 测试失败: {str(e)}"
        )


@router.post("/cancel/{session_id}")
async def cancel_ai_test(session_id: str):
    """取消AI测试执行

    Args:
        session_id: TODO LIST 会话ID
    """
    try:
        # 获取会话
        session = await todo_list_manager.get_session(session_id)

        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")

        if session.status in ["completed", "failed", "cancelled"]:
            return {
                "success": True,
                "message": f"会话已处于{session.status}状态",
            }

        # 更新会话状态为已取消
        await todo_list_manager.update_session_status(session_id, "cancelled")

        # 直接通知 UITARSTestManager 取消（避免 DB 轮询延迟导致的假停止）
        try:
            from managers.uitars_test_manager import get_uitars_test_manager
            uitars_mgr = get_uitars_test_manager()
            if uitars_mgr:
                uitars_mgr.cancel_session(session_id)
        except Exception as e:
            logger.warning(f"通知 UITARSTestManager 取消失败: {e}")

        try:
            from managers.appagent_test_manager import get_appagent_test_manager
            appagent_mgr = get_appagent_test_manager()
            if appagent_mgr:
                appagent_mgr.cancel_session(session_id)
        except Exception as e:
            logger.warning(f"通知 AppAgentTestManager 取消失败: {e}")

        appagent_task = _active_appagent_tasks.get(session_id)
        if appagent_task is not None and not appagent_task.done():
            appagent_task.cancel()

        # 通知前端任务已取消
        await _notify_todo_list_update(
            session_id,
            "info",
            "测试已被用户取消",
            status="cancelled"
        )

        logger.info(f"取消AI测试会话: {session_id}")

        return {
            "success": True,
            "message": "AI测试已取消",
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"取消AI测试失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@require_robot_ready
@router.post("/chat", response_model=AITestResponse)
async def ai_test_chat(request: AITestRequest):
    """AI测试对话接口 - 使用高级模式"""
    return await ai_test_chat_advanced(request)


# ===== 多会话聊天管理端点 =====

@router.post("/chat-sessions", response_model=ChatSessionResponse)
async def create_chat_session(request: ChatSessionCreate):
    """创建新的聊天会话"""
    session = await _create_chat_session_internal(title=request.title)
    return ChatSessionResponse(
        id=session.id,
        session_id=session.session_id,
        title=session.title,
        status=session.status,
        test_session_id=session.test_session_id,
        created_at=session.created_at.isoformat(),
        updated_at=session.updated_at.isoformat()
    )


@router.get("/chat-sessions")
async def list_chat_sessions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0)
):
    """列出所有聊天会话（按更新时间倒序）"""
    async with get_db() as db:
        # 获取总数
        count_result = await db.execute(select(ChatSession.id))
        total = len(count_result.all())

        # 获取会话列表
        result = await db.execute(
            select(ChatSession)
            .order_by(desc(ChatSession.updated_at))
            .limit(limit)
            .offset(offset)
        )
        sessions = result.scalars().all()

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "sessions": [
                ChatSessionResponse(
                    id=s.id,
                    session_id=s.session_id,
                    title=s.title,
                    status=s.status,
                    test_session_id=s.test_session_id,
                    created_at=s.created_at.isoformat(),
                    updated_at=s.updated_at.isoformat()
                ) for s in sessions
            ]
        }


@router.get("/chat-sessions/{session_id}", response_model=ChatHistoryResponse)
async def get_chat_session_history(session_id: str):
    """获取聊天会话历史（包含所有消息）"""
    async with get_db() as db:
        # 获取会话
        result = await db.execute(
            select(ChatSession).where(ChatSession.session_id == session_id)
        )
        session = result.scalar_one_or_none()

        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")

        # 获取消息（按时间排序）
        msg_result = await db.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at)
        )
        messages = msg_result.scalars().all()

        return ChatHistoryResponse(
            session=ChatSessionResponse(
                id=session.id,
                session_id=session.session_id,
                title=session.title,
                status=session.status,
                test_session_id=session.test_session_id,
                created_at=session.created_at.isoformat(),
                updated_at=session.updated_at.isoformat()
            ),
            messages=[
                ChatMessageResponse(
                    id=m.id,
                    message_id=m.message_id,
                    session_id=m.session_id,
                    role=m.role,
                    content=m.content,
                    message_type=m.message_type,
                    msg_metadata=m.msg_metadata,
                    test_session_id=m.test_session_id,
                    created_at=m.created_at.isoformat()
                ) for m in messages
            ]
        )


@router.delete("/chat-sessions/{session_id}")
async def delete_chat_session(session_id: str):
    """删除聊天会话（级联删除消息）"""
    async with get_db() as db:
        result = await db.execute(
            delete(ChatSession).where(ChatSession.session_id == session_id)
        )

        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="会话不存在")

        await db.commit()

    return {"success": True, "message": "会话已删除"}


@router.patch("/chat-sessions/{session_id}")
async def update_chat_session(session_id: str, request: ChatSessionCreate):
    """更新聊天会话（如重命名）"""
    async with get_db() as db:
        update_values = {"updated_at": datetime.utcnow()}
        if request.title:
            update_values["title"] = request.title

        result = await db.execute(
            update(ChatSession)
            .where(ChatSession.session_id == session_id)
            .values(**update_values)
        )
        await db.commit()

        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="会话不存在")

    return {"success": True, "message": "会话已更新"}
