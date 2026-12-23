from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from .models import ParkOutDirection


DEFAULT_ASSET_DIR = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "UOG_manual"
    / "parking_assets"
)


@dataclass(frozen=True)
class ParkingVisionObservation:
    parking_page_score: float
    selected_direction: Optional[ParkOutDirection]
    direction_blue_ratios: dict[str, float]
    start_enabled: bool
    start_score: float
    completion: Optional[str]
    completion_scores: dict[str, float]
    completion_green_ratio: float
    operation_label_scores: dict[str, float]


class ParkingVision:
    """Fixed-layout detector using normalized BBoxes and local OpenCV only."""

    def __init__(self, asset_dir: Path | str = DEFAULT_ASSET_DIR):
        import os
        self.asset_dir = Path(os.getenv("PARKING_ASSET_DIR", str(asset_dir))) if asset_dir == DEFAULT_ASSET_DIR else Path(asset_dir)
        if not (self.asset_dir / "manifest.json").is_file():
            raise FileNotFoundError("Parking resources are not distributed. Supply PARKING_ASSET_DIR with your own validated manifest and templates; see docs/resources.md.")
        self.manifest = json.loads(
            (self.asset_dir / "manifest.json").read_text(encoding="utf-8")
        )
        self.regions: dict[str, list[int]] = self.manifest["regions"]
        self.thresholds: dict[str, Any] = self.manifest["thresholds"]
        self.templates = self._load_templates()

    @staticmethod
    def decode_image(frame: bytes | np.ndarray | Path | str) -> np.ndarray:
        if isinstance(frame, np.ndarray):
            image = frame
        elif isinstance(frame, (str, Path)):
            image = cv2.imread(str(frame), cv2.IMREAD_COLOR)
        else:
            image = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise ValueError("无法解码泊车画面")
        return image

    @staticmethod
    def normalized_box_to_pixels(
        box: list[int] | tuple[int, int, int, int], width: int, height: int
    ) -> tuple[int, int, int, int]:
        x1, y1, x2, y2 = box
        return (
            max(0, min(width, round(x1 * width / 1000))),
            max(0, min(height, round(y1 * height / 1000))),
            max(0, min(width, round(x2 * width / 1000))),
            max(0, min(height, round(y2 * height / 1000))),
        )

    def crop(self, image: np.ndarray, region_name: str) -> np.ndarray:
        height, width = image.shape[:2]
        x1, y1, x2, y2 = self.normalized_box_to_pixels(
            self.regions[region_name], width, height
        )
        if x2 <= x1 or y2 <= y1:
            raise ValueError(f"非法泊车BBox: {region_name}={self.regions[region_name]}")
        return image[y1:y2, x1:x2]

    def region_center(self, region_name: str) -> tuple[int, int]:
        x1, y1, x2, y2 = self.regions[region_name]
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def parking_space_panel(self, frame: bytes | np.ndarray) -> np.ndarray:
        return self.crop(self.decode_image(frame), "parking_space_panel")

    def analyze(self, frame: bytes | np.ndarray | Path | str) -> ParkingVisionObservation:
        image = self.decode_image(frame)
        direction_ratios = {
            "left": self._color_ratio(self.crop(image, "park_out_left"), "blue"),
            "forward": self._color_ratio(self.crop(image, "park_out_straight"), "blue"),
            "right": self._color_ratio(self.crop(image, "park_out_right"), "blue"),
        }
        best_direction, best_ratio = max(direction_ratios.items(), key=lambda item: item[1])
        second_ratio = sorted(direction_ratios.values(), reverse=True)[1]
        selected_direction = (
            ParkOutDirection(best_direction)
            if best_ratio - second_ratio
            >= float(self.thresholds["selected_direction_margin"])
            else None
        )

        start_crop = self.crop(image, "park_out_start")
        start_score = self._best_template_score(
            start_crop, self.templates["start_enabled"]
        )

        completion_crop = self.crop(image, "completion_status")
        green_ratio = self._color_ratio(completion_crop, "green")
        completion_scores = {
            "park_in": self._best_template_score(
                completion_crop, self.templates["park_in_completed"]
            ),
            "park_out": self._best_template_score(
                completion_crop, self.templates["park_out_completed"]
            ),
        }
        completion = None
        best_completion, best_score = max(completion_scores.items(), key=lambda item: item[1])
        if (
            green_ratio >= float(self.thresholds["completion_green_ratio"])
            and best_score >= float(self.thresholds["completion_template_score"])
        ):
            completion = best_completion

        anchor_crop = self.crop(image, "mode_tabs")
        page_score = self._best_template_score(
            anchor_crop, self.templates["parking_mode_tabs"]
        )
        operation_glyph_crop = self.crop(image, "start_button_operation_glyph")
        operation_label_scores = {
            "park_in": self._best_template_score(
                operation_glyph_crop, self.templates["park_in_operation_glyph"]
            ),
            "park_out": self._best_template_score(
                operation_glyph_crop, self.templates["park_out_operation_glyph"]
            ),
        }
        return ParkingVisionObservation(
            parking_page_score=page_score,
            selected_direction=selected_direction,
            direction_blue_ratios=direction_ratios,
            start_enabled=start_score
            >= float(self.thresholds["start_enabled_template_score"]),
            start_score=start_score,
            completion=completion,
            completion_scores=completion_scores,
            completion_green_ratio=green_ratio,
            operation_label_scores=operation_label_scores,
        )

    def observation_matches_operation(
        self, observation: ParkingVisionObservation, operation: str
    ) -> bool:
        return self.current_operation(observation) == operation

    def current_operation(
        self, observation: ParkingVisionObservation
    ) -> Optional[str]:
        """Return the parking mode from the start button's final 入/出 glyph."""
        ranked = sorted(
            observation.operation_label_scores.items(),
            key=lambda item: item[1],
            reverse=True,
        )
        (operation, best_score), (_, second_score) = ranked
        if best_score < float(self.thresholds["operation_glyph_template_score"]):
            return None
        if best_score - second_score < float(
            self.thresholds["operation_glyph_margin"]
        ):
            return None
        return operation

    def completion_matches(self, frame: bytes | np.ndarray, operation: str) -> bool:
        return self.analyze(frame).completion == operation

    def _load_templates(self) -> dict[str, list[np.ndarray]]:
        names = {
            "parking_mode_tabs": [
                "parking_mode_tabs.jpg",
                "parking_mode_tabs_new_park_in.jpg",
                "parking_mode_tabs_new_park_out_left.jpg",
                "parking_mode_tabs_new_park_out_forward.jpg",
                "parking_mode_tabs_new_park_out_right.jpg",
            ],
            "park_in_completed": [
                "park_in_completed.jpg",
                "park_in_completed_new.jpg",
            ],
            "park_out_completed": [
                "park_out_completed.jpg",
                "park_out_completed_new.jpg",
            ],
            "start_enabled": [
                "start_enabled.jpg",
                "start_enabled_new_park_in.jpg",
                "start_enabled_new_park_out_left.jpg",
                "start_enabled_new_park_out_forward.jpg",
                "start_enabled_new_park_out_right.jpg",
            ],
            "park_in_operation_glyph": [
                "park_in_operation_glyph.jpg",
                "park_in_operation_glyph_new.jpg",
            ],
            "park_out_operation_glyph": [
                "park_out_operation_glyph.jpg",
                "park_out_operation_glyph_new_left.jpg",
                "park_out_operation_glyph_new_forward.jpg",
                "park_out_operation_glyph_new_right.jpg",
            ],
        }
        templates: dict[str, list[np.ndarray]] = {}
        for key, filenames in names.items():
            templates[key] = []
            for name in filenames:
                template = cv2.imread(
                    str(self.asset_dir / "templates" / name), cv2.IMREAD_COLOR
                )
                if template is None:
                    raise FileNotFoundError(f"缺少泊车模板: {name}")
                templates[key].append(template)
        return templates

    def _color_ratio(self, crop: np.ndarray, color: str) -> float:
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        lower = np.asarray(self.thresholds[f"{color}_hsv_lower"], dtype=np.uint8)
        upper = np.asarray(self.thresholds[f"{color}_hsv_upper"], dtype=np.uint8)
        mask = cv2.inRange(hsv, lower, upper)
        return float(np.count_nonzero(mask)) / float(mask.size)

    @staticmethod
    def _template_score(crop: np.ndarray, template: np.ndarray) -> float:
        resized = cv2.resize(crop, (template.shape[1], template.shape[0]))
        crop_gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
        template_gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        score = cv2.matchTemplate(
            crop_gray, template_gray, cv2.TM_CCOEFF_NORMED
        )[0, 0]
        return float(score) if np.isfinite(score) else 0.0

    @classmethod
    def _best_template_score(
        cls, crop: np.ndarray, templates: list[np.ndarray]
    ) -> float:
        if not templates:
            return 0.0
        return max(cls._template_score(crop, template) for template in templates)
