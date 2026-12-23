"""UI-TARS prompt 格式消融实验批量 benchmark。

用法：
    # Run from the repository root
    python cockpitagent/backend/scripts/benchmark_prompt_ablation.py \
        --dataset backend/scripts/dataset_for_benchmark/task.json \
        --conditions quantized,quantized_box,quantized_official,2b \
        --resize-ratio 1.0 \
        --output-dir outputs/simulate

数据集格式（task.json）：
    {
      "tasks": [
        {
          "id": 1,
          "prompt": "点击3D",
          "image_url": "/any/path/APA.jpg",
          "tabel_bbox": [340, 88, 374, 123]
        }
      ]
    }

image_url 只使用 basename 与数据集目录下的 .jpg 匹配。
tabel_bbox 为 [x1, y1, x2, y2] 像素坐标，ground truth 取中心点。
"""
import argparse
import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

# 把项目根目录加入路径，以便导入 backend 和 simulate 模块
# 注意：需要加入项目根目录（而非 backend/ 或 simulate/ 本身），
# 这样 Python 才能找到 backend.* 和 simulate.* 这两个包。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cv2
import numpy as np

from simulate.config import SimulateConfig
from simulate.engine.frame_processor import FrameProcessor
from simulate.engine.output_saver import OutputSaver
from simulate.engine.simulator import SimulatorEngine

logger = logging.getLogger(__name__)

DEFAULT_CONDITIONS = ["quantized", "quantized_box", "quantized_official", "2b"]
DEFAULT_CLICK_SUCCESS_THRESHOLD = 0.05  # 归一化坐标距离阈值（5% 屏幕尺寸）


@dataclass
class BenchmarkCase:
    id: int
    image_path: Path
    instruction: str
    ground_truth: dict


def _resolve_image_path(dataset_dir: Path, image_url: str) -> Optional[Path]:
    """通过 basename 在数据集目录下查找对应图片。"""
    basename = Path(image_url).name
    # 尝试完全匹配 basename，或 basename + .jpg
    candidates = [
        dataset_dir / basename,
        dataset_dir / (basename + ".jpg"),
        dataset_dir / (basename + ".png"),
        dataset_dir / (basename + ".jpeg"),
    ]
    for cand in candidates:
        if cand.exists():
            return cand
    # 忽略大小写再试一次
    for ext in (".jpg", ".png", ".jpeg"):
        stem = Path(basename).stem
        for f in dataset_dir.iterdir():
            if f.is_file() and f.stem.lower() == stem.lower() and f.suffix.lower() == ext:
                return f
    return None


def _bbox_center(bbox: list) -> tuple[float, float]:
    """从 [x1, y1, x2, y2] 计算中心点。"""
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def _load_dataset(dataset_path: str) -> tuple[Path, list[BenchmarkCase]]:
    """加载 benchmark 数据集。

    dataset_path 可以是 task.json 文件，也可以是包含 task.json 的目录。
    """
    path = Path(dataset_path)
    if path.is_dir():
        dataset_dir = path
        task_file = dataset_dir / "task.json"
    else:
        dataset_dir = path.parent
        task_file = path

    if not task_file.exists():
        raise FileNotFoundError(f"找不到 task 文件: {task_file}")

    with open(task_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    tasks = data.get("tasks", [])
    cases = []
    for task in tasks:
        image_url = task.get("image_url", "")
        image_path = _resolve_image_path(dataset_dir, image_url)
        if image_path is None:
            logger.warning("跳过用例 %s：找不到图片 %s", task.get("id"), image_url)
            continue

        bbox = task.get("tabel_bbox") or task.get("bbox")
        if not bbox or len(bbox) != 4:
            logger.warning("跳过用例 %s：缺少有效 bbox", task.get("id"))
            continue

        gt_center = _bbox_center(bbox)
        # 读取图片尺寸，把 GT 中心点归一化到 [0,1]
        img = cv2.imread(str(image_path))
        if img is None:
            logger.warning("跳过用例 %s：无法读取图片 %s", task.get("id"), image_path)
            continue
        h, w = img.shape[:2]
        gt_norm = [gt_center[0] / w, gt_center[1] / h]

        cases.append(
            BenchmarkCase(
                id=task.get("id", 0),
                image_path=image_path,
                instruction=task.get("prompt", ""),
                ground_truth={
                    "action_type": "click",
                    "coordinate": gt_norm,
                    "bbox": bbox,
                    "image_size": [w, h],
                },
            )
        )

    logger.info("已加载 %d 条有效用例（共 %d 条）", len(cases), len(tasks))
    return dataset_dir, cases


def _normalize_coordinate(coord: list) -> Optional[tuple[float, float]]:
    """把 0-1000 项目坐标或像素坐标归一化到 [0,1]。"""
    if not coord or len(coord) != 2:
        return None
    x, y = coord
    # 如果值 > 1，假设是 0-1000 项目坐标
    if x > 1 or y > 1:
        return (x / 1000.0, y / 1000.0)
    return (float(x), float(y))


def _compute_distance(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """计算归一化欧氏距离。"""
    return float(((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2) ** 0.5)


def evaluate_step(result: dict, ground_truth: dict, threshold: float = DEFAULT_CLICK_SUCCESS_THRESHOLD) -> dict:
    """评估单条（用例 × 条件）结果。"""
    action = result.get("action", {}) or {}
    args = action.get("args", {}) or {}
    pred_type = action.get("action_type")
    gt_type = ground_truth.get("action_type")

    pred_coord = _normalize_coordinate(args.get("coordinate"))
    gt_coord = tuple(ground_truth.get("coordinate", [0.0, 0.0]))

    distance: Optional[float] = None
    click_success = False
    if pred_type == "click" and gt_type == "click" and pred_coord is not None:
        distance = _compute_distance(pred_coord, gt_coord)
        click_success = distance < threshold

    type_match = pred_type == gt_type

    termination_correct: Optional[bool] = None
    if gt_type == "terminate" and pred_type == "terminate":
        termination_correct = args.get("status") == ground_truth.get("status")

    if gt_type == "click":
        overall = click_success
    elif gt_type == "terminate":
        overall = termination_correct or False
    else:
        overall = type_match

    return {
        "ground_truth_action_type": gt_type,
        "predicted_action_type": pred_type,
        "ground_truth_coordinate": gt_coord,
        "predicted_coordinate": pred_coord,
        "click_distance": distance,
        "click_success": click_success,
        "action_type_match": type_match,
        "termination_correct": termination_correct,
        "overall_success": overall,
        "latency_ms": result.get("timing", {}).get("total_step_ms"),
        "raw_response": result.get("raw_response", ""),
        "error": result.get("error"),
    }


def summarize_condition(rows: list[dict]) -> dict:
    """聚合某个条件下的指标。"""
    total = len(rows)
    if total == 0:
        return {"total": 0}

    click_rows = [
        r for r in rows
        if r.get("ground_truth_action_type") == "click" and r.get("predicted_action_type") == "click"
    ]
    distances = [r["click_distance"] for r in click_rows if r.get("click_distance") is not None]
    successes = [r["click_success"] for r in click_rows if r.get("click_success") is not None]
    type_matches = [r["action_type_match"] for r in rows if r.get("action_type_match") is not None]
    term_rows = [r for r in rows if r.get("ground_truth_action_type") == "terminate"]
    term_correct = [r["termination_correct"] for r in term_rows if r.get("termination_correct") is not None]
    latencies = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]

    return {
        "total": total,
        "click_count": len(click_rows),
        "mean_click_distance": round(sum(distances) / len(distances), 4) if distances else None,
        "median_click_distance": round(float(np.median(distances)), 4) if distances else None,
        "click_success_rate": round(sum(successes) / len(successes), 4) if successes else None,
        "action_type_accuracy": round(sum(type_matches) / len(type_matches), 4) if type_matches else None,
        "termination_accuracy": round(sum(term_correct) / len(term_correct), 4) if term_correct else None,
        "overall_success_rate": round(sum(r["overall_success"] for r in rows) / total, 4),
        "mean_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
    }


async def run_benchmark(
    dataset_path: str,
    output_dir: str,
    conditions: Optional[list[str]] = None,
    device_id: str = "default",
    enable_safety: bool = False,
    task_type: str = "atomic",
    enable_roi: bool = False,
    resize_ratio: float = 1.0,
    click_threshold: float = DEFAULT_CLICK_SUCCESS_THRESHOLD,
) -> dict:
    """运行完整 benchmark。"""
    conditions = conditions or DEFAULT_CONDITIONS
    dataset_dir, cases = _load_dataset(dataset_path)

    engine = SimulatorEngine()
    processor = FrameProcessor()
    saver = OutputSaver(output_dir)

    session_dir = saver.create_session_dir("prompt_ablation")
    results_path = Path(session_dir) / "results.jsonl"

    per_condition: dict[str, list[dict]] = {c: [] for c in conditions}

    with open(results_path, "w", encoding="utf-8") as f:
        for case_idx, case in enumerate(cases):
            image_bytes = case.image_path.read_bytes()
            roi_bytes, _ = await processor.process(image_bytes, enable_roi=enable_roi)

            for condition in conditions:
                t0 = time.perf_counter()
                logger.info("运行用例 %s [%s]", case.id, condition)
                try:
                    result = await engine.run_single_step(
                        roi_bytes,
                        case.instruction,
                        device_id=device_id,
                        enable_safety=enable_safety,
                        task_type=task_type,
                        model_size=condition,
                        enable_context=False,
                        enable_pse=False,
                        enable_local_context=False,
                        resize_ratio=resize_ratio,
                    )
                except Exception as e:
                    logger.exception("条件 %s 用例 %s 失败", condition, case.id)
                    result = {
                        "action": {"action_type": "error", "args": {}},
                        "raw_response": "",
                        "timing": {"total_step_ms": (time.perf_counter() - t0) * 1000},
                        "error": str(e),
                    }

                metrics = evaluate_step(result, case.ground_truth, threshold=click_threshold)
                row = {
                    "condition": condition,
                    "case_id": case.id,
                    "instruction": case.instruction,
                    "image_path": str(case.image_path),
                    "ground_truth": case.ground_truth,
                    **metrics,
                }
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                f.flush()
                per_condition[condition].append(row)

    summaries = {}
    for condition, rows in per_condition.items():
        summaries[condition] = summarize_condition(rows)
        summary_path = Path(session_dir) / f"summary_{condition}.json"
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summaries[condition], f, ensure_ascii=False, indent=2)

    overall = {
        "output_dir": session_dir,
        "dataset_path": str(dataset_path),
        "dataset_dir": str(dataset_dir),
        "conditions": summaries,
        "total_cases": len(cases),
        "click_success_threshold": click_threshold,
        "resize_ratio": resize_ratio,
        "enable_roi": enable_roi,
    }
    overall_path = Path(session_dir) / "overall_summary.json"
    with open(overall_path, "w", encoding="utf-8") as f:
        json.dump(overall, f, ensure_ascii=False, indent=2, default=str)

    saver.save_session_summary(session_dir, overall)
    return overall


def main():
    parser = argparse.ArgumentParser(
        description="UI-TARS prompt 格式消融实验 benchmark",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--dataset",
        required=True,
        help="数据集 task.json 路径，或包含 task.json 的目录",
    )
    parser.add_argument(
        "--output-dir",
        default=SimulateConfig.OUTPUT_DIR,
        help="输出目录",
    )
    parser.add_argument(
        "--conditions",
        default=",".join(DEFAULT_CONDITIONS),
        help="逗号分隔的实验条件，默认: " + ",".join(DEFAULT_CONDITIONS),
    )
    parser.add_argument("--device-id", default="default", help="设备 ID")
    parser.add_argument("--enable-roi", action="store_true", help="启用 ROI 裁剪")
    parser.add_argument(
        "--resize-ratio",
        type=float,
        default=1.0,
        help="帧压缩比例: 1.0=原图, 0.75=中等, 0.5=激进 (默认: 1.0)",
    )
    parser.add_argument(
        "--click-threshold",
        type=float,
        default=DEFAULT_CLICK_SUCCESS_THRESHOLD,
        help="点击成功阈值（归一化坐标距离，默认 0.05）",
    )
    parser.add_argument(
        "--enable-safety",
        action="store_true",
        help="启用 Safety Gate（默认关闭）",
    )
    args = parser.parse_args()

    conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    overall = asyncio.run(
        run_benchmark(
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            conditions=conditions,
            device_id=args.device_id,
            enable_safety=args.enable_safety,
            enable_roi=args.enable_roi,
            resize_ratio=args.resize_ratio,
            click_threshold=args.click_threshold,
        )
    )

    print(json.dumps(overall, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
