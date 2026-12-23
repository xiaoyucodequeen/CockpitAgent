"""ui_element_detector 纯函数测试，不连 DB、不打真实 API。"""
import json, sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.ui_element_detector import (
    detect_ui_elements, _encode_frame, _parse_json_response,
    _normalize_bbox, _compute_zone, _make_element_id,
)

def test_encode_frame():
    assert isinstance(_encode_frame(b"\xff\xd8\xff\xe0abc"), str)

def test_parse_plain_json():
    assert _parse_json_response('{"a":1}') == {"a": 1}
def test_parse_fenced_json():
    assert _parse_json_response('```json\n{"a":1}\n```') == {"a": 1}
def test_parse_braces_fallback():
    assert _parse_json_response('noise {"a":1} tail') == {"a": 1}
def test_parse_empty():
    assert _parse_json_response("") == {}
    assert _parse_json_response("no json") == {}
def test_parse_nested_json():
    assert _parse_json_response('{"a": {"b": 1}}') == {"a": {"b": 1}}
def test_parse_first_of_multiple():
    assert _parse_json_response('{"a":1} {"b":2}') == {"a": 1}

def test_normalize_already():
    assert _normalize_bbox([100,200,300,400],1920,1080) == [100,200,300,400]
def test_normalize_pixel_rescale():
    assert _normalize_bbox([192,108,1920,1080],1920,1080) == [100,100,1000,1000]
def test_normalize_invalid():
    assert _normalize_bbox([],1920,1080) is None
    assert _normalize_bbox([0,0,0],1920,1080) is None
    assert _normalize_bbox([2000,0,3000,1000],0,0) is None  # 需缩放但图尺寸为0
def test_normalize_clamp():
    assert _normalize_bbox([-10,-20,1050,1090],1920,1080) == [0,0,1000,1000]
def test_normalize_degenerate():
    assert _normalize_bbox([100,100,100,200],1920,1080) is None
    assert _normalize_bbox([100,100,200,100],1920,1080) is None
def test_normalize_unit_interval():
    assert _normalize_bbox([0.1,0.2,0.3,0.4],1920,1080) == [100,200,300,400]

def test_zones():
    assert _compute_zone([0,0,333,333]) == "左上"
    assert _compute_zone([334,334,666,666]) == "中心"
    assert _compute_zone([667,667,1000,1000]) == "右下"
    assert _compute_zone([0,667,333,1000]) == "左下"
    assert _compute_zone([667,0,1000,333]) == "右上"

def test_make_element_id():
    assert _make_element_id("uog_main",3,"应用列表") == "uog_main_e03_应用列表"
    assert _make_element_id("uog_main",1,"我的 爱车") == "uog_main_e01_我的_爱车"

@pytest.mark.asyncio
async def test_detect_mocked():
    resp = MagicMock(); resp.choices=[MagicMock()]
    resp.choices[0].message.content = json.dumps({"page_name":"主页面","elements":[
        {"name":"设置","type":"button","bbox":[100,200,300,400],"confidence":"high"},
        {"name":"导航","type":"icon","bbox":[700,700,800,800],"confidence":"medium"}]})
    resp.usage=None
    client = MagicMock(); client.chat.completions.create = MagicMock(return_value=resp)
    out = await detect_ui_elements(b"\xff\xd8\xff\xe0jpeg", client=client, model_id="test-model")
    assert len(out)==2
    assert out[0]["name"]=="设置" and out[0]["zone"]=="左上" and out[0]["confidence"]=="high"
    assert out[1]["zone"]=="右下"
    kw = client.chat.completions.create.call_args.kwargs
    assert kw["model"]=="test-model" and kw["temperature"]==0.2 and kw["max_tokens"]==4096

@pytest.mark.asyncio
async def test_detect_empty():
    resp = MagicMock(); resp.choices=[MagicMock()]
    resp.choices[0].message.content = json.dumps({"page_name":"x","elements":[]}); resp.usage=None
    client = MagicMock(); client.chat.completions.create = MagicMock(return_value=resp)
    assert await detect_ui_elements(b"x", client=client, model_id="m") == []

@pytest.mark.asyncio
async def test_detect_api_error():
    client = MagicMock(); client.chat.completions.create = MagicMock(side_effect=RuntimeError("API down"))
    with pytest.raises(RuntimeError, match="API down"):
        await detect_ui_elements(b"x", client=client, model_id="m")

@pytest.mark.asyncio
async def test_detect_skips_invalid_bbox():
    resp = MagicMock(); resp.choices=[MagicMock()]
    resp.choices[0].message.content = json.dumps({"elements":[
        {"name":"坏","type":"button","bbox":[10,10,10,10]},
        {"name":"好","type":"button","bbox":[100,100,200,200]}]})
    resp.usage=None
    client = MagicMock(); client.chat.completions.create = MagicMock(return_value=resp)
    out = await detect_ui_elements(b"x", client=client, model_id="m")
    assert [e["name"] for e in out] == ["好"]
