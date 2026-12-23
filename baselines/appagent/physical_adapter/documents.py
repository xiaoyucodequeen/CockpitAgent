"""AppAgent-compatible per-element documentation storage."""

from __future__ import annotations

import ast
import os
import re
import tempfile
from pathlib import Path


EMPTY_DOCUMENT = {
    "tap": "",
    "text": "",
    "v_swipe": "",
    "h_swipe": "",
    "long_press": "",
}


class DocumentStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    @staticmethod
    def _filename(uid: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", uid).strip("._")
        if not safe:
            raise ValueError("element uid cannot be empty")
        return f"{safe}.txt"

    def path_for(self, uid: str) -> Path:
        return self.root / self._filename(uid)

    def exists(self, uid: str) -> bool:
        return self.path_for(uid).exists()

    def load(self, uid: str) -> dict[str, str]:
        path = self.path_for(uid)
        if not path.exists():
            return dict(EMPTY_DOCUMENT)
        value = ast.literal_eval(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"invalid AppAgent document at {path}")
        return {key: str(value.get(key, "")) for key in EMPTY_DOCUMENT}

    def save_tap(self, uid: str, documentation: str, overwrite: bool = False) -> bool:
        content = self.load(uid)
        if content["tap"] and not overwrite:
            return False
        content["tap"] = documentation.strip()
        self.root.mkdir(parents=True, exist_ok=True)
        destination = self.path_for(uid)
        fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=self.root, text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(repr(content))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, destination)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        return True
