"""上下文加载工具"""
import json
from pathlib import Path
from typing import Optional

from config.settings import CONTEXT_FILE, CONTEXT_TEXT_FILE, ELEMENTS_TEXT_FILE

# Module-level cache for context.md to avoid disk I/O per step.
_context_text_cache: Optional[str] = None


def get_context():
    """加载上下文信息"""
    context_path = Path(CONTEXT_FILE)
    if not context_path.exists():
        raise FileNotFoundError(f"Context resource missing: {context_path}. See docs/resources.md; supply your own context.")

    with open(context_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_context_text() -> str:
    """加载上下文文本（context.md）。

    context.md 应只包含语义/结构描述（页面特征、元素含义、跳转行为），
    禁止包含任何数字坐标，以保证摄像头视角变化时仍然可用。
    文件内容在首次读取后缓存，避免每步重复磁盘 I/O。
    """
    global _context_text_cache
    if _context_text_cache is not None:
        return _context_text_cache

    context_path = Path(CONTEXT_TEXT_FILE)
    if not context_path.exists():
        raise FileNotFoundError(f"Context resource missing: {context_path}. See docs/resources.md; supply your own context.")

    with open(context_path, "r", encoding="utf-8") as f:
        _context_text_cache = f.read()
    return _context_text_cache


def invalidate_context_cache() -> None:
    """使 context.md 缓存失效，便于运行时热更新。"""
    global _context_text_cache
    _context_text_cache = None


def get_elements_text():
    """加载元素信息"""
    elements_path = Path(ELEMENTS_TEXT_FILE)
    if not elements_path.exists():
        raise FileNotFoundError(f"Element resource missing: {elements_path}. See docs/resources.md.")

    with open(elements_path, "r", encoding="utf-8") as f:
        return f.read()
