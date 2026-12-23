"""Task-oriented AppAgent exploration over a physical click-only boundary."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Protocol, Sequence

import cv2
import numpy as np

from .actions import (
    ActionParseError,
    element_center_to_backend_coordinate,
    parse_explore_response,
    parse_reflection_response,
    resolve_element,
)
from .documents import DocumentStore
from .elements import VisualElement
from .labeling import draw_numbered_elements
from .prompts import build_explore_prompt, build_reflection_prompt
from .synthetic_xml import build_synthetic_xml


@dataclass(frozen=True)
class PhysicalObservation:
    image: np.ndarray
    elements: Sequence[VisualElement]
    roi_info: dict | None = None
    frame_seq: int | None = None


class ObservationSource(Protocol):
    async def observe(self, after_frame_seq: int | None = None) -> PhysicalObservation: ...


class VisionModel(Protocol):
    async def respond(self, prompt: str, images: Sequence[np.ndarray]) -> str: ...


ClickExecutor = Callable[[dict], Awaitable[tuple[bool, str | None]]]
BackExecutor = Callable[[], Awaitable[bool]]
CancelCheck = Callable[[], Awaitable[bool]]
TraceCallback = Callable[[dict], None]


@dataclass(frozen=True)
class ExplorationResult:
    status: str
    rounds: int
    documents_generated: int
    error: str | None = None


class PhysicalAppAgentExplorer:
    """Preserve AppAgent's exploration policy while replacing its Android I/O."""

    def __init__(
        self,
        observation_source: ObservationSource,
        model: VisionModel,
        click_executor: ClickExecutor,
        document_store: DocumentStore,
        run_dir: str | Path,
        max_rounds: int = 10,
        back_executor: BackExecutor | None = None,
        cancel_check: CancelCheck | None = None,
        trace_callback: TraceCallback | None = None,
    ):
        self.observation_source = observation_source
        self.model = model
        self.click_executor = click_executor
        self.document_store = document_store
        self.run_dir = Path(run_dir)
        self.max_rounds = max_rounds
        self.back_executor = back_executor
        self.cancel_check = cancel_check
        self.trace_callback = trace_callback

    async def run(self, task_description: str) -> ExplorationResult:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        useless: set[str] = set()
        last_action = "None"
        docs_generated = 0

        for round_number in range(1, self.max_rounds + 1):
            if self.cancel_check is not None and await self.cancel_check():
                return ExplorationResult("cancelled", round_number - 1, docs_generated)
            before = await self.observation_source.observe()
            elements = [element for element in before.elements if element.uid not in useless]
            if not elements:
                return ExplorationResult("no_elements", round_number - 1, docs_generated)

            # Filtering changes per-frame ordinals, so rebuild immutable elements
            # with contiguous labels while preserving stable documentation uids.
            elements = [
                VisualElement(i, e.uid, e.bbox, e.element_type, e.text, e.confidence)
                for i, e in enumerate(elements, start=1)
            ]
            self._trace(
                {
                    "event": "tagged_observation",
                    "round": round_number,
                    "tags": [
                        {
                            "tag": element.display_index,
                            "uid": element.uid,
                            "name": element.text,
                            "type": element.element_type,
                            "bbox": list(element.bbox),
                        }
                        for element in elements
                    ],
                }
            )
            height, width = before.image.shape[:2]
            labelled = draw_numbered_elements(before.image, elements)
            self._write_image(round_number, "before", before.image)
            self._write_image(round_number, "before_labeled", labelled)
            build_synthetic_xml(elements, width, height, self.run_dir / f"{round_number}.xml")

            explore_prompt = build_explore_prompt(task_description, last_action)
            explore_response = await self.model.respond(explore_prompt, [labelled])
            self._append_log("explore.jsonl", round_number, explore_prompt, explore_response)
            self._trace(
                {
                    "event": "exploration_model_response",
                    "round": round_number,
                    "response": explore_response,
                }
            )
            try:
                action = parse_explore_response(explore_response, len(elements))
            except ActionParseError as exc:
                return ExplorationResult("invalid_action", round_number, docs_generated, str(exc))
            if action.action_type == "FINISH":
                return ExplorationResult("finished", round_number, docs_generated)

            element = resolve_element(action, elements)
            coordinate = element_center_to_backend_coordinate(element, (width, height), before.roi_info)
            # Exploration model calls are slow enough that cancellation may
            # arrive after the round starts. Never issue a physical click
            # without checking again at the action boundary.
            if self.cancel_check is not None and await self.cancel_check():
                return ExplorationResult("cancelled", round_number, docs_generated)
            success, error = await self.click_executor(
                {
                    "action_type": "click",
                    "args": {
                        "coordinate": coordinate,
                        "component": element.text or element.uid,
                        "appagent_uid": element.uid,
                        "appagent_display_index": element.display_index,
                        "appagent_bbox": list(element.bbox),
                    },
                    "thought": action.thought,
                    "action_desc": f"tap({element.display_index}): {element.text or element.uid}",
                    "appagent_observation": action.observation,
                    "appagent_summary": action.summary,
                }
            )
            if not success:
                return ExplorationResult("execution_error", round_number, docs_generated, error)

            # Upstream AppAgent captures only a fresh screenshot here. Element
            # extraction belongs to the next exploration round, not to the
            # before/after reflection pair.
            capture = getattr(self.observation_source, "capture", None)
            if callable(capture):
                after = await capture(after_frame_seq=before.frame_seq)
            else:
                # Compatibility path for non-camera/replay observation sources.
                after = await self.observation_source.observe(after_frame_seq=before.frame_seq)
            self._write_image(round_number, "after", after.image)
            # Upstream AppAgent draws the pre-action element labels on both
            # images used for reflection. Keep that exact comparison contract:
            # the model can refer to the same numeric target before and after
            # the physical click even when the screen content changed.
            after_labelled = draw_numbered_elements(after.image, elements)
            self._write_image(round_number, "after_labeled", after_labelled)
            last_action = action.summary

            reflect_prompt = build_reflection_prompt(
                element.display_index, task_description, last_action
            )
            reflect_response = await self.model.respond(reflect_prompt, [labelled, after_labelled])
            self._append_log("reflect.jsonl", round_number, reflect_prompt, reflect_response)
            self._trace(
                {
                    "event": "reflection_model_response",
                    "round": round_number,
                    "response": reflect_response,
                }
            )
            try:
                reflection = parse_reflection_response(reflect_response)
            except ActionParseError as exc:
                return ExplorationResult("invalid_reflection", round_number, docs_generated, str(exc))

            if reflection.decision == "INEFFECTIVE":
                useless.add(element.uid)
                last_action = "None"
                continue

            if self.document_store.save_tap(element.uid, reflection.documentation):
                docs_generated += 1
            if reflection.decision in {"BACK", "CONTINUE"}:
                useless.add(element.uid)
                last_action = "None"
            if reflection.decision == "BACK":
                if self.cancel_check is not None and await self.cancel_check():
                    return ExplorationResult("cancelled", round_number, docs_generated)
                if self.back_executor is None or not await self.back_executor():
                    return ExplorationResult(
                        "back_unavailable",
                        round_number,
                        docs_generated,
                        "BACK must be performed by tapping a visible back affordance",
                    )

        return ExplorationResult("max_rounds", self.max_rounds, docs_generated)

    def _write_image(self, round_number: int, suffix: str, image: np.ndarray) -> None:
        path = self.run_dir / f"{round_number}_{suffix}.png"
        if not cv2.imwrite(str(path), image):
            raise OSError(f"failed to write exploration image {path}")

    def _append_log(self, filename: str, round_number: int, prompt: str, response: str) -> None:
        payload = {"step": round_number, "prompt": prompt, "response": response}
        with (self.run_dir / filename).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def _trace(self, payload: dict) -> None:
        if self.trace_callback is not None:
            self.trace_callback(payload)
