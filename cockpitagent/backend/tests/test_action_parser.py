"""测试动作解析工具"""
import pytest
from utils.action_parser import parse_action, fix_common_json_errors, extract_invoke_content


def test_parse_action_click():
    """测试解析点击动作"""
    response = """
Thought: 需要进入设置页面
Action: 点击设置图标
<invoke>
{"name": "robot_use", "arguments": {"action": "click", "component": "车辆设置图标", "coordinate": [110, 870]}}
</invoke>
"""

    result = parse_action(response)

    assert result is not None
    assert result["action_type"] == "click"
    assert result["args"]["component"] == "车辆设置图标"
    assert result["args"]["coordinate"] == [110, 870]
    assert "需要进入设置页面" in result["thought"]
    assert "点击设置图标" in result["action_desc"]


def test_parse_action_swipe():
    """测试解析滑动动作"""
    response = """
Thought: 需要向下滚动查看更多内容
Action: 向下滑动
<invoke>
{"name": "robot_use", "arguments": {"action": "swipe", "coordinate": [500, 500], "direction": "down"}}
</invoke>
"""

    result = parse_action(response)

    assert result is not None
    assert result["action_type"] == "swipe"
    assert result["args"]["direction"] == "down"
    assert result["args"]["coordinate"] == [500, 500]


def test_parse_action_wait():
    """测试解析等待动作"""
    response = """
Thought: 等待屏幕更新
Action: 等待2秒
<invoke>
{"name": "robot_use", "arguments": {"action": "wait", "time": 2.0}}
</invoke>
"""

    result = parse_action(response)

    assert result is not None
    assert result["action_type"] == "wait"
    assert result["args"]["time"] == 2.0


def test_parse_action_terminate():
    """测试解析终止动作"""
    response = """
Thought: 任务已完成
Action: 终止任务
<invoke>
{"name": "robot_use", "arguments": {"action": "terminate", "status": "success"}}
</invoke>
"""

    result = parse_action(response)

    assert result is not None
    assert result["action_type"] == "terminate"
    assert result["args"]["status"] == "success"


def test_parse_action_missing_invoke():
    """测试缺少 invoke 标签的情况"""
    response = """
Thought: 测试
Action: 测试动作
没有 invoke 标签
"""

    result = parse_action(response)

    assert result is None


def test_parse_action_invalid_json():
    """测试无效 JSON 的情况"""
    response = """
Thought: 测试
Action: 测试动作
<invoke>
invalid json content
</invoke>
"""

    result = parse_action(response)

    assert result is None


def test_fix_common_json_errors():
    """测试 JSON 错误修复"""
    # 测试单引号修复
    fixed = fix_common_json_errors("{'key': 'value'}")
    assert '"key": "value"' in fixed

    # 测试控制字符移除
    fixed = fix_common_json_errors('{"key": "value\x00"}')
    assert '\x00' not in fixed


def test_extract_invoke_content():
    """测试提取 invoke 内容"""
    response = """
Some text before
<invoke>
{"name": "robot_use", "arguments": {"action": "click"}}
</invoke>
Some text after
"""

    content = extract_invoke_content(response)

    assert content is not None
    assert '"name": "robot_use"' in content


def test_extract_invoke_content_missing():
    """测试没有 invoke 标签的情况"""
    response = "No invoke tags here"

    content = extract_invoke_content(response)

    assert content is None
