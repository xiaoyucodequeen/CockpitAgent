from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parents[1]
for import_root in (str(REPO_ROOT), str(BACKEND_ROOT)):
    if import_root not in sys.path:
        sys.path.insert(0, import_root)
os.environ.setdefault("SKIP_ENV_VALIDATION", "true")
os.environ.setdefault("MODEL_API_KEY", "test-key")
os.environ.setdefault("MODEL_BASE_URL", "http://localhost:8001/v1")
os.environ.setdefault("MODEL_ID", "test-model")

from baselines.appagent.physical_adapter.documents import DocumentStore
from baselines.appagent.physical_adapter.elements import VisualElement
from baselines.appagent.physical_adapter.explorer import PhysicalAppAgentExplorer
from database.models.knowledge import (
    KnowledgeElement,
    KnowledgePage,
    KnowledgePageScreenshot,
    KnowledgeTransition,
)
from managers.appagent_uog_replay import (
    ReplayDataError,
    UOGReplayEnvironment,
    match_clicked_element,
    parse_normalized_bbox,
)


def make_image(path: Path, value: int = 0) -> bytes:
    image = np.full((100, 200, 3), value, np.uint8)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    payload = encoded.tobytes()
    path.write_bytes(payload)
    return payload


class FixedProvider:
    def __init__(self):
        self.calls = 0
        self.element = VisualElement(1, "visual_settings", (20, 20, 60, 60), "icon", "设置")

    async def detect_async(self, _image):
        self.calls += 1
        return [self.element]


class FakeResult:
    def __init__(self, rows):
        self.rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return list(self.rows)

    def scalar_one_or_none(self):
        if len(self.rows) > 1:
            raise AssertionError(f"expected at most one row, got {len(self.rows)}")
        return self.rows[0] if self.rows else None


class FakeDatabase:
    def __init__(self, rows):
        self.rows = rows

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def execute(self, statement):
        entity = statement.column_descriptions[0].get("entity")
        params = statement.compile().params
        values = set()
        for value in params.values():
            if isinstance(value, (list, tuple, set)):
                values.update(str(item) for item in value)
            else:
                values.add(str(value))
        candidates = list(self.rows.get(entity, []))
        if entity is KnowledgePage:
            candidates = [
                row for row in candidates if row.page_id in values or row.page_name in values
            ]
        elif entity in {KnowledgeElement, KnowledgePageScreenshot}:
            candidates = [row for row in candidates if row.page_id in values]
        elif entity is KnowledgeTransition:
            candidates = [
                row
                for row in candidates
                if row.source_page_id in values and row.trigger_element_id in values
            ]
        return FakeResult(candidates)


class FakeSessionFactory:
    def __init__(self, rows):
        self.rows = rows

    def __call__(self):
        return FakeDatabase(self.rows)


class ReplayTests(unittest.TestCase):
    def test_bbox_formats_are_normalized_strictly(self):
        self.assertEqual(parse_normalized_bbox([100, 200, 300, 400]), (0.1, 0.2, 0.3, 0.4))
        self.assertEqual(
            parse_normalized_bbox('{"bbox": [0.1, 0.2, 0.3, 0.4]}'),
            (0.1, 0.2, 0.3, 0.4),
        )
        self.assertEqual(
            parse_normalized_bbox('{"bbox": "[100, 200, 300, 400]"}'),
            (0.1, 0.2, 0.3, 0.4),
        )
        self.assertIsNone(parse_normalized_bbox("[0.4, 0.2, 0.3, 0.5]"))
        self.assertIsNone(parse_normalized_bbox("not a bbox"))

    def test_unique_bbox_match_and_exact_name_disambiguation(self):
        action = {
            "args": {
                "coordinate": [200, 400],
                "component": "设置",
                "appagent_bbox": [20, 20, 60, 60],
            }
        }
        unique = KnowledgeElement(
            device_id="default",
            page_id="p1",
            element_id="e1",
            type="icon",
            display_text="设置",
            position=json.dumps({"bbox": [0.1, 0.2, 0.3, 0.6]}),
        )
        self.assertEqual(
            match_clicked_element(action=action, image_size=(200, 100), elements=[unique]).element_id,
            "e1",
        )
        broad = KnowledgeElement(
            device_id="default",
            page_id="p1",
            element_id="e2",
            type="container",
            display_text="卡片",
            position=json.dumps({"bbox": [0.0, 0.0, 0.5, 0.8]}),
        )
        self.assertEqual(
            match_clicked_element(
                action=action, image_size=(200, 100), elements=[broad, unique]
            ).element_id,
            "e1",
        )

    def test_ambiguous_or_unmatched_elements_fail_closed(self):
        action = {
            "args": {
                "coordinate": [200, 400],
                "component": "未知",
                "appagent_bbox": [20, 20, 60, 60],
            }
        }
        elements = [
            KnowledgeElement(
                device_id="default",
                page_id="p1",
                element_id=f"e{index}",
                type="icon",
                display_text=name,
                position=json.dumps({"bbox": bbox}),
            )
            for index, (name, bbox) in enumerate(
                [("设置", [0.1, 0.2, 0.3, 0.6]), ("卡片", [0.0, 0.0, 0.5, 0.8])], 1
            )
        ]
        with self.assertRaisesRegex(ReplayDataError, "element_ambiguous"):
            match_clicked_element(action=action, image_size=(200, 100), elements=elements)
        action["args"]["appagent_bbox"] = [160, 70, 190, 90]
        action["args"]["coordinate"] = [875, 800]
        with self.assertRaisesRegex(ReplayDataError, "element_unmatched"):
            match_clicked_element(action=action, image_size=(200, 100), elements=elements)

    def test_replay_transition_back_and_detection_cache(self):
        async def scenario(root: Path):
            make_image(root / "p1.jpg", 10)
            make_image(root / "p2.jpg", 20)
            pages = [
                KnowledgePage(device_id="default", page_id="p1", page_name="Start", screenshot_path="p1.jpg"),
                KnowledgePage(device_id="default", page_id="p2", page_name="Target", screenshot_path="p2.jpg"),
            ]
            element = KnowledgeElement(
                device_id="default", page_id="p1", element_id="e1", type="icon",
                display_text="设置", position=json.dumps({"bbox": [0.1, 0.2, 0.3, 0.6]}),
            )
            transition = KnowledgeTransition(
                device_id="default", transition_id="t1", source_page_id="p1",
                trigger_element_id="e1", action="click", target_page_id="p2",
            )
            factory = FakeSessionFactory(
                {
                    KnowledgePage: pages,
                    KnowledgeElement: [element],
                    KnowledgeTransition: [transition],
                    KnowledgePageScreenshot: [],
                }
            )
            mapping = root / "mapping.json"
            mapping.write_text(
                json.dumps({"mappings": {"StartLabel": {"page_ids": ["p1"], "page_names": []}}}),
                encoding="utf-8",
            )
            provider = FixedProvider()
            environment = UOGReplayEnvironment(
                factory,
                provider,
                initial_page_map_path=mapping,
                backend_root=root,
            )
            await environment.set_initial_page("StartLabel")
            first = await environment.observe()
            await environment.observe()
            success, error = await environment.execute_click(
                {
                    "args": {
                        "coordinate": [200, 400],
                        "component": "设置",
                        "appagent_bbox": [20, 20, 60, 60],
                    }
                }
            )
            after = await environment.observe(after_frame_seq=first.frame_seq)
            back = await environment.execute_back()
            await environment.observe(after_frame_seq=after.frame_seq)
            return success, error, after.frame_seq, back, environment.current_page_id, provider.calls

        with tempfile.TemporaryDirectory() as directory:
            result = asyncio.run(scenario(Path(directory)))
        self.assertEqual(result[:5], (True, None, 2, True, "p1"))
        # p1 is detected once despite repeated observations and BACK; p2 once.
        self.assertEqual(result[5], 2)

    def test_missing_transition_stops_before_reflection_and_document_write(self):
        async def scenario(root: Path):
            make_image(root / "p1.jpg", 10)
            page = KnowledgePage(
                device_id="default", page_id="p1", page_name="Start", screenshot_path="p1.jpg"
            )
            element = KnowledgeElement(
                device_id="default", page_id="p1", element_id="e1", type="icon",
                display_text="设置", position=json.dumps({"bbox": [0.1, 0.2, 0.3, 0.6]}),
            )
            factory = FakeSessionFactory(
                {
                    KnowledgePage: [page],
                    KnowledgeElement: [element],
                    KnowledgeTransition: [],
                    KnowledgePageScreenshot: [],
                }
            )
            mapping = root / "mapping.json"
            mapping.write_text(
                json.dumps({"mappings": {"StartLabel": {"page_ids": ["p1"], "page_names": []}}}),
                encoding="utf-8",
            )
            environment = UOGReplayEnvironment(
                factory, FixedProvider(), initial_page_map_path=mapping, backend_root=root
            )
            await environment.set_initial_page("StartLabel")

            class Model:
                def __init__(self):
                    self.calls = 0

                async def respond(self, _prompt, _images):
                    self.calls += 1
                    return "Observation: settings\nThought: tap\nAction: tap(1)\nSummary: tapped settings"

            model = Model()
            store = DocumentStore(root / "docs")
            result = await PhysicalAppAgentExplorer(
                environment,
                model,
                environment.execute_click,
                store,
                root / "run",
                max_rounds=2,
            ).run("打开设置")
            return result, model.calls, list((root / "docs").glob("*.txt")) if (root / "docs").exists() else []

        with tempfile.TemporaryDirectory() as directory:
            result, model_calls, docs = asyncio.run(scenario(Path(directory)))
        self.assertEqual(result.status, "execution_error")
        self.assertIn("transition_missing", result.error or "")
        self.assertEqual(model_calls, 1)
        self.assertEqual(docs, [])

    def test_multiple_reference_screenshots_choose_smallest_id_deterministically(self):
        async def scenario(root: Path):
            one = make_image(root / "one.jpg", 10)
            two = make_image(root / "two.jpg", 20)
            page = KnowledgePage(device_id="default", page_id="p1", page_name="Start")
            references = [
                KnowledgePageScreenshot(
                    id=1, device_id="default", page_id="p1", image_hash="one", screenshot_bytes=one,
                    phash=1, dhash="1", is_reference=True,
                ),
                KnowledgePageScreenshot(
                    id=2, device_id="default", page_id="p1", image_hash="two", screenshot_bytes=two,
                    phash=2, dhash="2", is_reference=True,
                ),
            ]
            factory = FakeSessionFactory(
                {KnowledgePage: [page], KnowledgePageScreenshot: references}
            )
            mapping = root / "mapping.json"
            mapping.write_text(
                json.dumps({"mappings": {"StartLabel": {"page_ids": ["p1"], "page_names": []}}}),
                encoding="utf-8",
            )
            environment = UOGReplayEnvironment(
                factory, FixedProvider(), initial_page_map_path=mapping, backend_root=root
            )
            await environment.set_initial_page("StartLabel")
            observation = await environment.observe()
            return int(observation.image[0, 0, 0])

        with tempfile.TemporaryDirectory() as directory:
            pixel = asyncio.run(scenario(Path(directory)))
        self.assertLess(pixel, 15)


if __name__ == "__main__":
    unittest.main()
