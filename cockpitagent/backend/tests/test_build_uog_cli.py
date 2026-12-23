"""build_uog CLI 测试。"""
import json, sys
from pathlib import Path
from unittest.mock import patch
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.build_uog import _parse_args, _confirm_destructive, _resolve_image_paths

@pytest.fixture
def manifest_path(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"device_id":"default","pages":[],"transitions":[]}), encoding="utf-8")
    return str(p)

def test_parse_defaults(manifest_path):
    a = _parse_args(["--manifest", manifest_path])
    assert a.device_id is None and not a.clear and not a.clear_only
    assert not a.pages_only and not a.transitions_only and not a.no_detect and not a.yes

def test_parse_flags(manifest_path):
    a = _parse_args(["--manifest", manifest_path, "--clear", "--yes", "--no-detect"])
    assert a.clear and a.yes and a.no_detect

def test_confirm_yes_flag():
    assert _confirm_destructive({"pages":5}, yes=True) is True
def test_confirm_input_yes():
    with patch("builtins.input", return_value="yes"):
        assert _confirm_destructive({"pages":5}) is True
def test_confirm_input_no():
    with patch("builtins.input", return_value="n"):
        assert _confirm_destructive({"pages":5}) is False

def test_resolve_image_paths(tmp_path):
    abs_keep = str(tmp_path / "keep.jpg")  # OS 绝对路径（跨平台）
    m = {"pages":[{"image":"images_20260629/APA.jpg"},
                  {"image": abs_keep}]}
    out = _resolve_image_paths(m, tmp_path)
    p0 = Path(out["pages"][0]["image"])
    assert p0.is_absolute() and p0.name == "APA.jpg" and p0.parent == (tmp_path / "images_20260629").resolve()
    assert out["pages"][1]["image"] == abs_keep  # 绝对路径原样保留
