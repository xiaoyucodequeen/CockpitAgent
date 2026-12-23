"""Build derived automatic-parking template crops from the asset manifest.

The source ROI screenshots are never modified. Region coordinates use the
same normalized 0-1000 convention as the UI action pipeline.
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image


ASSET_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = ASSET_DIR / "manifest.json"
OUTPUT_DIR = ASSET_DIR / "templates"


def normalized_box_to_pixels(box: list[int], width: int, height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    return (
        round(x1 * width / 1000),
        round(y1 * height / 1000),
        round(x2 * width / 1000),
        round(y2 * height / 1000),
    )


def crop(source: Path, normalized_box: list[int], output: Path) -> None:
    with Image.open(source) as image:
        pixel_box = normalized_box_to_pixels(normalized_box, *image.size)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.crop(pixel_box).save(output, quality=95)


def main() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    source_dir = (ASSET_DIR / manifest["source_directory"]).resolve()
    by_label = {item["label"]: item["file"] for item in manifest["images"]}
    regions = manifest["regions"]

    jobs = [
        (
            by_label["park_in_completed"],
            regions["completion_status"],
            "park_in_completed.jpg",
        ),
        (
            by_label["park_out_completed"],
            regions["completion_status"],
            "park_out_completed.jpg",
        ),
        (
            by_label["park_in_space_selection"],
            regions["selected_p_example"],
            "selected_p_example.jpg",
        ),
        (
            by_label["park_out_ready_left_selected"],
            regions["mode_tabs"],
            "parking_mode_tabs.jpg",
        ),
        (
            by_label["park_out_ready_left_selected"],
            regions["park_out_left"],
            "park_out_left_selected.jpg",
        ),
        (
            by_label["park_out_ready_right_selected"],
            regions["park_out_right"],
            "park_out_right_selected.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected"],
            regions["park_out_straight"],
            "park_out_forward_selected.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected"],
            regions["park_out_start"],
            "start_enabled.jpg",
        ),
        (
            by_label["park_in_space_selection"],
            regions["start_button_operation_glyph"],
            "park_in_operation_glyph.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected"],
            regions["start_button_operation_glyph"],
            "park_out_operation_glyph.jpg",
        ),
        (
            by_label["park_in_space_selection_new"],
            regions["mode_tabs"],
            "parking_mode_tabs_new_park_in.jpg",
        ),
        (
            by_label["park_out_ready_left_selected_new"],
            regions["mode_tabs"],
            "parking_mode_tabs_new_park_out_left.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected_new"],
            regions["mode_tabs"],
            "parking_mode_tabs_new_park_out_forward.jpg",
        ),
        (
            by_label["park_out_ready_right_selected_new"],
            regions["mode_tabs"],
            "parking_mode_tabs_new_park_out_right.jpg",
        ),
        (
            by_label["park_in_completed_new"],
            regions["completion_status"],
            "park_in_completed_new.jpg",
        ),
        (
            by_label["park_out_completed_new"],
            regions["completion_status"],
            "park_out_completed_new.jpg",
        ),
        (
            by_label["park_in_space_selection_new"],
            regions["park_in_start"],
            "start_enabled_new_park_in.jpg",
        ),
        (
            by_label["park_out_ready_left_selected_new"],
            regions["park_out_start"],
            "start_enabled_new_park_out_left.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected_new"],
            regions["park_out_start"],
            "start_enabled_new_park_out_forward.jpg",
        ),
        (
            by_label["park_out_ready_right_selected_new"],
            regions["park_out_start"],
            "start_enabled_new_park_out_right.jpg",
        ),
        (
            by_label["park_in_space_selection_new"],
            regions["start_button_operation_glyph"],
            "park_in_operation_glyph_new.jpg",
        ),
        (
            by_label["park_out_ready_left_selected_new"],
            regions["start_button_operation_glyph"],
            "park_out_operation_glyph_new_left.jpg",
        ),
        (
            by_label["park_out_ready_forward_selected_new"],
            regions["start_button_operation_glyph"],
            "park_out_operation_glyph_new_forward.jpg",
        ),
        (
            by_label["park_out_ready_right_selected_new"],
            regions["start_button_operation_glyph"],
            "park_out_operation_glyph_new_right.jpg",
        ),
    ]

    for source_name, box, output_name in jobs:
        crop(source_dir / source_name, box, OUTPUT_DIR / output_name)
        print(f"created {OUTPUT_DIR / output_name}")


if __name__ == "__main__":
    main()
