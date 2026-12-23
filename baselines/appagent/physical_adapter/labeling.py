"""Draw AppAgent-style numeric tags without adding upstream pyshine."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from .elements import VisualElement


def draw_numbered_elements(
    image: np.ndarray,
    elements: Iterable[VisualElement],
    output_path: str | Path | None = None,
) -> np.ndarray:
    labelled = image.copy()
    for element in elements:
        x1, y1, x2, y2 = element.bbox
        cx, cy = element.center
        cv2.rectangle(labelled, (x1, y1), (x2, y2), (0, 0, 255), 2)
        text = str(element.display_index)
        (tw, th), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        radius = max(11, (max(tw, th) + baseline) // 2 + 4)
        cv2.circle(labelled, (cx, cy), radius, (255, 255, 255), -1)
        cv2.circle(labelled, (cx, cy), radius, (0, 0, 255), 2)
        cv2.putText(
            labelled,
            text,
            (cx - tw // 2, cy + th // 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 0, 0),
            2,
            cv2.LINE_AA,
        )
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(path), labelled):
            raise OSError(f"failed to write labelled image to {path}")
    return labelled


def draw_appagent_grid(image: np.ndarray) -> tuple[np.ndarray, int, int]:
    """Draw the same 120--180 px cell grid policy used by upstream AppAgent."""

    def unit_length(size: int) -> int:
        return next((candidate for candidate in range(120, 181) if size % candidate == 0), 120)

    labelled = image.copy()
    height, width = labelled.shape[:2]
    unit_h, unit_w = unit_length(height), unit_length(width)
    rows, cols = max(1, height // unit_h), max(1, width // unit_w)
    color = (255, 116, 113)
    thickness = max(1, unit_w // 50)
    for row in range(rows):
        for col in range(cols):
            label = row * cols + col + 1
            left, top = col * unit_w, row * unit_h
            right = width if col == cols - 1 else (col + 1) * unit_w
            bottom = height if row == rows - 1 else (row + 1) * unit_h
            cv2.rectangle(labelled, (left, top), (right, bottom), color, max(1, thickness // 2))
            cv2.putText(
                labelled,
                str(label),
                (left + max(4, int(unit_w * 0.05)), top + max(16, int(unit_h * 0.3))),
                cv2.FONT_HERSHEY_SIMPLEX,
                max(0.45, 0.006 * unit_w),
                color,
                thickness,
                cv2.LINE_AA,
            )
    return labelled, rows, cols
