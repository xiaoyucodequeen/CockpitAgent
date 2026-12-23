from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import numpy as np

from baselines.appagent.physical_adapter.actions import (
    ActionParseError,
    element_center_to_backend_coordinate,
    parse_explore_response,
    parse_task_response,
)
from baselines.appagent.physical_adapter.documents import DocumentStore
from baselines.appagent.physical_adapter.elements import (
    SemanticVisualElementProvider,
    VisualElement,
    VisualElementProvider,
)
from baselines.appagent.physical_adapter.explorer import (
    PhysicalAppAgentExplorer,
    PhysicalObservation,
)
from baselines.appagent.physical_adapter.model_adapter import OpenAICompatibleVisionModel
from baselines.appagent.physical_adapter.model_adapter import AppAgentModelError
from baselines.appagent.physical_adapter.prompts import build_task_prompt
from baselines.appagent.physical_adapter.synthetic_xml import build_synthetic_xml
from baselines.appagent.physical_adapter.task_executor import PhysicalAppAgentTaskExecutor


class FakeDetector:
    def __init__(self, widgets):
        self.widgets = widgets

    def detect(self, _frame):
        return self.widgets


class AppAgentPhysicalAdapterTests(unittest.TestCase):
    def test_task_prompt_invalidates_previous_frame_numbers_and_prioritizes_finish(self):
        prompt = build_task_prompt(
            "打开车辆设置",
            "The latest decision was to tap the icon labeled 5.",
            "",
        )
        self.assertIn("tag mentioned in past actions is invalid", prompt)
        self.assertIn("already satisfied", prompt)
        self.assertIn("output FINISH", prompt)
        self.assertNotIn("labeled 5", prompt)

    def test_model_endpoint_accepts_v1_and_vendor_v3_base_urls(self):
        common = {"model_id": "m", "api_key": "k"}
        self.assertEqual(
            OpenAICompatibleVisionModel("http://host/v1", **common).endpoint,
            "http://host/v1/chat/completions",
        )
        self.assertEqual(
            OpenAICompatibleVisionModel("https://host/api/v3", **common).endpoint,
            "https://host/api/v3/chat/completions",
        )

    def test_model_timeout_error_reports_the_configured_duration(self):
        class TimeoutRequest:
            async def __aenter__(self):
                raise asyncio.TimeoutError

            async def __aexit__(self, *_args):
                return False

        class Session:
            closed = False

            def post(self, *_args, **_kwargs):
                return TimeoutRequest()

        model = OpenAICompatibleVisionModel(
            "https://host/v1",
            "m",
            "k",
            timeout_seconds=180,
            session=Session(),
        )
        with self.assertRaisesRegex(AppAgentModelError, "timed out after 180 seconds"):
            asyncio.run(model.respond("test", [np.zeros((8, 8, 3), dtype=np.uint8)]))

    def test_model_can_disable_thinking_for_appagent_only(self):
        class Response:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def text(self):
                return "ok"

            async def json(self):
                return {
                    "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
                    "model": "m",
                    "usage": {},
                }

        class Session:
            closed = False

            def __init__(self):
                self.payload = None

            def post(self, *_args, **kwargs):
                self.payload = kwargs["json"]
                return Response()

        session = Session()
        model = OpenAICompatibleVisionModel(
            "https://host/v1",
            "m",
            "k",
            thinking_type="disabled",
            session=session,
        )
        answer = asyncio.run(model.respond("test", [np.zeros((8, 8, 3), dtype=np.uint8)]))

        self.assertEqual(answer, "done")
        self.assertEqual(session.payload["thinking"], {"type": "disabled"})

    def test_visual_elements_have_per_frame_numbers_and_stable_uids(self):
        image = np.zeros((500, 1000, 3), dtype=np.uint8)
        first = VisualElementProvider(
            FakeDetector(
                [
                    {"type": "text", "bbox": [600, 100, 720, 150], "text": "空调", "conf": 0.9},
                    {"type": "text", "bbox": [100, 101, 200, 151], "text": "设置", "conf": 0.95},
                ]
            )
        ).detect(image)
        jittered = VisualElementProvider(
            FakeDetector([{"type": "text", "bbox": [102, 102, 202, 152], "text": "设置", "conf": 0.95}])
        ).detect(image)

        self.assertEqual([element.text for element in first], ["设置", "空调"])
        self.assertEqual([element.display_index for element in first], [1, 2])
        self.assertEqual(first[0].uid, jittered[0].uid)

    def test_semantic_provider_converts_normalized_boxes_to_numbered_elements(self):
        image = np.zeros((500, 1000, 3), dtype=np.uint8)

        async def respond(_prompt, _images):
            return """```json
{"elements":[
  {"name":"设置","type":"icon","bbox":[100,200,200,300]},
  {"name":"空调","type":"card","bbox":[400,500,600,700]}
]}
```"""

        provider = SemanticVisualElementProvider(respond)
        elements = asyncio.run(provider.detect_async(image))

        self.assertEqual(provider.last_page_name, "")
        self.assertEqual([element.text for element in elements], ["设置", "空调"])
        self.assertEqual(elements[0].bbox, (100, 100, 200, 150))
        self.assertEqual(elements[1].bbox, (400, 250, 600, 350))
        self.assertEqual([element.element_type for element in elements], ["icon", "card"])
        self.assertEqual([element.confidence for element in elements], [0.75, 0.75])

    def test_synthetic_xml_contains_all_fields_expected_by_appagent(self):
        with tempfile.TemporaryDirectory() as directory:
            element = VisualElement(1, "visual_text_settings_123", (10, 20, 110, 70), "text", "设置", 0.9)
            path = Path(directory) / "screen.xml"
            xml_text = build_synthetic_xml([element], 800, 480, path)
            node = ET.fromstring(xml_text).find("./node/node")

            self.assertEqual(path.read_text(encoding="utf-8"), xml_text)
            self.assertIsNotNone(node)
            assert node is not None
            self.assertEqual(node.attrib["resource-id"], element.uid)
            self.assertEqual(node.attrib["bounds"], "[10,20][110,70]")
            self.assertEqual(node.attrib["clickable"], "true")
            self.assertEqual(node.attrib["content-desc"], "设置")
            self.assertTrue(node.attrib["index"].isdigit())

    def test_synthetic_xml_is_accepted_by_official_upstream_traverse_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            element = VisualElement(1, "visual_settings", (10, 20, 110, 70), "text", "设置")
            xml_path = root / "screen.xml"
            build_synthetic_xml([element], 800, 480, xml_path)

            config_stub = types.ModuleType("config")
            config_stub.load_config = lambda: {"MIN_DIST": 1}
            utils_stub = types.ModuleType("utils")
            utils_stub.print_with_color = lambda *_args, **_kwargs: None
            source = (
                Path(__file__).resolve().parents[3]
                / "baselines"
                / "appagent"
                / "upstream"
                / "scripts"
                / "and_controller.py"
            )
            spec = importlib.util.spec_from_file_location("appagent_upstream_controller_test", source)
            self.assertIsNotNone(spec)
            module = importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules, {"config": config_stub, "utils": utils_stub}):
                assert spec is not None and spec.loader is not None
                spec.loader.exec_module(module)
            parsed = []
            module.traverse_tree(str(xml_path), parsed, "clickable", True)

            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0].bbox, ((10, 20), (110, 70)))
            self.assertIn("visual_settings", parsed[0].uid)

    def test_click_only_parser_rejects_swipe_and_out_of_range_index(self):
        base = "Observation: screen\nThought: next\nAction: {action}\nSummary: did next"
        action = parse_explore_response(base.format(action="tap(2)"), element_count=2)
        self.assertEqual(action.action_type, "tap")
        self.assertEqual(action.element_index, 2)

        keyword_action = parse_explore_response(
            base.format(action="tap(element=2)"), element_count=2
        )
        self.assertEqual(keyword_action.element_index, 2)

        task_action = parse_task_response(
            base.format(action="tap(element = 2)"), element_count=2
        )
        self.assertEqual(task_action.action_type, "tap")
        self.assertEqual(task_action.element_index, 2)

        with self.assertRaisesRegex(ActionParseError, "only tap"):
            parse_explore_response(base.format(action='swipe(1, "up", "short")'), element_count=2)
        with self.assertRaisesRegex(ActionParseError, "outside"):
            parse_explore_response(base.format(action="tap(3)"), element_count=2)

    def test_roi_center_maps_to_existing_physical_backend_coordinate_space(self):
        element = VisualElement(1, "visual_x", (400, 300, 600, 500), "icon")
        coordinate = element_center_to_backend_coordinate(
            element,
            image_size=(1000, 800),
            roi_info={"bbox_4000": (1000, 600, 2000, 1200)},
        )
        # ROI center -> (2000, 1200) in the 4000x3000 camera/robot frame, then
        # PhysicalBackend's input convention divides x by 4 and y by 3.
        self.assertEqual(coordinate, [500, 400])

    def test_explorer_preserves_reflection_and_writes_tap_document(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            image = np.zeros((200, 300, 3), dtype=np.uint8)
            element = VisualElement(1, "visual_text_settings", (50, 40, 150, 90), "text", "设置", 0.99)

            class Source:
                def __init__(self):
                    self.observe_calls = []
                    self.capture_calls = []

                async def observe(self, after_frame_seq=None):
                    self.observe_calls.append(after_frame_seq)
                    seq = 10 + len(self.observe_calls)
                    return PhysicalObservation(image.copy(), [element], None, seq)

                async def capture(self, after_frame_seq=None):
                    self.capture_calls.append(after_frame_seq)
                    return PhysicalObservation(image.copy(), [], None, 20)

            class Model:
                def __init__(self):
                    self.responses = iter(
                        [
                            "Observation: settings icon\nThought: open it\nAction: tap(1)\nSummary: opened settings",
                            "Decision: SUCCESS\nThought: the settings page opened\nDocumentation: Opens vehicle settings.",
                            "Observation: done\nThought: complete\nAction: FINISH\nSummary: completed",
                        ]
                    )

                async def respond(self, _prompt, _images):
                    return next(self.responses)

            clicks = []

            async def click_executor(action):
                clicks.append(action)
                return True, None

            source = Source()
            store = DocumentStore(tmp_path / "docs")
            explorer = PhysicalAppAgentExplorer(
                observation_source=source,
                model=Model(),
                click_executor=click_executor,
                document_store=store,
                run_dir=tmp_path / "run",
                max_rounds=3,
            )
            result = asyncio.run(explorer.run("打开设置"))

            self.assertEqual(result.status, "finished")
            self.assertEqual(result.documents_generated, 1)
            self.assertEqual(clicks[0]["action_type"], "click")
            self.assertEqual(source.observe_calls, [None, None])
            self.assertEqual(source.capture_calls, [11])
            document = store.load(element.uid)
            self.assertEqual(document["tap"], "Opens vehicle settings.")
            self.assertEqual(document["text"], "")
            self.assertTrue((tmp_path / "run" / "1_before_labeled.png").exists())
            self.assertTrue((tmp_path / "run" / "1_after.png").exists())
            self.assertTrue((tmp_path / "run" / "1_after_labeled.png").exists())
            self.assertTrue((tmp_path / "run" / "1.xml").exists())

    def test_task_executor_reads_frozen_docs_without_writing_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = np.zeros((200, 300, 3), dtype=np.uint8)
            element = VisualElement(1, "visual_settings", (30, 40, 100, 90), "text", "设置")

            class Source:
                def __init__(self):
                    self.calls = []

                async def observe(self, after_frame_seq=None):
                    self.calls.append(after_frame_seq)
                    return PhysicalObservation(image.copy(), [element], None, len(self.calls))

            class Model:
                def __init__(self):
                    self.prompts = []
                    self.responses = iter(
                        [
                            "Observation: settings\nThought: tap it\nAction: tap(1)\nSummary: opened settings",
                            "Observation: settings page\nThought: done\nAction: FINISH\nSummary: completed",
                        ]
                    )

                async def respond(self, prompt, _images):
                    self.prompts.append(prompt)
                    return next(self.responses)

            async def click(_action):
                return True, None

            store = DocumentStore(root / "docs")
            store.save_tap(element.uid, "Opens settings.")
            before = store.path_for(element.uid).read_text(encoding="utf-8")
            model = Model()
            executor = PhysicalAppAgentTaskExecutor(
                Source(), model, click, store, root / "run", max_rounds=3
            )
            result = asyncio.run(executor.run("打开设置"))

            self.assertEqual(result.status, "finished")
            self.assertEqual(result.actions_executed, 1)
            self.assertIn("Opens settings.", model.prompts[0])
            self.assertEqual(store.path_for(element.uid).read_text(encoding="utf-8"), before)

    def test_task_executor_rechecks_cancellation_before_physical_click(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = np.zeros((200, 300, 3), dtype=np.uint8)
            element = VisualElement(1, "visual_settings", (30, 40, 100, 90), "text", "设置")

            class Source:
                async def observe(self, after_frame_seq=None):
                    return PhysicalObservation(image.copy(), [element], None, 1)

            class Model:
                async def respond(self, _prompt, _images):
                    return "Observation: settings\nThought: tap it\nAction: tap(1)\nSummary: tap settings"

            checks = 0
            clicks = []

            async def cancelled():
                nonlocal checks
                checks += 1
                return checks >= 2

            async def click(action):
                clicks.append(action)
                return True, None

            executor = PhysicalAppAgentTaskExecutor(
                Source(),
                Model(),
                click,
                DocumentStore(root / "docs"),
                root / "run",
                max_rounds=2,
                cancel_check=cancelled,
            )
            result = asyncio.run(executor.run("打开设置"))

            self.assertEqual(result.status, "cancelled")
            self.assertEqual(result.actions_executed, 0)
            self.assertEqual(clicks, [])

    def test_task_executor_keeps_grid_as_click_localization_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = np.zeros((240, 240, 3), dtype=np.uint8)

            class Source:
                def __init__(self):
                    self.seq = 0

                async def observe(self, after_frame_seq=None):
                    self.seq += 1
                    return PhysicalObservation(image.copy(), [], None, self.seq)

            class Model:
                def __init__(self):
                    self.responses = iter(
                        [
                            "Observation: unlabeled icon\nThought: use grid\nAction: grid()\nSummary: requested grid",
                            'Observation: grid\nThought: tap target\nAction: tap(1, "center")\nSummary: tapped target',
                            "Observation: changed\nThought: done\nAction: FINISH\nSummary: completed",
                        ]
                    )

                async def respond(self, _prompt, _images):
                    return next(self.responses)

            clicks = []

            async def click(action):
                clicks.append(action)
                return True, None

            executor = PhysicalAppAgentTaskExecutor(
                Source(), Model(), click, DocumentStore(root / "docs"), root / "run", max_rounds=4
            )
            result = asyncio.run(executor.run("点击无标签图标"))

            self.assertEqual(result.status, "finished")
            self.assertEqual(len(clicks), 1)
            self.assertEqual(clicks[0]["action_type"], "click")
            self.assertEqual(clicks[0]["args"]["coordinate"], [250, 250])


if __name__ == "__main__":
    unittest.main()
