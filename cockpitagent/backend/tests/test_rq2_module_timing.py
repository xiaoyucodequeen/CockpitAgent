import json
import sys
import tempfile
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from utils.benchmark_catalog import (
    benchmark_instruction_matches,
    find_benchmark_tasks,
    get_benchmark_task,
    resolve_benchmark_task,
)
from utils.task_timing import TaskRunTiming


class TaskRunTimingTests(unittest.TestCase):
    def make_timer(self, output_dir: Path) -> TaskRunTiming:
        timer = TaskRunTiming(
            method="full",
            configuration={"baseline": "B4"},
            task_id="T01",
            output_dir=output_dir,
            enabled=True,
        )
        timer.bind("session-1", "打开空调开关")
        return timer

    def test_repeated_modules_keep_individual_spans_and_step_totals(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            timer = self.make_timer(Path(temp_dir))
            timer.record_module("pse_estimate", 10.0, step_number=1)
            timer.record_module("pse_estimate", 12.5, step_number=1)
            result = timer.finalize("success", "done")

            pse_spans = [
                span for span in result["module_spans"]
                if span["module_name"] == "pse_estimate"
            ]
            self.assertEqual([1, 2], [span["call_index"] for span in pse_spans])
            self.assertEqual(
                22.5,
                result["steps"][0]["module_times_inclusive_ms"]["pse_estimate"],
            )

    def test_parent_child_model_spans_do_not_double_count_coverage(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            timer = self.make_timer(Path(temp_dir))
            parent = timer.record_module(
                "model_predict", 100.0, step_number=1, start_elapsed_ms=0.0
            )
            timer.record_module(
                "worker_api_call",
                80.0,
                step_number=1,
                parent_span_id=parent,
                parent_module="model_predict",
                start_elapsed_ms=10.0,
            )
            result = timer.finalize("success", "done")
            self.assertLess(result["run"]["covered_top_level_ms"], 150.0)
            self.assertEqual(100.0, result["run"]["module_times_inclusive_ms"]["model_predict"])
            self.assertEqual(80.0, result["run"]["module_times_inclusive_ms"]["worker_api_call"])

    def test_finalize_writes_three_analysis_files_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            timer = self.make_timer(output)
            timer.record_module("physical_action", 5.0, step_number=1)
            timer.count_action("click", 1)
            timer.finalize("failure", "timeout", run_outcome="timeout")
            self.assertIsNone(timer.finalize("success", "done"))

            for name in ("runs.jsonl", "steps.jsonl", "module_spans.jsonl"):
                rows = [json.loads(line) for line in (output / name).read_text(encoding="utf-8").splitlines()]
                self.assertEqual(1, len(rows), name)
            run = json.loads((output / "runs.jsonl").read_text(encoding="utf-8"))
            self.assertEqual("timeout", run["run_outcome"])
            self.assertEqual(1, run["physical_action_count"])

    def test_finalize_can_wait_for_explicit_persistence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            timer = self.make_timer(output)
            timer.record_module("pse_estimate", 12.0, step_number=1)

            result = timer.finalize("success", "done", persist=False)
            self.assertEqual("success", result["run"]["run_outcome"])
            for name in ("runs.jsonl", "steps.jsonl", "module_spans.jsonl"):
                self.assertFalse((output / name).exists(), name)

            self.assertTrue(timer.persist_finalized())
            self.assertFalse(timer.persist_finalized())
            for name in ("runs.jsonl", "steps.jsonl", "module_spans.jsonl"):
                rows = [
                    json.loads(line)
                    for line in (output / name).read_text(encoding="utf-8").splitlines()
                ]
                self.assertEqual(1, len(rows), name)

    def test_ingest_uitars_step_preserves_model_parent_child(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            timer = self.make_timer(Path(temp_dir))
            timer.ingest_uitars_steps([
                {
                    "step_number": 1,
                    "step_total_ms": 150.0,
                    "elapsed_from_task_start_ms": 200.0,
                    "pse_estimate_ms": 20.0,
                    "model_predict_ms": 100.0,
                    "worker_api_call_ms": 80.0,
                    "physical_action_ms": 20.0,
                    "action_type": "click",
                }
            ])
            result = timer.finalize("success", "done")
            api_span = next(
                span for span in result["module_spans"]
                if span["module_name"] == "worker_api_call"
            )
            self.assertEqual("model_predict", api_span["parent_module"])
            self.assertIsNotNone(api_span["parent_span_id"])
            self.assertEqual(1, result["run"]["pse_call_count"])
            self.assertEqual(1, result["run"]["model_call_count"])

    def test_ingest_preserves_explicit_parking_actions_and_step_timestamps(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            timer = self.make_timer(Path(temp_dir))
            timer.record_module("physical_action", 5.0, step_number=1)
            timer.count_action("click", 1)
            timer.record_module("parking_space_model", 8.0, step_number=1)
            timer.count_model_call("parking_space_selector", 1)
            timer.ingest_uitars_steps([
                {
                    "step_number": 1,
                    "step_total_ms": 20.0,
                    "elapsed_from_task_start_ms": 30.0,
                    "action_type": "parking_assist",
                }
            ])
            result = timer.finalize("success", "done", persist=False)

            self.assertEqual(1, result["run"]["physical_action_count"])
            self.assertEqual({"click": 1}, result["run"]["action_counts"])
            self.assertEqual(1, result["run"]["model_call_count"])
            self.assertEqual(
                {"parking_space_selector": 1},
                result["run"]["model_call_counts"],
            )
            step = result["steps"][0]
            self.assertEqual(10.0, step["step_start_elapsed_ms"])
            self.assertEqual(30.0, step["step_end_elapsed_ms"])
            self.assertNotEqual(
                step["step_start_timestamp"], step["step_end_timestamp"]
            )
            self.assertEqual(1, step["model_call_count"])
            self.assertEqual(1, step["physical_action_count"])
            self.assertEqual({"click": 1}, step["action_counts"])


class BenchmarkCatalogTests(unittest.TestCase):
    def test_catalog_has_complete_stable_task_ids(self):
        from utils.benchmark_catalog import load_benchmark_tasks

        tasks = load_benchmark_tasks()
        self.assertEqual(40, len(tasks))
        self.assertEqual(
            [f"T{number:02d}" for number in range(1, 41)],
            [task["task_id"] for task in tasks],
        )

    def test_exact_normalized_instruction_maps_to_stable_task_id(self):
        task = resolve_benchmark_task("  在页内打开空调开关。 ")
        self.assertIsNotNone(task)
        self.assertEqual("T01", task["task_id"])

    def test_partial_instruction_is_not_guessed(self):
        self.assertIsNone(resolve_benchmark_task("打开空调"))

    def test_task_can_be_loaded_by_id(self):
        self.assertEqual("在页内打开空调开关", get_benchmark_task("t01")["instruction"])
        self.assertIsNone(get_benchmark_task("T99"))

    def test_duplicate_instruction_requires_explicit_task_id(self):
        matches = find_benchmark_tasks(" 自动泊入。 ")
        self.assertEqual(["T39", "T40"], [task["task_id"] for task in matches])
        self.assertIsNone(resolve_benchmark_task("自动泊入"))
        self.assertTrue(
            benchmark_instruction_matches(get_benchmark_task("T40"), "自动泊入。")
        )

    def test_parking_tasks_have_no_regular_task_type(self):
        for number in range(36, 41):
            self.assertIsNone(get_benchmark_task(f"T{number}")["task_type"])


if __name__ == "__main__":
    unittest.main()
