"""Optional task-level timing instrumentation for UI-TARS task runs."""
import json
import logging
import os
import time
import uuid
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ENABLE_TASK_TIMING = os.getenv("ENABLE_TASK_TIMING", "false").lower() == "true"
_DEFAULT_LOG_PATH = (
    Path(__file__).resolve().parents[3]
    / "outputs"
    / "task_timing"
    / "task_timing.jsonl"
)
TASK_TIMING_LOG = Path(os.getenv("TASK_TIMING_LOG", str(_DEFAULT_LOG_PATH)))
TASK_TIMING_READABLE_LOG = TASK_TIMING_LOG.with_suffix(".readable.md")

# RQ2 uses a separate, analysis-oriented schema.  The legacy writer above is
# intentionally kept for backwards-compatible debug logs, while formal runs
# are written under outputs/experiment_runs (already ignored as runtime data).
ENABLE_RQ2_TIMING = os.getenv("ENABLE_RQ2_TIMING", "true").lower() == "true"
_DEFAULT_RQ2_DIR = Path(__file__).resolve().parents[3] / "outputs" / "experiment_runs"
RQ2_TIMING_DIR = Path(os.getenv("RQ2_TIMING_DIR", str(_DEFAULT_RQ2_DIR)))

_WRITE_LOCK = threading.Lock()

# Existing UI-TARS step timers use these exact keys.  Keeping the mapping in
# one place makes the raw module names stable across Full and LLM-only runs.
UITARS_MODULE_FIELDS = {
    "frame_get_ms": "frame_get",
    "screen_health_check_ms": "screen_health_check",
    "frame_resize_ms": "frame_resize",
    "pse_estimate_ms": "pse_estimate",
    "target_resolve_ms": "target_resolve",
    "navigator_find_paths_ms": "navigator_find_paths",
    "uog_controller_ms": "uog_controller",
    "local_context_build_ms": "local_context_build",
    "model_predict_ms": "model_predict",
    "worker_build_messages_ms": "worker_build_messages",
    "worker_api_call_ms": "worker_api_call",
    "worker_parse_response_ms": "worker_parse_response",
    "safety_gate_ms": "safety_gate",
    "terminate_decision_ms": "terminate_decision",
    "action_verifier_ms": "action_verifier",
    "action_postprocess_ms": "action_postprocess",
    "physical_action_ms": "physical_action",
    "screen_wait_ms": "screen_wait",
    "save_and_notify_ms": "save_and_notify",
}
MODEL_CHILD_MODULES = {
    "worker_build_messages",
    "worker_api_call",
    "worker_parse_response",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def classify_run_outcome(final_status: str, reason: str | None) -> str:
    """Map current manager terminal states to the RQ2 run taxonomy.

    ``wrong_done`` remains an external evaluation result.  The online system
    records ``success`` when it accepts Done; later RQ1 adjudication can join on
    run_id without changing any duration.
    """

    status = str(final_status or "").strip().casefold()
    reason_text = str(reason or "").strip().casefold()
    if status in {"success", "completed", "finished", "done"}:
        return "success"
    if "最大步" in reason_text or "max_round" in reason_text or "action budget" in reason_text:
        return "action_budget_exceeded"
    if "timeout" in reason_text or "timed out" in reason_text or "超时" in reason_text:
        return "timeout"
    if "安全" in reason_text or "safety" in reason_text or "blocked" in reason_text:
        return "safety_blocked"
    if "取消" in reason_text or "cancel" in reason_text:
        return "cancelled"
    infrastructure_markers = (
        "无法获取屏幕帧",
        "黑屏",
        "camera",
        "frame",
        "connection",
        "connect",
        "network",
        "robot",
        "模型调用失败",
        "model request failed",
        "http ",
    )
    if any(marker in reason_text for marker in infrastructure_markers):
        return "infrastructure_error"
    return "method_error"


@dataclass
class TaskRunTiming:
    """Module-level timing shared by Full, LLM-only and AppAgent.

    Raw module spans are the canonical data.  Step and run rows are materialized
    summaries.  Parent spans are inclusive, so child spans are excluded from
    ``covered_top_level_ms`` and ``unaccounted_ms`` calculations.
    """

    method: str
    configuration: dict[str, Any]
    task_id: str | None = None
    repeat_index: int = 1
    action_budget: int | None = None
    timeout_ms: int | None = None
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    start_perf_ns: int = field(default_factory=time.perf_counter_ns)
    start_timestamp: str = field(default_factory=_now_iso)
    output_dir: Path = field(default_factory=lambda: RQ2_TIMING_DIR)
    enabled: bool = field(default_factory=lambda: ENABLE_RQ2_TIMING)

    session_id: str | None = None
    instruction: str = ""
    model_call_count: int = 0
    model_call_counts: dict[str, int] = field(default_factory=dict)
    action_count: int = 0
    action_counts: dict[str, int] = field(default_factory=dict)
    spans: list[dict[str, Any]] = field(default_factory=list)
    steps: dict[int, dict[str, Any]] = field(default_factory=dict)
    _call_indices: dict[tuple[int | None, str], int] = field(default_factory=dict)
    _initialization_recorded: bool = False
    _initialization_span_id: str | None = None
    _finalized: bool = False
    _persisted: bool = False
    _terminal: dict[str, Any] | None = None
    _final_result: dict[str, Any] | None = None

    def bind(self, session_id: str, instruction: str) -> None:
        self.session_id = session_id
        self.instruction = instruction

    def elapsed_ms(self) -> float:
        return (time.perf_counter_ns() - self.start_perf_ns) / 1_000_000

    def set_initialization_complete(self) -> None:
        if self._initialization_recorded:
            return
        self._initialization_span_id = self.record_module(
            "task_initialization",
            self.elapsed_ms(),
            start_elapsed_ms=0.0,
            metadata={"scope": "per_run"},
        )
        self._initialization_recorded = True

    @property
    def initialization_span_id(self) -> str | None:
        return self._initialization_span_id

    def _ensure_step(self, step_number: int) -> dict[str, Any]:
        step = self.steps.get(step_number)
        if step is None:
            step = {
                "step_number": step_number,
                "step_start_timestamp": _now_iso(),
                "_step_start_perf_ns": time.perf_counter_ns(),
                "module_times_inclusive_ms": {},
                "module_call_counts": {},
            }
            self.steps[step_number] = step
        return step

    def record_module(
        self,
        module_name: str,
        duration_ms: float,
        *,
        step_number: int | None = None,
        parent_span_id: str | None = None,
        parent_module: str | None = None,
        start_elapsed_ms: float | None = None,
        success: bool = True,
        error_type: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        """Record one invocation of one functional module."""

        duration = max(0.0, float(duration_ms or 0.0))
        key = (step_number, module_name)
        call_index = self._call_indices.get(key, 0) + 1
        self._call_indices[key] = call_index
        span_id = uuid.uuid4().hex
        end_elapsed = self.elapsed_ms()
        if start_elapsed_ms is None:
            start_elapsed_ms = max(0.0, end_elapsed - duration)
        end_elapsed = start_elapsed_ms + duration
        run_wall_start = datetime.fromisoformat(self.start_timestamp)
        span = {
            "schema_version": "rq2-module-span.v2",
            "run_id": self.run_id,
            "task_id": self.task_id,
            "method": self.method,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "parent_module": parent_module,
            "step_number": step_number,
            "module_name": module_name,
            "call_index": call_index,
            "start_elapsed_ms": round(start_elapsed_ms, 3),
            "end_elapsed_ms": round(end_elapsed, 3),
            "start_timestamp": (run_wall_start + timedelta(milliseconds=start_elapsed_ms)).isoformat(timespec="milliseconds"),
            "end_timestamp": (run_wall_start + timedelta(milliseconds=end_elapsed)).isoformat(timespec="milliseconds"),
            "duration_ms": round(duration, 3),
            "success": bool(success),
            "error_type": error_type,
            "metadata": metadata or {},
        }
        self.spans.append(span)
        if step_number is not None:
            step = self._ensure_step(step_number)
            totals = step.setdefault("module_times_inclusive_ms", {})
            totals[module_name] = round(totals.get(module_name, 0.0) + duration, 3)
            counts = step.setdefault("module_call_counts", {})
            counts[module_name] = counts.get(module_name, 0) + 1
        return span_id

    def count_model_call(self, role: str, step_number: int | None = None) -> None:
        self.model_call_count += 1
        self.model_call_counts[role] = self.model_call_counts.get(role, 0) + 1
        if step_number is not None:
            step = self._ensure_step(step_number)
            step["model_call_count"] = step.get("model_call_count", 0) + 1
            by_role = step.setdefault("model_call_counts", {})
            by_role[role] = by_role.get(role, 0) + 1

    def count_action(self, action_type: str, step_number: int | None = None) -> None:
        normalized = str(action_type or "unknown")
        self.action_count += 1
        self.action_counts[normalized] = self.action_counts.get(normalized, 0) + 1
        if step_number is not None:
            step = self._ensure_step(step_number)
            step["action_type"] = normalized
            step["physical_action_count"] = step.get(
                "physical_action_count", 0
            ) + 1
            step_action_counts = step.setdefault("action_counts", {})
            step_action_counts[normalized] = (
                step_action_counts.get(normalized, 0) + 1
            )

    def update_step(self, step_number: int, **values: Any) -> None:
        self._ensure_step(step_number).update(values)

    def complete_step(self, step_number: int, **values: Any) -> None:
        step = self.steps.get(step_number)
        if step is None:
            return
        step.update(values)
        if "step_end_timestamp" not in step:
            step["step_end_timestamp"] = _now_iso()
            started = step.pop("_step_start_perf_ns", None)
            if started is not None:
                step["step_total_ms"] = round(
                    (time.perf_counter_ns() - started) / 1_000_000,
                    3,
                )
    def ingest_uitars_steps(self, source_steps: list[dict[str, Any]]) -> None:
        """Convert existing per-step timers into canonical module spans.

        Durations come directly from the existing monotonic timers.  Their
        original implementation did not retain each module wall timestamp, so
        imported spans are placed in measured code order inside the step and
        marked ``legacy_step_timer`` in metadata.
        """

        for source in source_steps:
            number = int(source.get("step_number") or len(self.steps) + 1)
            end_elapsed = float(source.get("elapsed_from_task_start_ms", 0.0) or 0.0)
            total = float(source.get("step_total_ms", 0.0) or 0.0)
            cursor = max(0.0, end_elapsed - total)
            model_parent_id: str | None = None
            model_parent_start: float | None = None
            for field_name, module_name in UITARS_MODULE_FIELDS.items():
                duration = float(source.get(field_name, 0.0) or 0.0)
                if duration <= 0:
                    continue
                parent_id = model_parent_id if module_name in MODEL_CHILD_MODULES else None
                parent_module = "model_predict" if parent_id else None
                span_start = (
                    model_parent_start
                    if module_name in MODEL_CHILD_MODULES and model_parent_start is not None
                    else cursor
                )
                span_id = self.record_module(
                    module_name,
                    duration,
                    step_number=number,
                    parent_span_id=parent_id,
                    parent_module=parent_module,
                    start_elapsed_ms=span_start,
                    success=not bool(source.get("error_message")),
                    error_type="step_error" if source.get("error_message") else None,
                    metadata={"timing_source": "legacy_step_timer"},
                )
                if module_name == "model_predict":
                    model_parent_id = span_id
                    model_parent_start = cursor
                if module_name not in MODEL_CHILD_MODULES:
                    cursor += duration
            record = {
                key: value
                for key, value in source.items()
                if key not in UITARS_MODULE_FIELDS and key != "uog_state"
            }
            record["step_start_elapsed_ms"] = round(max(0.0, end_elapsed - total), 3)
            record["step_end_elapsed_ms"] = round(end_elapsed, 3)
            run_wall_start = datetime.fromisoformat(self.start_timestamp)
            record["step_start_timestamp"] = (
                run_wall_start
                + timedelta(milliseconds=record["step_start_elapsed_ms"])
            ).isoformat(timespec="milliseconds")
            record["step_end_timestamp"] = (
                run_wall_start
                + timedelta(milliseconds=record["step_end_elapsed_ms"])
            ).isoformat(timespec="milliseconds")
            record["done_proposed"] = bool(source.get("action_type") == "terminate")
            record["done_accepted"] = source.get("action_verifier_valid")
            if source.get("error_message"):
                record["error_type"] = "step_error"
            generated = self.steps.get(number, {})
            record["module_times_inclusive_ms"] = generated.get(
                "module_times_inclusive_ms", {}
            )
            record["module_call_counts"] = generated.get("module_call_counts", {})
            if generated.get("model_call_count"):
                record["model_call_count"] = generated["model_call_count"]
                record["model_call_counts"] = generated.get(
                    "model_call_counts", {}
                )
            if generated.get("physical_action_count"):
                record["physical_action_count"] = generated[
                    "physical_action_count"
                ]
                record["action_counts"] = generated.get("action_counts", {})
            self.steps[number] = record

        legacy_model_call_count = sum(
            1
            for span in self.spans
            if span["module_name"] == "worker_api_call"
            and span.get("metadata", {}).get("timing_source") == "legacy_step_timer"
        )
        self.model_call_count += legacy_model_call_count
        if legacy_model_call_count:
            self.model_call_counts["driver"] = (
                self.model_call_counts.get("driver", 0)
                + legacy_model_call_count
            )
        physical_actions = [
            step for step in source_steps
            if float(step.get("physical_action_ms", 0.0) or 0.0) > 0
            and step.get("action_type") not in {"wait", "pse_observation", "terminate"}
        ]
        self.action_count += len(physical_actions)
        for step in physical_actions:
            action_type = str(step.get("action_type") or "unknown")
            self.action_counts[action_type] = self.action_counts.get(action_type, 0) + 1

    def stage_terminal(
        self,
        final_status: str,
        reason: str | None,
        *,
        run_outcome: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Store the method result; the router finalizes after public notifications."""

        self._terminal = {
            "final_status": final_status,
            "reason": reason,
            "run_outcome": run_outcome,
            "extra": extra,
        }

    def finalize_staged(self, *, persist: bool | None = None) -> dict[str, Any] | None:
        terminal = self._terminal or {
            "final_status": "success",
            "reason": "completed",
            "run_outcome": None,
            "extra": None,
        }
        return self.finalize(**terminal, persist=persist)

    def finalize(
        self,
        final_status: str,
        reason: str | None,
        *,
        run_outcome: str | None = None,
        extra: dict[str, Any] | None = None,
        persist: bool | None = None,
    ) -> dict[str, Any] | None:
        if self._finalized:
            return None
        for step_number in list(self.steps):
            self.complete_step(step_number)
        self._finalized = True

        end_timestamp = _now_iso()
        task_total_ms = self.elapsed_ms()
        module_totals: dict[str, float] = {}
        module_counts: dict[str, int] = {}
        for span in self.spans:
            name = span["module_name"]
            module_totals[name] = module_totals.get(name, 0.0) + float(span["duration_ms"])
            module_counts[name] = module_counts.get(name, 0) + 1
        module_totals = {key: round(value, 3) for key, value in module_totals.items()}
        intervals = sorted(
            (
                max(0.0, float(span["start_elapsed_ms"])),
                min(task_total_ms, float(span["end_elapsed_ms"])),
            )
            for span in self.spans
            if not span.get("parent_span_id") and not span.get("parent_module")
        )
        covered_top_level_ms = 0.0
        if intervals:
            current_start, current_end = intervals[0]
            for start, end in intervals[1:]:
                if start <= current_end:
                    current_end = max(current_end, end)
                else:
                    covered_top_level_ms += max(0.0, current_end - current_start)
                    current_start, current_end = start, end
            covered_top_level_ms += max(0.0, current_end - current_start)
        outcome = run_outcome or classify_run_outcome(final_status, reason)
        run_record = {
            "schema_version": "rq2-run.v2",
            "run_id": self.run_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "method": self.method,
            "configuration": self.configuration,
            "repeat_index": self.repeat_index,
            "instruction": self.instruction,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": end_timestamp,
            "task_total_ms": round(task_total_ms, 3),
            "run_outcome": outcome,
            "termination_reason": reason,
            "system_final_status": final_status,
            "outcome_source": "system_terminal",
            "action_count": self.action_count,
            "physical_action_count": self.action_count,
            "action_counts": self.action_counts,
            "model_call_count": self.model_call_count,
            "model_call_counts": self.model_call_counts,
            "pse_call_count": module_counts.get("pse_estimate", 0),
            "replan_count": module_counts.get("navigator_find_paths", 0),
            "action_budget": self.action_budget,
            "timeout_ms": self.timeout_ms,
            "step_count": len(self.steps),
            "module_times_inclusive_ms": module_totals,
            "module_call_counts": module_counts,
            "covered_top_level_ms": round(covered_top_level_ms, 3),
            "unaccounted_ms": round(max(0.0, task_total_ms - covered_top_level_ms), 3),
        }
        if extra:
            run_record.update(extra)

        step_records: list[dict[str, Any]] = []
        for number in sorted(self.steps):
            step = dict(self.steps[number])
            step.pop("_step_start_perf_ns", None)
            step_records.append(
                {
                    "schema_version": "rq2-step.v2",
                    "run_id": self.run_id,
                    "task_id": self.task_id,
                    "method": self.method,
                    **step,
                }
            )

        self._final_result = {
            "run": run_record,
            "steps": step_records,
            "module_spans": list(self.spans),
        }
        should_persist = self.enabled if persist is None else bool(persist)
        if should_persist:
            self.persist_finalized()
        return self._final_result

    def persist_finalized(self) -> bool:
        """Write one finalized run exactly once after explicit acceptance."""

        if not self.enabled:
            return False
        if not self._finalized or self._final_result is None:
            raise RuntimeError("timing run must be finalized before persistence")
        if self._persisted:
            return False

        result = self._final_result
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._append_jsonl(self.output_dir / "runs.jsonl", result["run"])
        for step in result["steps"]:
            self._append_jsonl(self.output_dir / "steps.jsonl", step)
        for span in result["module_spans"]:
            self._append_jsonl(self.output_dir / "module_spans.jsonl", span)
        self._persisted = True
        logger.debug(
            "[RQ2Timing] saved run=%s task=%s method=%s outcome=%s total=%.1fms",
            self.run_id,
            self.task_id or "unmapped",
            self.method,
            result["run"]["run_outcome"],
            result["run"]["task_total_ms"],
        )
        return True

    @staticmethod
    def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
        with _WRITE_LOCK:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")


def _fmt(value: Any, missing: str = "-") -> str:
    if value is None:
        return missing
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def _short(value: Any, max_len: int = 120) -> str:
    text = _fmt(value, "")
    text = " ".join(text.split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def _append_compact_group(lines: list[str], title: str, rows: list[dict[str, Any]]) -> None:
    rendered_rows: list[str] = []
    for row in rows:
        parts = [
            f"{key}={_fmt(value)}"
            for key, value in row.items()
            if value is not None
        ]
        if parts:
            rendered_rows.append(" | ".join(parts))
    if not rendered_rows:
        return
    lines.append("")
    lines.append(f"[{title}]")
    lines.extend(rendered_rows)


def _format_step_table(steps: list[dict[str, Any]]) -> list[str]:
    if not steps:
        return []

    headers = [
        "#",
        "type",
        "ok",
        "total",
        "page",
        "pse",
        "uog",
        "nav",
        "path",
        "ctx",
        "model",
        "api",
        "act",
        "wait",
        "verify",
    ]
    rows = []
    for step in steps:
        rows.append([
            _fmt(step.get("step_number")),
            _short(step.get("action_type"), 10),
            _fmt(step.get("success")),
            _fmt(step.get("step_total_ms")),
            _short(step.get("current_page_id"), 16),
            _fmt(step.get("pse_estimate_ms")),
            _fmt(step.get("local_context_build_ms")),
            _fmt(step.get("navigator_find_paths_ms")),
            _fmt(step.get("planned_path_found")),
            _fmt(step.get("local_context_chars")),
            _fmt(step.get("model_predict_ms")),
            _fmt(step.get("worker_api_call_ms")),
            _fmt(step.get("physical_action_ms")),
            _fmt(step.get("screen_wait_ms")),
            _fmt(step.get("action_verifier_ms")),
        ])

    widths = [
        max(len(str(row[idx])) for row in [headers, *rows])
        for idx in range(len(headers))
    ]

    def _render_row(row: list[str]) -> str:
        return " | ".join(str(value).ljust(widths[idx]) for idx, value in enumerate(row))

    lines = ["", "[Steps]", _render_row(headers), _render_row(["-" * width for width in widths])]
    lines.extend(_render_row(row) for row in rows)
    return lines


def _format_step_details(steps: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for step in steps:
        details = []
        if step.get("planned_path_found") is not None:
            details.append(f"planned_path_found={_fmt(step.get('planned_path_found'))}")
        if step.get("elapsed_from_task_start_ms") is not None:
            details.append(f"elapsed={_fmt(step.get('elapsed_from_task_start_ms'))}ms")
        if step.get("action_verifier_valid") is not None:
            details.append(f"verifier_valid={_fmt(step.get('action_verifier_valid'))}")
        if step.get("error_message"):
            details.append(f"error={_short(step.get('error_message'))}")
        if step.get("action_verifier_reason"):
            details.append(f"reason={_short(step.get('action_verifier_reason'))}")

        # Keep success rows quiet unless they have verifier/error context.
        if not step.get("error_message") and not step.get("action_verifier_reason"):
            continue
        if not lines:
            lines.extend(["", "[Step Details]"])
        lines.append(f"step={_fmt(step.get('step_number'))} | " + " | ".join(details))
    return lines


def _format_readable_payload(payload: dict[str, Any]) -> str:
    lines = ["=" * 80]
    header = " | ".join(
        _fmt(payload.get(key))
        for key in ("timestamp", "event", "status")
        if key in payload
    )
    if header:
        lines.append(header)
    if payload.get("session_id") or payload.get("instruction"):
        lines.append(
            f"session={_fmt(payload.get('session_id'))} | "
            f"instruction={_short(payload.get('instruction'), 180)}"
        )
    if payload.get("reason"):
        lines.append(f"reason={_short(payload.get('reason'))}")

    summary = payload.get("summary")
    if isinstance(summary, dict):
        _append_compact_group(
            lines,
            "Task",
            [
                {
                    "total": summary.get("task_total_ms"),
                    "init": summary.get("task_init_ms"),
                    "loop": summary.get("step_loop_wall_ms"),
                    "finish": summary.get("task_finish_ms"),
                    "steps": summary.get("step_count"),
                },
                {
                    "pse": summary.get("pse_total_ms"),
                    "local_ctx": summary.get("local_context_total_ms"),
                    "target_resolve": summary.get("target_resolve_total_ms"),
                    "nav_init": summary.get("navigator_init_ms"),
                    "nav_path": summary.get("navigator_find_paths_total_ms"),
                    "path_found": summary.get("planned_path_found_count"),
                },
                {
                    "uitars": summary.get("uitars_total_ms"),
                    "api": summary.get("uitars_api_total_ms"),
                    "action": summary.get("physical_action_total_ms"),
                    "wait": summary.get("screen_wait_total_ms"),
                    "verifier": summary.get("action_verifier_total_ms"),
                },
                {
                    "actions": summary.get("action_counts"),
                },
            ],
        )

    steps = payload.get("steps")
    if isinstance(steps, list):
        dict_steps = [step for step in steps if isinstance(step, dict)]
        lines.extend(_format_step_table(dict_steps))
        lines.extend(_format_step_details(dict_steps))

    return "\n".join(lines) + "\n"


def record_task_timing(event: str, **data: Any) -> None:
    """Append one task timing event as JSONL plus a grouped readable log."""
    if not ENABLE_TASK_TIMING:
        return

    try:
        TASK_TIMING_LOG.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            **data,
        }
        with TASK_TIMING_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        with TASK_TIMING_READABLE_LOG.open("a", encoding="utf-8") as f:
            f.write(_format_readable_payload(payload))
        logger.debug("[TaskTiming] %s", payload)
    except Exception as exc:
        logger.debug("task timing log write failed: %s", exc)
