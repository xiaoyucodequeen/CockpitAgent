"""Save manually confirmed simulator results for distillation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from threading import Lock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST_PATH = (
    PROJECT_ROOT / "backend" / "scripts" / "UOG_manual" / "uog_manifest_20260703.json"
)
DEFAULT_DATA_PATH = PROJECT_ROOT / "backend" / "scripts" / "distillation" / "data.jsonl"
DEFAULT_DONE_DATA_PATH = (
    PROJECT_ROOT / "backend" / "scripts" / "distillation" / "done_data.jsonl"
)


class DistillationDataSaver:
    """Resolve a library image through the UOG manifest and append one JSONL row."""

    def __init__(
        self,
        manifest_path: Path = DEFAULT_MANIFEST_PATH,
        data_path: Path = DEFAULT_DATA_PATH,
        done_data_path: Path = DEFAULT_DONE_DATA_PATH,
        project_root: Path = PROJECT_ROOT,
    ) -> None:
        self.manifest_path = Path(manifest_path)
        self.data_path = Path(data_path)
        self.done_data_path = Path(done_data_path)
        self.project_root = Path(project_root)
        self._write_lock = Lock()
        self._images = self._load_images()

    def _load_images(self) -> dict[str, tuple[str, str]]:
        with self.manifest_path.open("r", encoding="utf-8") as f:
            manifest = json.load(f)

        images: dict[str, tuple[str, str]] = {}
        manifest_dir = self.manifest_path.parent
        for page in manifest.get("pages", []):
            page_id = str(page.get("page_id", "")).strip()
            image = str(page.get("image", "")).strip()
            if not page_id or not image:
                continue

            absolute_image = (manifest_dir / image).resolve()
            try:
                relative_image = absolute_image.relative_to(self.project_root.resolve())
            except ValueError:
                continue
            image_file = Path(image)
            images[image_file.name.lower()] = (image_file.stem, relative_image.as_posix())
        return images

    @staticmethod
    def _validate_coordinate(coordinate: list[float]) -> list[int | float]:
        if not isinstance(coordinate, list) or len(coordinate) != 2:
            raise ValueError("coordinate 必须是包含两个数值的数组")

        normalized: list[int | float] = []
        for value in coordinate:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("coordinate 必须是包含两个数值的数组")
            numeric = float(value)
            if not math.isfinite(numeric) or not 0 <= numeric <= 1000:
                raise ValueError("coordinate 必须位于 0 到 1000 之间")
            normalized.append(int(numeric) if numeric.is_integer() else numeric)
        return normalized

    @staticmethod
    def _validate_bbox(bbox: list[float]) -> list[int | float]:
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise ValueError("bbox 必须是包含四个数值的数组")

        normalized: list[int | float] = []
        for value in bbox:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("bbox 必须是包含四个数值的数组")
            numeric = float(value)
            if not math.isfinite(numeric) or not 0 <= numeric <= 1000:
                raise ValueError("bbox 必须位于 0 到 1000 之间")
            normalized.append(int(numeric) if numeric.is_integer() else numeric)

        x1, y1, x2, y2 = normalized
        if x1 >= x2 or y1 >= y2:
            raise ValueError("bbox 必须满足 x1 < x2 且 y1 < y2")
        return normalized

    def save(
        self,
        image_filename: str,
        task: str,
        coordinate: list[float],
        bbox: list[float],
    ) -> dict:
        filename = Path(image_filename or "").name.lower()
        resolved = self._images.get(filename)
        if resolved is None:
            raise ValueError(f"图片不在蒸馏图库 manifest 中: {image_filename}")

        clean_task = (task or "").strip()
        if not clean_task:
            raise ValueError("task 不能为空")

        clean_coordinate = self._validate_coordinate(coordinate)
        clean_bbox = self._validate_bbox(bbox)
        x, y = clean_coordinate
        x1, y1, x2, y2 = clean_bbox
        if not (x1 <= x <= x2 and y1 <= y <= y2):
            raise ValueError("coordinate 不在 bbox 内")

        image_id, image_path = resolved
        record = {
            "image_path": image_path,
            "image_id": image_id,
            "task": clean_task,
            "bbox": clean_bbox,
            "coordinate": clean_coordinate,
        }

        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            with self.data_path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        return record

    def save_done(self, image_filename: str, task: str) -> dict:
        """Append one teacher-produced, human-confirmed ``agent.done()`` label."""
        filename = Path(image_filename or "").name.lower()
        resolved = self._images.get(filename)
        if resolved is None:
            raise ValueError(f"图片不在蒸馏图库 manifest 中: {image_filename}")

        clean_task = (task or "").strip()
        if not clean_task:
            raise ValueError("task 不能为空")

        image_id, image_path = resolved
        record = {
            "image_path": image_path,
            "image_id": image_id,
            "task": clean_task,
            "action": "done",
            "bbox": None,
            "coordinate": None,
        }

        self.done_data_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            if self.done_data_path.exists():
                with self.done_data_path.open("r", encoding="utf-8") as f:
                    for existing_line in f:
                        existing_line = existing_line.strip()
                        if not existing_line:
                            continue
                        try:
                            existing = json.loads(existing_line)
                        except json.JSONDecodeError:
                            continue
                        if (
                            existing.get("image_path") == image_path
                            and str(existing.get("task", "")).strip() == clean_task
                            and existing.get("action") == "done"
                        ):
                            raise ValueError("相同图片和任务的 done 数据已存在")

            with self.done_data_path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
                f.flush()
        return record
