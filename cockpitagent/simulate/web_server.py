"""Web 服务：提供 HTTP API 和 WebSocket

路由：
- GET  /                  → Web UI
- POST /api/simulate/single           → 单步模拟
- POST /api/simulate/session/start    → 开始连续模式
- POST /api/simulate/session/{id}/step → 连续模式下一步
- POST /api/simulate/session/{id}/stop → 停止会话
- GET  /api/simulate/sessions         → 列出活跃会话
- WS   /ws                              → 实时日志推送
"""
import base64
import logging
import os
import re
import time
import uuid
from threading import Lock
from typing import Optional

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, UploadFile, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from simulate.config import SimulateConfig
from simulate.engine.simulator import SimulatorEngine
from simulate.engine.frame_processor import FrameProcessor
from simulate.engine.action_visualizer import ActionVisualizer
from simulate.engine.output_saver import OutputSaver
from simulate.engine.distillation_saver import DistillationDataSaver
from config.settings import (
    MODEL_ID,
    UITARS_MODEL_ID,
    UITARS_2B_MODEL_ID,
    UITARS_2B_CLICK_DONE_MODEL_ID,
    DISTILLED_C_UITARS_MODEL_ID,
    QWEN_MODEL_ID,
    QUANTIZED_UITARS_MODEL_ID,
)

logger = logging.getLogger(__name__)


def _resolve_model_id(model_size: str) -> str:
    """根据 model_size 返回实际模型 ID"""
    size = model_size.lower()
    if size in ("doubao-distilled-2b", "doubao_distilled_2b"):
        return "Distilled-2B + Doubao"
    if size in ("quantized-distilled-2b", "quantized_distilled_2b"):
        return "Distilled-2B + UI-TARS-7B-AWQ"
    if size == "doubao":
        return MODEL_ID
    if size == "qwen":
        return QWEN_MODEL_ID
    if size == "2b":
        return UITARS_2B_MODEL_ID
    if size in ("uitars-2b-click-done", "uitars_2b_click_done"):
        return UITARS_2B_CLICK_DONE_MODEL_ID
    if size in ("distilled-c", "distilled_c"):
        return DISTILLED_C_UITARS_MODEL_ID
    if size == "quantized":
        return QUANTIZED_UITARS_MODEL_ID
    return UITARS_MODEL_ID


app = FastAPI(title="UITARS Simulator", version="0.2.0")

# 全局实例
engine = SimulatorEngine()
frame_processor = FrameProcessor()
visualizer = ActionVisualizer()
saver = OutputSaver(SimulateConfig.OUTPUT_DIR)
distillation_saver = DistillationDataSaver()

_DONE_CANDIDATE_TTL_SECONDS = 30 * 60
_done_candidates: dict[str, dict] = {}
_done_candidates_lock = Lock()


def _register_done_candidate(
    *,
    image_filename: str,
    instruction: str,
    result: dict,
) -> Optional[str]:
    """Issue a one-use token only for an approved teacher's ``agent.done()``."""
    action = result.get("action") or {}
    raw_response = str(result.get("raw_response") or "")
    is_done = (
        action.get("action_type") == "terminate"
        and (action.get("args") or {}).get("status") == "success"
        and action.get("action_desc") == "agent.done()"
        and re.search(r"\bagent\.done\s*\(", raw_response, re.IGNORECASE) is not None
        and not result.get("blocked_by_safety", False)
    )
    if not is_done:
        return None

    now = time.time()
    candidate_id = uuid.uuid4().hex
    with _done_candidates_lock:
        expired = [
            key
            for key, candidate in _done_candidates.items()
            if now - candidate["created_at"] > _DONE_CANDIDATE_TTL_SECONDS
        ]
        for key in expired:
            _done_candidates.pop(key, None)
        _done_candidates[candidate_id] = {
            "image_filename": image_filename,
            "task": instruction,
            "model_id": result.get("model_id"),
            "created_at": now,
        }
    return candidate_id


def _consume_done_candidate(candidate_id: str) -> dict:
    with _done_candidates_lock:
        candidate = _done_candidates.pop(candidate_id, None)
    if candidate is None:
        raise ValueError("done 候选不存在、已保存或已过期，请重新运行教师模型")
    if time.time() - candidate["created_at"] > _DONE_CANDIDATE_TTL_SECONDS:
        raise ValueError("done 候选已过期，请重新运行教师模型")
    return candidate

# 静态文件服务
static_dir = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    """返回 Web UI"""
    html_path = os.path.join(static_dir, "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


def _build_response(
    result: dict,
    annotated_b64: str,
    session_dir: str,
    *,
    image_filename: Optional[str] = None,
    instruction: Optional[str] = None,
    selection_image: Optional[str] = None,
    distillation_eligible: bool = False,
) -> dict:
    """构建统一的 API 响应"""
    response = {
        "success": result.get("success", True),
        "action": result["action"],
        "manager_info": result.get("manager_info", {}),
        "safety_gate": result.get("safety_gate"),
        "blocked_by_safety": result.get("blocked_by_safety", False),
        "annotated_image": f"data:image/jpeg;base64,{annotated_b64}",
        "output_dir": session_dir,
        "step": result["step"],
        "session_id": result.get("session_id"),
        "model_id": result.get("model_id"),
        "raw_response": result.get("raw_response", ""),
        "uog_state": result.get("uog_state"),
    }
    # 透传计时数据（如果存在）
    if "timing" in result:
        response["timing"] = result["timing"]
    if image_filename is not None:
        response["image_filename"] = image_filename
    if instruction is not None:
        response["instruction"] = instruction
    if selection_image is not None:
        response["selection_image"] = selection_image
    response["distillation_eligible"] = distillation_eligible
    return response


def _merge_web_timing(result: dict, roi_ms: float, viz_ms: float, save_ms: float) -> None:
    """将 Web 层耗时合并到 result['timing']"""
    timing = result.get("timing")
    if timing is None:
        return
    timing["frame_roi_ms"] = round(roi_ms, 2)
    timing["visualization_ms"] = round(viz_ms, 2)
    timing["output_save_ms"] = round(save_ms, 2)


def _recompute_total_step_ms(result: dict) -> None:
    """合并 Web/CLI 层耗时后，重新计算端到端 total_step_ms"""
    timing = result.get("timing")
    if timing is None:
        return
    total = (
        timing.get("frame_roi_ms", 0.0)
        + timing.get("frame_resize_ms", 0.0)
        + timing.get("context_load_ms", 0.0)
        + timing.get("pse_estimate_ms", 0.0)
        + timing.get("navigator_plan_ms", 0.0)
        + timing.get("uog_build_ms", 0.0)
        + timing.get("uog_controller_ms", 0.0)
        + timing.get("manager_predict_ms", 0.0)
        + timing.get("safety_gate_check_ms", 0.0)
        + timing.get("oracle_execute_ms", 0.0)
        + timing.get("report_result_ms", 0.0)
        + timing.get("visualization_ms", 0.0)
        + timing.get("output_save_ms", 0.0)
    )
    timing["total_step_ms"] = round(total, 2)


@app.post("/api/simulate/single")
async def simulate_single(
    image: UploadFile = File(...),
    instruction: str = Form(...),
    device_id: str = Form("default"),
    enable_safety: bool = Form(True),
    task_type: str = Form("atomic"),
    enable_roi: bool = Form(False),
    model_size: str = Form("7B"),
    enable_context: bool = Form(False),
    enable_pse: bool = Form(True),
    enable_local_context: bool = Form(True),
    enable_uog_controller: bool = Form(False),
    resize_ratio: float = Form(0.5),
):
    """单步模拟

    输入：单张截图 + 任务指令
    输出：动作决策 + 标注后的图像 + 完整日志
    """
    try:
        # 1. 读取原始图像
        image_bytes = await image.read()
        original_nparr = np.frombuffer(image_bytes, np.uint8)
        original_frame = cv2.imdecode(original_nparr, cv2.IMREAD_COLOR)
        if original_frame is None:
            return JSONResponse({"error": "图像解码失败"}, status_code=400)

        # 2. ROI 裁剪
        t_roi0 = time.perf_counter()
        roi_bytes, roi_info = await frame_processor.process(image_bytes, enable_roi=enable_roi)
        roi_ms = (time.perf_counter() - t_roi0) * 1000
        if roi_bytes is None:
            return JSONResponse({"error": "ROI 裁剪失败"}, status_code=400)

        # 3. 执行模拟
        result = await engine.run_single_step(
            roi_bytes, instruction,
            device_id=device_id,
            enable_safety=enable_safety,
            task_type=task_type,
            model_size=model_size,
            enable_context=enable_context,
            enable_pse=enable_pse,
            enable_local_context=enable_local_context,
            enable_uog_controller=enable_uog_controller,
            resize_ratio=resize_ratio,
        )

        # 4. 可视化
        t_viz0 = time.perf_counter()
        roi_nparr = np.frombuffer(roi_bytes, np.uint8)
        roi_frame = cv2.imdecode(roi_nparr, cv2.IMREAD_COLOR)
        action = result["action"]
        annotated = visualizer.draw(roi_frame, action, roi_info or {"roi_size": roi_frame.shape[:2][::-1]})
        viz_ms = (time.perf_counter() - t_viz0) * 1000

        # 5. 保存输出（合并 Web 层计时后再保存，避免重复 I/O）
        session_dir = saver.create_session_dir("single")
        _merge_web_timing(result, roi_ms, viz_ms, 0.0)

        t_save0 = time.perf_counter()
        paths = saver.save_step(session_dir, 1, original_frame, roi_frame, annotated, result)
        save_ms = (time.perf_counter() - t_save0) * 1000

        # 回填保存耗时并重新计算端到端总时间
        _merge_web_timing(result, roi_ms, viz_ms, save_ms)
        _recompute_total_step_ms(result)

        # 6. 编码为 base64 返回
        _, buf = cv2.imencode('.jpg', annotated)
        annotated_b64 = base64.b64encode(buf.tobytes()).decode('utf-8')
        _, selection_buf = cv2.imencode('.jpg', roi_frame)
        selection_b64 = base64.b64encode(selection_buf.tobytes()).decode('utf-8')

        done_candidate_id = None
        done_teacher_models = {"quantized", "doubao"}
        normalized_model_size = model_size.lower()
        if normalized_model_size in done_teacher_models and not enable_roi:
            done_candidate_id = _register_done_candidate(
                image_filename=image.filename,
                instruction=instruction,
                result=result,
            )

        response = _build_response(
            result,
            annotated_b64,
            session_dir,
            image_filename=image.filename,
            instruction=instruction,
            selection_image=f"data:image/jpeg;base64,{selection_b64}",
            distillation_eligible=(
                normalized_model_size in done_teacher_models and not enable_roi
            ),
        )
        if done_candidate_id is not None:
            response["done_candidate_id"] = done_candidate_id
        return response

    except Exception as e:
        logger.error(f"单步模拟失败: {e}", exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/simulate/distillation/save")
async def save_distillation_sample(
    image_filename: str = Form(...),
    task: str = Form(...),
    coordinate_x: float = Form(...),
    coordinate_y: float = Form(...),
    bbox_x1: float = Form(...),
    bbox_y1: float = Form(...),
    bbox_x2: float = Form(...),
    bbox_y2: float = Form(...),
):
    """Append one manually confirmed click result to the distillation dataset."""
    try:
        record = distillation_saver.save(
            image_filename=image_filename,
            task=task,
            coordinate=[coordinate_x, coordinate_y],
            bbox=[bbox_x1, bbox_y1, bbox_x2, bbox_y2],
        )
        return {
            "success": True,
            "record": record,
            "data_path": distillation_saver.data_path.as_posix(),
        }
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        logger.error("保存蒸馏数据失败: %s", e, exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/simulate/distillation/save-done")
async def save_done_distillation_sample(candidate_id: str = Form(...)):
    """Save a one-use teacher ``agent.done()`` result after human confirmation."""
    try:
        candidate = _consume_done_candidate(candidate_id.strip())
        record = distillation_saver.save_done(
            image_filename=candidate["image_filename"],
            task=candidate["task"],
        )
        return {
            "success": True,
            "record": record,
            "teacher_model_id": candidate.get("model_id"),
            "data_path": distillation_saver.done_data_path.as_posix(),
        }
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        logger.error("保存 done 蒸馏数据失败: %s", e, exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/simulate/session/start")
async def start_session(
    instruction: str = Form(...),
    device_id: str = Form("default"),
    enable_safety: bool = Form(True),
    task_type: str = Form("atomic"),
    model_size: str = Form("7B"),
    enable_context: bool = Form(False),
    enable_pse: bool = Form(True),
    enable_local_context: bool = Form(True),
    enable_uog_controller: bool = Form(False),
    resize_ratio: float = Form(0.5),
):
    """开始连续模式会话

    返回 session_id，后续用此 ID 上传截图。
    """
    try:
        session_id = await engine.create_session(
            instruction,
            device_id=device_id,
            enable_safety=enable_safety,
            task_type=task_type,
            model_size=model_size,
            enable_context=enable_context,
            enable_pse=enable_pse,
            enable_local_context=enable_local_context,
            enable_uog_controller=enable_uog_controller,
            resize_ratio=resize_ratio,
        )
        return {
            "success": True,
            "session_id": session_id,
            "instruction": instruction,
            "model_id": _resolve_model_id(model_size),
            "enable_context": enable_context,
            "enable_pse": enable_pse,
            "enable_local_context": enable_local_context,
            "enable_uog_controller": enable_uog_controller,
        }
    except Exception as e:
        logger.error(f"创建会话失败: {e}", exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/simulate/session/{session_id}/step")
async def session_step(
    session_id: str,
    image: UploadFile = File(...),
    enable_roi: bool = Form(False),
):
    """连续模式下一步

    使用已有 session_id，系统保留 Manager 的历史状态。
    """
    try:
        # 1. 读取原始图像
        image_bytes = await image.read()
        original_nparr = np.frombuffer(image_bytes, np.uint8)
        original_frame = cv2.imdecode(original_nparr, cv2.IMREAD_COLOR)
        if original_frame is None:
            return JSONResponse({"error": "图像解码失败"}, status_code=400)

        # 2. ROI 裁剪
        t_roi0 = time.perf_counter()
        roi_bytes, roi_info = await frame_processor.process(image_bytes, enable_roi=enable_roi)
        roi_ms = (time.perf_counter() - t_roi0) * 1000
        if roi_bytes is None:
            return JSONResponse({"error": "ROI 裁剪失败"}, status_code=400)

        # 3. 执行模拟
        result = await engine.run_continuous_step(session_id, roi_bytes)
        if result is None:
            return JSONResponse({"error": f"会话不存在: {session_id}"}, status_code=404)

        # 4. 可视化
        t_viz0 = time.perf_counter()
        roi_nparr = np.frombuffer(roi_bytes, np.uint8)
        roi_frame = cv2.imdecode(roi_nparr, cv2.IMREAD_COLOR)
        action = result["action"]
        annotated = visualizer.draw(roi_frame, action, roi_info or {"roi_size": roi_frame.shape[:2][::-1]})
        viz_ms = (time.perf_counter() - t_viz0) * 1000

        # 5. 保存输出（合并 Web 层计时后再保存，避免重复 I/O）
        session_dir = saver.create_session_dir(session_id)
        _merge_web_timing(result, roi_ms, viz_ms, 0.0)

        t_save0 = time.perf_counter()
        saver.save_step(session_dir, result["step"], original_frame, roi_frame, annotated, result)
        save_ms = (time.perf_counter() - t_save0) * 1000

        # 回填保存耗时并重新计算端到端总时间
        _merge_web_timing(result, roi_ms, viz_ms, save_ms)
        _recompute_total_step_ms(result)

        # 6. 编码为 base64 返回
        _, buf = cv2.imencode('.jpg', annotated)
        annotated_b64 = base64.b64encode(buf.tobytes()).decode('utf-8')

        return _build_response(result, annotated_b64, session_dir)

    except Exception as e:
        logger.error(f"连续模式执行失败: {e}", exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/simulate/session/{session_id}/stop")
async def stop_session(session_id: str):
    """停止会话并保存汇总"""
    try:
        session = engine.get_session(session_id)
        if not session:
            return JSONResponse({"error": f"会话不存在: {session_id}"}, status_code=404)

        # 保存会话汇总
        summary = {
            "session_id": session_id,
            "instruction": session.instruction,
            "total_steps": session.step_number,
            "history": session.history,
            "safety_gate_stats": session.safety_gate.stats() if session.safety_gate else {},
        }
        session_dir = saver.create_session_dir(session_id)
        saver.save_session_summary(session_dir, summary)
        engine.release_session(session_id)

        return {
            "success": True,
            "summary": summary,
            "output_dir": session_dir,
        }

    except Exception as e:
        logger.error(f"停止会话失败: {e}", exc_info=True)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/api/simulate/sessions")
async def list_sessions():
    """列出所有活跃会话"""
    return {
        "success": True,
        "sessions": engine.list_sessions(),
    }


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket 实时日志推送

    TODO: 接入 logging handler，将日志实时推送到前端。
    """
    await websocket.accept()
    try:
        await websocket.send_text('{"type": "connected", "message": "日志 WebSocket 已连接"}')
        # 保持连接，等待客户端消息或关闭
        while True:
            data = await websocket.receive_text()
            # 可以处理客户端发送的命令
            await websocket.send_text(f'{{"type": "echo", "data": "{data}"}}')
    except Exception:
        pass
    finally:
        await websocket.close()
