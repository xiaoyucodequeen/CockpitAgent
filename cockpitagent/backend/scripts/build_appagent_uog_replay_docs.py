"""Build AppAgent documents from strict, read-only UOG screenshot replay.

Example:
    python cockpitagent/backend/scripts/build_appagent_uog_replay_docs.py \
        --device-id default --tasks all --max-rounds 10
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Sequence


REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
for import_root in (str(REPO_ROOT), str(BACKEND_ROOT)):
    if import_root not in sys.path:
        sys.path.insert(0, import_root)

from baselines.appagent.physical_adapter.documents import DocumentStore
from baselines.appagent.physical_adapter.elements import SemanticVisualElementProvider
from baselines.appagent.physical_adapter.explorer import PhysicalAppAgentExplorer
from baselines.appagent.physical_adapter.model_adapter import OpenAICompatibleVisionModel
from config import settings
from database.base import async_session
from managers.appagent_uog_replay import ReplayDataError, UOGReplayEnvironment
from utils.benchmark_catalog import CATALOG_PATH, get_benchmark_task, load_benchmark_tasks


logger = logging.getLogger("appagent_uog_replay")
INITIAL_PAGE_MAP = (
    BACKEND_ROOT / "config" / "appagent_uog_replay_initial_pages_v1.json"
)


class CountingVisionModel:
    def __init__(self, inner: OpenAICompatibleVisionModel, *, role: str, counters: dict):
        self.inner = inner
        self.role = role
        self.counters = counters

    async def respond(self, prompt: str, images: Sequence) -> str:
        started = time.perf_counter()
        call_role = self.role
        if self.role == "action":
            call_role = "reflection" if "Decision:" in prompt else "exploration_decision"
        try:
            return await self.inner.respond(prompt, images)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000.0
            self.counters["calls"][call_role] = self.counters["calls"].get(call_role, 0) + 1
            self.counters["timings_ms"][call_role] = (
                self.counters["timings_ms"].get(call_role, 0.0) + duration_ms
            )

    async def close(self) -> None:
        await self.inner.close()


def append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False) + "\n")


def select_tasks(value: str) -> list[dict]:
    if value.strip().casefold() == "all":
        return [dict(task) for task in load_benchmark_tasks()]
    task_ids = [part.strip().upper() for part in value.split(",") if part.strip()]
    tasks: list[dict] = []
    missing: list[str] = []
    for task_id in task_ids:
        task = get_benchmark_task(task_id)
        if task is None:
            missing.append(task_id)
        else:
            tasks.append(task)
    if missing:
        raise ValueError(f"unknown benchmark task ids: {', '.join(missing)}")
    if not tasks:
        raise ValueError("--tasks must be 'all' or a comma-separated task id list")
    return tasks


async def run_batch(args: argparse.Namespace) -> dict:
    tasks = select_tasks(args.tasks)
    run_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
    root = REPO_ROOT / "outputs" / "appagent" / args.device_id
    docs_dir = root / "uog_replay_docs"
    batch_dir = root / "uog_replay_runs" / run_id
    batch_dir.mkdir(parents=True, exist_ok=False)
    task_summary_path = batch_dir / "tasks.jsonl"
    shared_element_cache: dict = {}
    counters = {"calls": {}, "timings_ms": {}}
    batch_started = time.perf_counter()

    action_raw = OpenAICompatibleVisionModel(
        settings.APPAGENT_BASE_URL,
        settings.APPAGENT_MODEL_ID,
        settings.APPAGENT_API_KEY,
        max_tokens=settings.APPAGENT_MAX_TOKENS,
        temperature=settings.APPAGENT_TEMPERATURE,
        timeout_seconds=settings.APPAGENT_MODEL_TIMEOUT,
    )
    perception_raw = OpenAICompatibleVisionModel(
        settings.APPAGENT_BASE_URL,
        settings.APPAGENT_MODEL_ID,
        settings.APPAGENT_API_KEY,
        max_tokens=settings.APPAGENT_PERCEPTION_MAX_TOKENS,
        temperature=0.0,
        timeout_seconds=settings.APPAGENT_MODEL_TIMEOUT,
    )
    action_model = CountingVisionModel(action_raw, role="action", counters=counters)
    perception_model = CountingVisionModel(perception_raw, role="element_detection", counters=counters)
    element_provider = SemanticVisualElementProvider(perception_model.respond)
    document_store = DocumentStore(docs_dir)
    outcomes: list[dict] = []

    try:
        for task in tasks:
            task_id = str(task["task_id"])
            task_dir = batch_dir / task_id
            task_dir.mkdir(parents=True, exist_ok=False)
            trace_path = task_dir / "replay_trace.jsonl"
            task_started = time.perf_counter()
            task_counter_before = {
                "calls": dict(counters["calls"]),
                "timings_ms": dict(counters["timings_ms"]),
            }

            def trace(payload: dict) -> None:
                append_jsonl(
                    trace_path,
                    {"timestamp": datetime.now().isoformat(), "task_id": task_id, **payload},
                )

            environment = UOGReplayEnvironment(
                async_session,
                element_provider,
                device_id=args.device_id,
                initial_page_map_path=INITIAL_PAGE_MAP,
                backend_root=BACKEND_ROOT,
                trace_callback=trace,
                element_cache=shared_element_cache,
                perception_metadata_getter=lambda: dict(
                    perception_raw.last_response_metadata
                ),
            )
            result = None
            status = "completed"
            failure_code = None
            failure_detail = None
            try:
                await environment.set_initial_page(str(task["initial_page_label"]))
                explorer = PhysicalAppAgentExplorer(
                    observation_source=environment,
                    model=action_model,
                    click_executor=environment.execute_click,
                    document_store=document_store,
                    run_dir=task_dir,
                    max_rounds=args.max_rounds,
                    back_executor=environment.execute_back,
                    trace_callback=trace,
                )
                result = await explorer.run(str(task["instruction"]))
                if result.status == "execution_error" and environment.last_error is not None:
                    status = "replay_data_incomplete"
                    failure_code = environment.last_error.code
                    failure_detail = environment.last_error.detail
                elif result.status in {"invalid_action", "invalid_reflection", "no_elements"}:
                    status = "replay_data_incomplete"
                    failure_code = "invalid_model_response"
                    failure_detail = result.error or result.status
                elif result.status == "back_unavailable":
                    status = "replay_data_incomplete"
                    failure_code = (
                        environment.last_error.code if environment.last_error else "transition_missing"
                    )
                    failure_detail = (
                        environment.last_error.detail if environment.last_error else result.error
                    )
                elif result.status not in {"finished", "max_rounds"}:
                    status = "replay_data_incomplete"
                    failure_code = "invalid_model_response"
                    failure_detail = result.error or result.status
            except ReplayDataError as exc:
                status = "replay_data_incomplete"
                failure_code = exc.code
                failure_detail = exc.detail
                trace({"event": "replay_failure", "code": exc.code, "detail": exc.detail})
            except Exception as exc:  # Model/protocol failures are fail-closed per task.
                status = "replay_data_incomplete"
                failure_code = "invalid_model_response"
                failure_detail = str(exc)
                trace({"event": "replay_failure", "code": failure_code, "detail": failure_detail})

            calls_delta = {
                key: value - task_counter_before["calls"].get(key, 0)
                for key, value in counters["calls"].items()
            }
            timing_delta = {
                key: round(value - task_counter_before["timings_ms"].get(key, 0.0), 3)
                for key, value in counters["timings_ms"].items()
            }
            outcome = {
                "task_id": task_id,
                "instruction": task["instruction"],
                "initial_page_label": task["initial_page_label"],
                "initial_page_id": environment.visited_pages[0] if environment.visited_pages else None,
                "status": status,
                "explorer_status": result.status if result is not None else None,
                "rounds": result.rounds if result is not None else 0,
                "documents_generated": result.documents_generated if result is not None else 0,
                "visited_pages": environment.visited_pages,
                "failure_code": failure_code,
                "failure_detail": failure_detail,
                "model_calls": calls_delta,
                "model_timings_ms": timing_delta,
                "offline_total_ms": round((time.perf_counter() - task_started) * 1000.0, 3),
                "trace_path": str(trace_path.relative_to(REPO_ROOT)),
            }
            outcomes.append(outcome)
            append_jsonl(task_summary_path, outcome)
            logger.info(
                "[%s] %s docs=%s failure=%s",
                task_id,
                status,
                outcome["documents_generated"],
                failure_code,
            )
    finally:
        await action_model.close()
        await perception_model.close()

    catalog_hash = hashlib.sha256(CATALOG_PATH.read_bytes()).hexdigest()
    manifest = {
        "run_id": run_id,
        "created_at": datetime.now().isoformat(),
        "uog_device_id": args.device_id,
        "benchmark_version": CATALOG_PATH.name,
        "benchmark_sha256": catalog_hash,
        "initial_page_mapping": INITIAL_PAGE_MAP.name,
        "appagent_model_id": settings.APPAGENT_MODEL_ID,
        "max_rounds": args.max_rounds,
        "document_directory": str(docs_dir.relative_to(REPO_ROOT)),
        "task_count": len(outcomes),
        "completed_count": sum(item["status"] == "completed" for item in outcomes),
        "stopped_count": sum(item["status"] == "replay_data_incomplete" for item in outcomes),
        "documents_generated": sum(item["documents_generated"] for item in outcomes),
        "data_gap_counts": {
            code: sum(item["failure_code"] == code for item in outcomes)
            for code in sorted({item["failure_code"] for item in outcomes if item["failure_code"]})
        },
        "model_calls": counters["calls"],
        "model_timings_ms": {key: round(value, 3) for key, value in counters["timings_ms"].items()},
        "offline_total_ms": round((time.perf_counter() - batch_started) * 1000.0, 3),
        "tasks_manifest": str(task_summary_path.relative_to(REPO_ROOT)),
    }
    (batch_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build AppAgent docs from strict UOG replay")
    parser.add_argument("--device-id", default="default")
    parser.add_argument("--tasks", default="all", help="all or comma-separated ids, e.g. T04,T12")
    parser.add_argument("--max-rounds", type=int, default=10)
    args = parser.parse_args()
    if args.max_rounds < 1:
        parser.error("--max-rounds must be at least 1")
    return args


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    try:
        manifest = asyncio.run(run_batch(parse_args()))
    except (ValueError, OSError) as exc:
        logger.error("UOG replay batch could not start: %s", exc)
        return 2
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
