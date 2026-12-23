"""Collect and persist human-confirmed physical click/wait/done trajectories."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PIL import Image


logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = (
    PROJECT_ROOT / "backend" / "scripts" / "distillation" / "real_click_done"
)


@dataclass(frozen=True)
class CollectedStep:
    step_index: int
    action: str
    frame: bytes
    coordinate: Optional[tuple[int, int]]
    execution_success: bool


@dataclass
class CollectionSession:
    session_id: str
    task: str
    eligible: bool
    invalid_reason: Optional[str] = None
    steps: list[CollectedStep] = field(default_factory=list)


@dataclass(frozen=True)
class CollectionCandidate:
    candidate_id: str
    task: str
    steps: tuple[CollectedStep, ...]
    created_at: float


class RealTrajectoryCollector:
    """Buffer one physical run and save it only after explicit confirmation."""

    def __init__(
        self,
        output_dir: Path = DEFAULT_OUTPUT_DIR,
        ttl_seconds: int = 30 * 60,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.images_dir = self.output_dir / "images"
        self.data_path = self.output_dir / "data.jsonl"
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[str, CollectionSession] = {}
        self._candidates: dict[str, CollectionCandidate] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _is_collection_model(model_size: str, use_distilled: bool) -> bool:
        normalized = (model_size or "default").lower().replace("-", "_")
        if use_distilled and normalized in {"default", "7b"}:
            normalized = "distilled_c"
        return (
            normalized in {"default", "7b", "doubao", "distilled_c"}
            or normalized.startswith("quantized")
        )

    def start_session(
        self,
        *,
        session_id: str,
        task: str,
        execution_mode: str,
        model_size: str,
        use_distilled: bool,
    ) -> None:
        clean_task = (task or "").strip()
        eligible = (
            execution_mode == "physical"
            and bool(clean_task)
            and self._is_collection_model(model_size, use_distilled)
        )
        with self._lock:
            self._cleanup_expired_locked()
            self._sessions[session_id] = CollectionSession(
                session_id=session_id,
                task=clean_task,
                eligible=eligible,
                invalid_reason=None if eligible else "非7B真实物理执行会话",
            )

    def invalidate_session(self, session_id: str, reason: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session and session.invalid_reason is None:
                session.invalid_reason = reason

    def abandon_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def record_executed_action(
        self,
        *,
        session_id: str,
        step_index: int,
        action_type: str,
        frame: bytes,
        coordinate: Optional[list],
        success: bool,
    ) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or not session.eligible:
                return

            if action_type not in {"click", "wait"}:
                session.invalid_reason = f"包含不支持的动作: {action_type}"
                return
            if not success:
                session.invalid_reason = f"包含执行失败的{action_type}"
                return

            try:
                self._validate_frame(frame)
                clean_coordinate = (
                    self._validate_coordinate(coordinate)
                    if action_type == "click"
                    else None
                )
            except ValueError as exc:
                session.invalid_reason = str(exc)
                return

            session.steps.append(
                CollectedStep(
                    step_index=step_index,
                    action=action_type,
                    frame=bytes(frame),
                    coordinate=clean_coordinate,
                    execution_success=True,
                )
            )

    def finalize_success(
        self,
        *,
        session_id: str,
        step_index: int,
        frame: bytes,
        final_status: str,
        terminate_verified: bool,
        done_action_desc: str,
    ) -> Optional[dict]:
        with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                logger.info(
                    "[RealTrajectoryCollector] 未生成候选：会话不存在 session=%s",
                    session_id,
                )
                return None

            rejection_reasons = []
            if not session.eligible:
                rejection_reasons.append("会话不符合采集条件")
            if session.invalid_reason is not None:
                rejection_reasons.append(session.invalid_reason)
            if final_status != "success":
                rejection_reasons.append(f"终止状态不是success: {final_status}")
            if not terminate_verified:
                rejection_reasons.append("终止验证未通过")
            if not any(step.action == "click" for step in session.steps):
                rejection_reasons.append("没有机械臂执行成功的click")

            if rejection_reasons:
                logger.info(
                    "[RealTrajectoryCollector] 未生成候选 session=%s action=%s reason=%s",
                    session_id,
                    done_action_desc,
                    "；".join(rejection_reasons),
                )
                return None

            try:
                self._validate_frame(frame)
            except ValueError as exc:
                logger.info(
                    "[RealTrajectoryCollector] 未生成候选 session=%s reason=%s",
                    session_id,
                    exc,
                )
                return None

            done_step = CollectedStep(
                step_index=step_index,
                action="done",
                frame=bytes(frame),
                coordinate=None,
                execution_success=True,
            )
            candidate_id = uuid.uuid4().hex
            candidate = CollectionCandidate(
                candidate_id=candidate_id,
                task=session.task,
                steps=tuple([*session.steps, done_step]),
                created_at=time.time(),
            )
            self._cleanup_expired_locked()
            self._candidates[candidate_id] = candidate
            logger.info(
                "[RealTrajectoryCollector] 已生成候选 session=%s candidate=%s "
                "action=%s steps=%s",
                session_id,
                candidate_id,
                done_action_desc,
                len(candidate.steps),
            )
            return self._candidate_summary(candidate)

    def get_candidate_preview(self, candidate_id: str) -> dict:
        with self._lock:
            candidate = self._get_candidate_locked(candidate_id)
            return {
                **self._candidate_summary(candidate),
                "steps": [self._step_preview(step) for step in candidate.steps],
            }

    def discard_candidate(self, candidate_id: str) -> bool:
        with self._lock:
            self._cleanup_expired_locked()
            return self._candidates.pop(candidate_id, None) is not None

    def save_candidate(self, candidate_id: str) -> dict:
        with self._lock:
            candidate = self._get_candidate_locked(candidate_id)
            trajectory_id = self._trajectory_id(candidate)
            image_records: list[tuple[Path, bytes]] = []
            rows: list[dict] = []

            for step in candidate.steps:
                image_hash = hashlib.sha256(step.frame).hexdigest()
                image_path = self.images_dir / f"{image_hash}.jpg"
                image_records.append((image_path, step.frame))
                rows.append(
                    {
                        "image_path": self._record_image_path(image_path),
                        "image_id": image_hash,
                        "task": candidate.task,
                        "action": step.action,
                        "bbox": None,
                        "coordinate": list(step.coordinate)
                        if step.coordinate is not None
                        else None,
                        "trajectory_id": trajectory_id,
                        "step_index": step.step_index,
                    }
                )

            self.output_dir.mkdir(parents=True, exist_ok=True)
            self.images_dir.mkdir(parents=True, exist_ok=True)
            for path, frame in image_records:
                self._write_image_if_missing(path, frame)
            self._append_rows_atomically(rows)
            self._candidates.pop(candidate_id, None)
            return {
                "trajectory_id": trajectory_id,
                "record_count": len(rows),
                "data_path": self._record_data_path(),
                "records": rows,
            }

    @staticmethod
    def _validate_coordinate(coordinate: Optional[list]) -> tuple[int, int]:
        if not isinstance(coordinate, (list, tuple)) or len(coordinate) < 2:
            raise ValueError("click坐标缺失或格式错误")
        values: list[int] = []
        for value in coordinate[:2]:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("click坐标必须是数值")
            numeric = float(value)
            if not math.isfinite(numeric) or not 0 <= numeric <= 1000:
                raise ValueError("click坐标必须位于0到1000")
            values.append(round(numeric))
        return values[0], values[1]

    @staticmethod
    def _validate_frame(frame: bytes) -> None:
        if not isinstance(frame, (bytes, bytearray)) or not frame:
            raise ValueError("模型输入截图为空")
        try:
            with Image.open(io.BytesIO(frame)) as image:
                image.verify()
        except Exception as exc:
            raise ValueError("模型输入截图无法解码") from exc

    def _get_candidate_locked(self, candidate_id: str) -> CollectionCandidate:
        self._cleanup_expired_locked()
        candidate = self._candidates.get(candidate_id)
        if candidate is None:
            raise ValueError("采集候选不存在、已保存或已过期")
        return candidate

    def _cleanup_expired_locked(self) -> None:
        now = time.time()
        expired = [
            key
            for key, candidate in self._candidates.items()
            if now - candidate.created_at > self.ttl_seconds
        ]
        for key in expired:
            self._candidates.pop(key, None)

    @staticmethod
    def _candidate_summary(candidate: CollectionCandidate) -> dict:
        return {
            "candidate_id": candidate.candidate_id,
            "task": candidate.task,
            "step_count": len(candidate.steps),
            "click_count": sum(1 for step in candidate.steps if step.action == "click"),
            "wait_count": sum(1 for step in candidate.steps if step.action == "wait"),
            "done_count": sum(1 for step in candidate.steps if step.action == "done"),
        }

    @staticmethod
    def _step_preview(step: CollectedStep) -> dict:
        encoded = base64.b64encode(step.frame).decode("ascii")
        return {
            "step_index": step.step_index,
            "action": step.action,
            "coordinate": list(step.coordinate) if step.coordinate else None,
            "execution_success": step.execution_success,
            "image": f"data:image/jpeg;base64,{encoded}",
        }

    @staticmethod
    def _trajectory_id(candidate: CollectionCandidate) -> str:
        created = datetime.fromtimestamp(candidate.created_at, tz=timezone.utc)
        return f"real_{created.strftime('%Y%m%dT%H%M%S')}_{candidate.candidate_id[:8]}"

    def _record_image_path(self, image_path: Path) -> str:
        try:
            return image_path.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            return image_path.relative_to(self.output_dir.parent).as_posix()

    def _record_data_path(self) -> str:
        try:
            return self.data_path.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            return self.data_path.relative_to(self.output_dir.parent).as_posix()

    @staticmethod
    def _write_image_if_missing(path: Path, frame: bytes) -> None:
        if path.exists():
            return
        temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temp_path.open("xb") as handle:
                handle.write(frame)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.replace(temp_path, path)
            except FileExistsError:
                temp_path.unlink(missing_ok=True)
        finally:
            temp_path.unlink(missing_ok=True)

    def _append_rows_atomically(self, rows: list[dict]) -> None:
        existing = self.data_path.read_bytes() if self.data_path.exists() else b""
        if existing and not existing.endswith(b"\n"):
            existing += b"\n"
        payload = "".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            for row in rows
        ).encode("utf-8")
        temp_path = self.data_path.with_name(
            f".{self.data_path.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            with temp_path.open("xb") as handle:
                handle.write(existing)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.data_path)
        finally:
            temp_path.unlink(missing_ok=True)


_collector = RealTrajectoryCollector()


def get_real_trajectory_collector() -> RealTrajectoryCollector:
    return _collector
