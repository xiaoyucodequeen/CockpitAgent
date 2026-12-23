"""Read the versioned benchmark task catalog without database coupling."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any


CATALOG_NAME = "ivi_tasks_v2"
CATALOG_PATH = (
    Path(__file__).resolve().parents[3]
    / "benchmark"
    / f"{CATALOG_NAME}.jsonl"
)


def _normalise_instruction(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip().casefold()
    return re.sub(r"[\s，,。；;！!？?]+", "", text)


@lru_cache(maxsize=1)
def load_benchmark_tasks() -> tuple[dict[str, Any], ...]:
    if not CATALOG_PATH.exists():
        return ()
    tasks = []
    with CATALOG_PATH.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                tasks.append(json.loads(line))
    return tuple(tasks)


def find_benchmark_tasks(instruction: str) -> tuple[dict[str, Any], ...]:
    """Return every exact normalized match without guessing partial wording."""

    target = _normalise_instruction(instruction)
    return tuple(
        dict(task)
        for task in load_benchmark_tasks()
        if _normalise_instruction(str(task.get("instruction") or "")) == target
    )


def resolve_benchmark_task(instruction: str) -> dict[str, Any] | None:
    """Return the unique exact match, or ``None`` for no/ambiguous matches."""

    matches = find_benchmark_tasks(instruction)
    return matches[0] if len(matches) == 1 else None


def benchmark_instruction_matches(task: dict[str, Any], instruction: str) -> bool:
    """Check an instruction against one explicitly selected benchmark task."""

    return _normalise_instruction(str(task.get("instruction") or "")) == (
        _normalise_instruction(instruction)
    )


def get_benchmark_task(task_id: str) -> dict[str, Any] | None:
    normalized = str(task_id or "").strip().upper()
    for task in load_benchmark_tasks():
        if str(task.get("task_id") or "").upper() == normalized:
            return dict(task)
    return None
