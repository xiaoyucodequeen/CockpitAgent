"""RoboTest (ICSE 2024) widget detector.

Reproduces Section 3.2 of "Practical Non-Intrusive GUI Exploration Testing with
Visual-based Robotic Arms" (Yu et al., ICSE 2024). Pure-CV pipeline, no LLM.

Two streams:
  * text widgets  -> two-granularity OCR (PaddleOCR), confidence threshold 0.8,
                     adjacent-character merging.
  * non-text      -> Canny edges -> morphological closing -> external contours
                     -> axis-aligned bounding rect of cv2.minAreaRect ->
                     nested-replacement rule (inner > 0.85 * outer) +
                     oversized-drop rule (> 50% of screen).

Returns a flat list of :class:`Widget` instances. Non-text widgets that overlap
any text widget by IoU >= 0.5 are dropped during merge.

OCR backend is pluggable. Default is PaddleOCR (matches the paper era and the
authors' likely toolchain); EasyOCR is available as a fallback. Models load
lazily on first ``detect()`` call.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class Widget:
    type: str
    bbox: list[int]
    center: tuple[float, float] = (0.0, 0.0)
    text: Optional[str] = None
    conf: Optional[float] = None

    def __post_init__(self) -> None:
        x1, y1, x2, y2 = self.bbox
        self.center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "bbox": self.bbox,
            "center": [self.center[0], self.center[1]],
            "text": self.text,
            "conf": self.conf,
        }


@dataclass
class WidgetDetectorConfig:
    canny_low: int = 50
    canny_high: int = 150
    morph_kernel: tuple[int, int] = (5, 5)
    morph_iterations: int = 1
    min_area_ratio: float = 0.001
    max_area_ratio: float = 0.50
    nested_ratio: float = 0.85
    text_nontext_iou: float = 0.5
    adjacent_text_gap_ratio: float = 0.012
    ocr_conf_threshold: float = 0.80
    ocr_backend: str = "paddleocr"
    ocr_lang: str = "ch"
    # Speed trade-off: skip the fine-granularity second pass (Section 3.2
    # two-granularity). Saves ~50% OCR time at small recall cost.
    enable_fine_pass: bool = False


class OCRBackend:
    def ocr(self, img_bgr: np.ndarray, fine: bool) -> list[tuple[list[list[int]], str, float]]:
        raise NotImplementedError


class PaddleOCRBackend(OCRBackend):
    """PaddleOCR 3.x backend. Uses the mobile PP-OCRv5 model by default to keep
    per-frame inference under ~5s on CPU; the server model is 5-10x slower."""

    def __init__(
        self,
        lang: str = "ch",
        conf_threshold: float = 0.80,
        det_model: str = "PP-OCRv5_mobile_det",
        rec_model: str = "PP-OCRv5_mobile_rec",
        enable_mkldnn: bool = False,
    ):
        self._lang = lang
        self._conf_threshold = conf_threshold
        self._det_model = det_model
        self._rec_model = rec_model
        self._enable_mkldnn = enable_mkldnn
        self._engine_default = None
        self._engine_fine = None

    def _build(self, det_box_thresh: float):
        from paddleocr import PaddleOCR

        # PaddleOCR 3.x ignores `lang` when explicit model names are given;
        # we pass model names directly to keep the mobile variant locked in
        # across machines that have multiple cached variants.
        return PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            text_rec_score_thresh=self._conf_threshold,
            text_det_box_thresh=det_box_thresh,
            text_detection_model_name=self._det_model,
            text_recognition_model_name=self._rec_model,
            enable_mkldnn=self._enable_mkldnn,
        )

    def _engine(self, fine: bool):
        if fine:
            if self._engine_fine is None:
                logger.info("Loading PaddleOCR fine engine (lang=%s, det=%s)", self._lang, self._det_model)
                self._engine_fine = self._build(det_box_thresh=0.3)
            return self._engine_fine
        if self._engine_default is None:
            logger.info("Loading PaddleOCR default engine (lang=%s, det=%s)", self._lang, self._det_model)
            self._engine_default = self._build(det_box_thresh=0.6)
        return self._engine_default

    def ocr(self, img_bgr: np.ndarray, fine: bool) -> list[tuple[list[list[int]], str, float]]:
        engine = self._engine(fine)
        raw = engine.predict(img_bgr)
        out: list[tuple[list[list[int]], str, float]] = []
        if not raw:
            return out
        # PaddleOCR 3.x returns a list with one OCRResult dict-like per image.
        page = raw[0]
        texts = page.get("rec_texts", []) or []
        scores = page.get("rec_scores", []) or []
        polys = page.get("rec_polys", []) or []
        for text, conf, poly in zip(texts, scores, polys):
            try:
                conf_f = float(conf)
            except (TypeError, ValueError):
                continue
            poly_int = [[int(round(p[0])), int(round(p[1]))] for p in poly]
            out.append((poly_int, str(text), conf_f))
        return out


class EasyOCRBackend(OCRBackend):
    def __init__(self, lang: str = "ch", conf_threshold: float = 0.80):
        langs = ["ch_sim", "en"] if lang.startswith("ch") else [lang]
        self._langs = langs
        self._conf_threshold = conf_threshold
        self._reader = None

    def _engine(self):
        if self._reader is None:
            import easyocr

            logger.info("Loading EasyOCR reader (langs=%s)", self._langs)
            self._reader = easyocr.Reader(self._langs, gpu=False, verbose=False)
        return self._reader

    def ocr(self, img_bgr: np.ndarray, fine: bool) -> list[tuple[list[list[int]], str, float]]:
        reader = self._engine()
        text_threshold = 0.5 if fine else 0.7
        results = reader.readtext(img_bgr, text_threshold=text_threshold, paragraph=False)
        out: list[tuple[list[list[int]], str, float]] = []
        for poly, text, conf in results:
            if conf < self._conf_threshold:
                continue
            poly_int = [[int(round(p[0])), int(round(p[1]))] for p in poly]
            out.append((poly_int, str(text), float(conf)))
        return out


def _make_ocr_backend(config: WidgetDetectorConfig) -> OCRBackend:
    backend = config.ocr_backend.lower()
    if backend == "paddleocr":
        return PaddleOCRBackend(lang=config.ocr_lang, conf_threshold=config.ocr_conf_threshold)
    if backend == "easyocr":
        return EasyOCRBackend(lang=config.ocr_lang, conf_threshold=config.ocr_conf_threshold)
    raise ValueError(f"Unknown OCR backend: {config.ocr_backend}")


def _poly_to_aabb(poly: list[list[int]]) -> list[int]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


def _bbox_area(bbox: list[int]) -> int:
    return max(0, bbox[2] - bbox[0]) * max(0, bbox[3] - bbox[1])


def _iou(a: list[int], b: list[int]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = _bbox_area(a) + _bbox_area(b) - inter
    return inter / union if union > 0 else 0.0


def _bbox_contains(outer: list[int], inner: list[int], ratio: float) -> bool:
    """Inner is "nested" inside outer if inner area / outer area >= ratio
    AND inner bbox is geometrically contained (with small slack)."""
    if _bbox_area(outer) == 0:
        return False
    if inner[0] < outer[0] - 2 or inner[1] < outer[1] - 2:
        return False
    if inner[2] > outer[2] + 2 or inner[3] > outer[3] + 2:
        return False
    return _bbox_area(inner) / _bbox_area(outer) >= ratio


def _merge_adjacent_text(widgets: list[Widget], gap_threshold: int) -> list[Widget]:
    """Merge text widgets whose horizontal gap is below threshold and that
    share a similar vertical band. The paper merges fragmented OCR pieces
    that the second-pass extraction produced."""
    if not widgets:
        return widgets
    sorted_w = sorted(widgets, key=lambda w: (w.bbox[1], w.bbox[0]))
    merged: list[Widget] = []
    used = [False] * len(sorted_w)
    for i, w in enumerate(sorted_w):
        if used[i]:
            continue
        cur = Widget(type="text", bbox=list(w.bbox), text=w.text, conf=w.conf)
        used[i] = True
        cur_h = cur.bbox[3] - cur.bbox[1]
        for j in range(i + 1, len(sorted_w)):
            if used[j]:
                continue
            o = sorted_w[j]
            o_h = o.bbox[3] - o.bbox[1]
            v_overlap = min(cur.bbox[3], o.bbox[3]) - max(cur.bbox[1], o.bbox[1])
            if v_overlap < 0.5 * min(cur_h, o_h):
                continue
            gap = o.bbox[0] - cur.bbox[2]
            if 0 <= gap <= gap_threshold:
                cur.bbox = [
                    min(cur.bbox[0], o.bbox[0]),
                    min(cur.bbox[1], o.bbox[1]),
                    max(cur.bbox[2], o.bbox[2]),
                    max(cur.bbox[3], o.bbox[3]),
                ]
                cur.text = f"{cur.text}{o.text}" if cur.text and o.text else (cur.text or o.text)
                if o.conf is not None and cur.conf is not None:
                    cur.conf = min(cur.conf, o.conf)
                used[j] = True
        cur.__post_init__()
        merged.append(cur)
    return merged


def _apply_nested_rule(widgets: list[Widget], ratio: float) -> list[Widget]:
    """Paper rule (i): if an inner candidate is >= ratio of an outer one and
    geometrically contained, replace the outer with the inner."""
    if not widgets:
        return widgets
    sorted_w = sorted(widgets, key=lambda w: _bbox_area(w.bbox), reverse=True)
    dropped = [False] * len(sorted_w)
    for i, outer in enumerate(sorted_w):
        if dropped[i]:
            continue
        for j in range(i + 1, len(sorted_w)):
            if dropped[j]:
                continue
            inner = sorted_w[j]
            if _bbox_contains(outer.bbox, inner.bbox, ratio):
                dropped[i] = True
                break
    return [w for w, drop in zip(sorted_w, dropped) if not drop]


class RoboTestWidgetDetector:
    def __init__(self, config: Optional[WidgetDetectorConfig] = None):
        self.config = config or WidgetDetectorConfig()
        self._ocr: Optional[OCRBackend] = None

    def _get_ocr(self) -> OCRBackend:
        if self._ocr is None:
            self._ocr = _make_ocr_backend(self.config)
        return self._ocr

    def detect(self, frame: bytes | np.ndarray) -> list[Widget]:
        if isinstance(frame, bytes):
            arr = np.frombuffer(frame, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("cv2.imdecode failed (invalid image bytes)")
        else:
            img = frame
        if img.ndim != 3 or img.shape[2] != 3:
            raise ValueError(f"Expected BGR image with 3 channels, got shape {img.shape}")

        text_widgets = self._extract_text_widgets(img)
        non_text_widgets = self._extract_non_text_widgets(img)
        widgets = self._merge(text_widgets, non_text_widgets)
        logger.info(
            "Detected %d widgets (text=%d, non_text=%d)",
            len(widgets),
            sum(1 for w in widgets if w.type == "text"),
            sum(1 for w in widgets if w.type == "non_text"),
        )
        return widgets

    def _extract_text_widgets(self, img: np.ndarray) -> list[Widget]:
        img_h, img_w = img.shape[:2]
        ocr = self._get_ocr()
        raw: list[Widget] = []
        passes = (False, True) if self.config.enable_fine_pass else (False,)
        for fine in passes:
            try:
                results = ocr.ocr(img, fine=fine)
            except Exception:  # noqa: BLE001
                logger.exception("OCR call failed (fine=%s)", fine)
                continue
            for poly, text, conf in results:
                if conf < self.config.ocr_conf_threshold:
                    continue
                bbox = _poly_to_aabb(poly)
                if _bbox_area(bbox) <= 0:
                    continue
                raw.append(Widget(type="text", bbox=bbox, text=text, conf=conf))
        deduped: list[Widget] = []
        for cand in raw:
            dup = False
            for existing in deduped:
                if _iou(cand.bbox, existing.bbox) >= 0.7:
                    if (cand.conf or 0) > (existing.conf or 0):
                        existing.bbox = cand.bbox
                        existing.text = cand.text
                        existing.conf = cand.conf
                        existing.__post_init__()
                    dup = True
                    break
            if not dup:
                deduped.append(cand)
        gap = max(2, int(self.config.adjacent_text_gap_ratio * img_w))
        return _merge_adjacent_text(deduped, gap_threshold=gap)

    def _extract_non_text_widgets(self, img: np.ndarray) -> list[Widget]:
        h, w = img.shape[:2]
        screen_area = h * w
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, self.config.canny_low, self.config.canny_high)
        kernel = np.ones(self.config.morph_kernel, np.uint8)
        closed = cv2.morphologyEx(
            edges, cv2.MORPH_CLOSE, kernel, iterations=self.config.morph_iterations
        )
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates: list[Widget] = []
        for c in contours:
            if len(c) < 3:
                continue
            rect = cv2.minAreaRect(c)
            box = cv2.boxPoints(rect)
            xs = box[:, 0]
            ys = box[:, 1]
            x1, y1 = max(0, int(np.floor(xs.min()))), max(0, int(np.floor(ys.min())))
            x2, y2 = min(w, int(np.ceil(xs.max()))), min(h, int(np.ceil(ys.max())))
            area = (x2 - x1) * (y2 - y1)
            if area < self.config.min_area_ratio * screen_area:
                continue
            if area > self.config.max_area_ratio * screen_area:
                continue
            candidates.append(Widget(type="non_text", bbox=[x1, y1, x2, y2]))
        return _apply_nested_rule(candidates, ratio=self.config.nested_ratio)

    def _merge(self, text: list[Widget], non_text: list[Widget]) -> list[Widget]:
        kept_non_text: list[Widget] = []
        for n in non_text:
            max_iou = max((_iou(n.bbox, t.bbox) for t in text), default=0.0)
            if max_iou < self.config.text_nontext_iou:
                kept_non_text.append(n)
        return text + kept_non_text
