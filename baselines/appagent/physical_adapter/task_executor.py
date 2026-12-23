"""Read-only AppAgent deployment loop for physical IVI task execution."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2

from .actions import (
    ActionParseError,
    element_center_to_backend_coordinate,
    parse_grid_response,
    parse_task_response,
    point_to_backend_coordinate,
)
from .documents import DocumentStore
from .elements import VisualElement
from .explorer import CancelCheck, ClickExecutor, ObservationSource, VisionModel
from .labeling import draw_appagent_grid, draw_numbered_elements
from .prompts import build_grid_prompt, build_task_prompt


@dataclass(frozen=True)
class TaskExecutionResult:
    status: str
    rounds: int
    actions_executed: int
    error: str | None = None


def _grid_point(
    area: int,
    subarea: str,
    rows: int,
    cols: int,
    width: int,
    height: int,
) -> tuple[int, int]:
    row, col = divmod(area - 1, cols)
    x0, x1 = col * width / cols, (col + 1) * width / cols
    y0, y1 = row * height / rows, (row + 1) * height / rows
    fractions = {
        "top-left": (0.25, 0.25), "top": (0.5, 0.25), "top-right": (0.75, 0.25),
        "left": (0.25, 0.5), "center": (0.5, 0.5), "right": (0.75, 0.5),
        "bottom-left": (0.25, 0.75), "bottom": (0.5, 0.75), "bottom-right": (0.75, 0.75),
    }
    fx, fy = fractions[subarea]
    return round(x0 + (x1 - x0) * fx), round(y0 + (y1 - y0) * fy)


class PhysicalAppAgentTaskExecutor:
    """Keep upstream task execution and grid fallback, with tap-only I/O."""

    def __init__(
        self,
        observation_source: ObservationSource,
        model: VisionModel,
        click_executor: ClickExecutor,
        document_store: DocumentStore,
        run_dir: str | Path,
        max_rounds: int = 20,
        cancel_check: CancelCheck | None = None,
        timing_callback: Callable[[str, float, int], None] | None = None,
    ):
        self.observation_source = observation_source
        self.model = model
        self.click_executor = click_executor
        self.document_store = document_store
        self.run_dir = Path(run_dir)
        self.max_rounds = max_rounds
        self.cancel_check = cancel_check
        self.timing_callback = timing_callback

    def _record_timing(self, module_name: str, started: float, round_number: int) -> None:
        if self.timing_callback is not None:
            self.timing_callback(
                module_name,
                (time.perf_counter() - started) * 1000,
                round_number,
            )

    async def run(self, task_description: str) -> TaskExecutionResult:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        last_action = "None"
        after_seq: int | None = None
        observation = None
        grid_on = False
        actions_executed = 0

        for round_number in range(1, self.max_rounds + 1):
            if self.cancel_check is not None and await self.cancel_check():
                return TaskExecutionResult("cancelled", round_number - 1, actions_executed)
            if observation is None or after_seq is not None:
                observation = await self.observation_source.observe(after_frame_seq=after_seq)
                after_seq = None
            height, width = observation.image.shape[:2]

            if grid_on:
                prepare_started = time.perf_counter()
                model_image, rows, cols = draw_appagent_grid(observation.image)
                prompt = build_grid_prompt(task_description, last_action)
                self._record_timing("prompt_build", prepare_started, round_number)
                response = await self.model.respond(prompt, [model_image])
                save_started = time.perf_counter()
                self._write_round(round_number, "grid", model_image, prompt, response)
                self._record_timing("save_round_artifacts", save_started, round_number)
                parse_started = time.perf_counter()
                try:
                    action = parse_grid_response(response, rows * cols)
                except ActionParseError as exc:
                    return TaskExecutionResult("invalid_action", round_number, actions_executed, str(exc))
                finally:
                    self._record_timing("action_parse", parse_started, round_number)
                if action.action_type == "FINISH":
                    return TaskExecutionResult("finished", round_number, actions_executed)
                coordinate_started = time.perf_counter()
                x, y = _grid_point(action.area, action.subarea, rows, cols, width, height)  # type: ignore[arg-type]
                coordinate = point_to_backend_coordinate(x, y, (width, height), observation.roi_info)
                self._record_timing("coordinate_mapping", coordinate_started, round_number)
                component = f"grid {action.area} {action.subarea}"
                thought, summary = action.thought, action.summary
                grid_on = False
            else:
                annotation_started = time.perf_counter()
                elements = [
                    VisualElement(i, e.uid, e.bbox, e.element_type, e.text, e.confidence)
                    for i, e in enumerate(observation.elements, start=1)
                ]
                model_image = draw_numbered_elements(observation.image, elements)
                self._record_timing("image_annotation", annotation_started, round_number)
                docs_started = time.perf_counter()
                docs = self._documentation_for(elements)
                self._record_timing("document_lookup", docs_started, round_number)
                prompt_started = time.perf_counter()
                prompt = build_task_prompt(task_description, last_action, docs)
                self._record_timing("prompt_build", prompt_started, round_number)
                response = await self.model.respond(prompt, [model_image])
                save_started = time.perf_counter()
                self._write_round(round_number, "labeled", model_image, prompt, response)
                self._record_timing("save_round_artifacts", save_started, round_number)
                parse_started = time.perf_counter()
                try:
                    action = parse_task_response(response, len(elements))
                except ActionParseError as exc:
                    return TaskExecutionResult("invalid_action", round_number, actions_executed, str(exc))
                finally:
                    self._record_timing("action_parse", parse_started, round_number)
                if action.action_type == "FINISH":
                    return TaskExecutionResult("finished", round_number, actions_executed)
                if action.action_type == "grid":
                    grid_on = True
                    last_action = action.summary
                    continue
                assert action.element_index is not None
                coordinate_started = time.perf_counter()
                element = elements[action.element_index - 1]
                coordinate = element_center_to_backend_coordinate(
                    element, (width, height), observation.roi_info
                )
                self._record_timing("coordinate_mapping", coordinate_started, round_number)
                component = element.text or element.uid
                thought, summary = action.thought, action.summary

            physical_action = {
                "action_type": "click",
                "args": {"coordinate": coordinate, "component": component},
                "thought": thought,
                "action_desc": f"tap: {component}",
                "appagent_summary": summary,
            }
            # A model request can take several minutes. The user may cancel
            # while it is in flight, so re-check immediately before any real
            # robotic-arm command rather than only at the start of the round.
            if self.cancel_check is not None and await self.cancel_check():
                return TaskExecutionResult("cancelled", round_number, actions_executed)
            success, error = await self.click_executor(physical_action)
            if not success:
                return TaskExecutionResult("execution_error", round_number, actions_executed, error)
            actions_executed += 1
            last_action = summary
            after_seq = observation.frame_seq
            observation = None

        return TaskExecutionResult("max_rounds", self.max_rounds, actions_executed)

    def _documentation_for(self, elements: list[VisualElement]) -> str:
        chunks = []
        for element in elements:
            if not self.document_store.exists(element.uid):
                continue
            tap_doc = self.document_store.load(element.uid)["tap"]
            if tap_doc:
                chunks.append(
                    f"Documentation of UI element labeled '{element.display_index}':\n"
                    f"This UI element is clickable. {tap_doc}"
                )
        return "\n\n".join(chunks)

    def _write_round(self, round_number: int, suffix: str, image, prompt: str, response: str) -> None:
        image_path = self.run_dir / f"task_{round_number}_{suffix}.png"
        if not cv2.imwrite(str(image_path), image):
            raise OSError(f"failed to write {image_path}")
        with (self.run_dir / "task.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    {"step": round_number, "prompt": prompt, "response": response},
                    ensure_ascii=False,
                )
                + "\n"
            )
