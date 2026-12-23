"""Create a uiautomator-shaped XML document from visual detections."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

from .elements import VisualElement


def _bounds(bbox: tuple[int, int, int, int]) -> str:
    x1, y1, x2, y2 = bbox
    return f"[{x1},{y1}][{x2},{y2}]"


def build_synthetic_xml(
    elements: Iterable[VisualElement],
    width: int,
    height: int,
    output_path: str | Path | None = None,
) -> str:
    """Return XML compatible with AppAgent's unchanged ``traverse_tree``.

    The XML ``index`` is derived from the persistent uid, not from display
    order. AppAgent appends it to resource ids when building documentation
    keys, so a per-frame ordinal would make documentation unstable.
    """

    hierarchy = ET.Element("hierarchy", {"rotation": "0"})
    root = ET.SubElement(
        hierarchy,
        "node",
        {
            "index": "0",
            "resource-id": "visual.root",
            "class": "visual.Root",
            "content-desc": "",
            "bounds": _bounds((0, 0, width, height)),
            "clickable": "false",
            "focusable": "false",
        },
    )
    for element in elements:
        stable_index = int(hashlib.sha1(element.uid.encode("utf-8")).hexdigest()[:8], 16)
        ET.SubElement(
            root,
            "node",
            {
                "index": str(stable_index),
                "resource-id": element.uid,
                "class": f"visual.{element.element_type}",
                "content-desc": element.text,
                "text": element.text,
                "bounds": _bounds(element.bbox),
                "clickable": "true",
                "focusable": "false",
            },
        )
    xml_text = ET.tostring(hierarchy, encoding="unicode")
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(xml_text, encoding="utf-8")
    return xml_text
