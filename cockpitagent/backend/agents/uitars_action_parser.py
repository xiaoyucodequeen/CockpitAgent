"""UI-TARS 动作解析器

适配 UI-TARS 输出格式，转换为项目统一的动作 schema。

UI-TARS 原始输出格式：
- Thought: ...
- Action: click(start_box='(0.123,0.456)')
- Action: long_press(start_box='(0.123,0.456)')
- Action: type(content='hello world')
- Action: scroll(start_box='(0.1,0.2)', end_box='(0.1,0.5)')
- Action: press_home()
- Action: press_back()
- Action: wait()
- Action: finish(status='success')
- Action: finish(status='failure')

目标 schema（与现有 action_parser.py 对齐）：
{
    "action_type": "click|swipe|type|wait|terminate|...",
    "args": {...},
    "thought": "...",
    "action_desc": "..."
}

坐标转换：UI-TARS 可能输出 0~1 归一化或 0~1000 绝对坐标 → 统一为 0~1000
"""
import logging
import re
from typing import Optional, Dict, Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class ParsedAction(BaseModel):
    """标准化动作输出"""
    action_type: str = Field(..., description="动作类型")
    args: dict = Field(default_factory=dict, description="动作参数")
    thought: str = Field(default="", description="思考过程")
    action_desc: str = Field(default="", description="原始动作描述")
    raw_response: str = Field(default="", description="模型原始响应文本")


def parse_uitars_action(
    response_text: str,
    image_size: Optional[tuple] = None,
    raw_response: Optional[str] = None,
    coordinate_space: str = "auto",
) -> ParsedAction:
    """解析 UI-TARS 响应为标准动作格式

    Args:
        response_text: UI-TARS 的原始文本响应
        image_size: 输入给 UI-TARS 的图像尺寸 (width, height)。
                    若提供，把 UI-TARS 输出的绝对像素坐标归一化到 0~1000；
                    若不提供，假设输出已经是 0~1 归一化或 0~1000 项目坐标系。
        raw_response: 可选的完整原始响应文本，用于调试记录

    Returns:
        ParsedAction: 标准化动作（coordinate 始终为 0~1000 项目坐标系）
    """
    response_text = response_text.strip()

    # 提取 Thought
    thought = _extract_thought(response_text)

    # 提取 Action 行
    action_line = _extract_action_line(response_text)
    if not action_line:
        logger.warning(f"未找到 Action 行: {response_text[:200]}")
        return ParsedAction(
            action_type="replan",
            args={"text": f"无法解析 UI-TARS 响应: {response_text[:200]}"},
            thought=thought,
            action_desc="解析失败",
            raw_response=raw_response or response_text,
        )

    # 解析 Action 行中的函数调用
    parsed = _parse_action_function(
        action_line, image_size=image_size, coordinate_space=coordinate_space
    )
    parsed.thought = thought
    parsed.action_desc = action_line
    parsed.raw_response = raw_response or response_text

    return parsed


def _extract_thought(text: str) -> str:
    """提取 Thought 内容"""
    # 匹配 Thought: ... 直到 Action: 或行尾
    match = re.search(r"Thought:\s*(.+?)(?=\nAction:|$)", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return ""


def _extract_action_line(text: str) -> Optional[str]:
    """提取 Action 行"""
    # 匹配 Action: ... 到行尾
    match = re.search(r"Action:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    if match:
        return match.group(1).strip()

    # 备选：直接找函数调用格式
    match = re.search(r"\w+\([^)]*\)", text)
    if match:
        return match.group(0).strip()

    return None


def _parse_action_function(
    action_line: str,
    image_size: Optional[tuple] = None,
    coordinate_space: str = "auto",
) -> ParsedAction:
    """解析动作函数字符串

    示例输入：
        click(start_box='(0.123,0.456)')
        scroll(start_box='(0.1,0.2)', end_box='(0.1,0.5)')
        type(content='hello')
        finish(status='success')
    """
    action_line = action_line.strip()

    # 提取函数名和参数（支持 agent.done / agent.fail 等带点号的函数名）
    func_match = re.match(r"([\w.]+)\s*\((.*)\)", action_line)
    if not func_match:
        logger.warning(f"无法解析动作函数: {action_line}")
        return ParsedAction(
            action_type="replan",
            args={"text": f"无法解析动作: {action_line}"}
        )

    func_name = func_match.group(1).lower()
    params_str = func_match.group(2)

    # 解析参数字典
    params = _parse_params(params_str)

    # 映射 UI-TARS 动作到项目动作类型
    if func_name in ("click", "long_press", "left_double", "right_single"):
        return _parse_click(
            params, image_size=image_size, coordinate_space=coordinate_space
        )
    if func_name in ("scroll", "swipe", "drag"):
        return _parse_scroll(
            params, image_size=image_size, coordinate_space=coordinate_space
        )
    if func_name == "type":
        return _parse_type(params)
    if func_name == "press_home":
        return _parse_press_home(params)
    if func_name == "press_back":
        return _parse_press_back(params)
    if func_name == "wait":
        return _parse_wait(params)
    if func_name == "finish":
        return _parse_finish(params)
    if func_name in ("done", "agent.done", "finished"):
        return _parse_done(params)
    if func_name in ("fail", "agent.fail"):
        return _parse_fail(params)
    if func_name == "call_user":
        return _parse_call_user(params)

    # 未知动作
    logger.warning(f"未知的 UI-TARS 动作: {func_name}")
    return ParsedAction(
        action_type="replan",
        args={"text": f"未知的动作类型: {func_name}"}
    )


def _parse_params(params_str: str) -> dict:
    """解析参数字符串为字典

    示例："start_box='(0.123,0.456)', end_box='(0.1,0.5)'"
    """
    params = {}
    if not params_str.strip():
        return params

    # 使用正则匹配 key='value' 或 key="value" 或 key=value 格式
    # 处理可能的嵌套括号
    pattern = r"(\w+)\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^,\s]+))"
    for match in re.finditer(pattern, params_str):
        key = match.group(1)
        value = match.group(2) or match.group(3) or match.group(4)
        params[key] = value.strip() if value else ""

    return params


def _parse_click(
    params: dict,
    image_size: Optional[tuple] = None,
    coordinate_space: str = "auto",
) -> ParsedAction:
    """解析 click / long_press 动作"""
    start_box = params.get("start_box", "")
    coord = _parse_box(
        start_box, image_size=image_size, coordinate_space=coordinate_space
    )

    return ParsedAction(
        action_type="click",
        args={
            "coordinate": coord,
            "component": params.get("component", "UI element")
        }
    )


def _parse_type(params: dict) -> ParsedAction:
    """解析 type 动作"""
    content = params.get("content", "")
    return ParsedAction(
        action_type="type",
        args={"text": content}
    )


def _parse_scroll(
    params: dict,
    image_size: Optional[tuple] = None,
    coordinate_space: str = "auto",
) -> ParsedAction:
    """解析 scroll / swipe 动作"""
    start_box = params.get("start_box", "")
    end_box = params.get("end_box", "")

    start_coord = _parse_box(
        start_box, image_size=image_size, coordinate_space=coordinate_space
    )
    end_coord = _parse_box(
        end_box, image_size=image_size, coordinate_space=coordinate_space
    )

    # 根据起点和终点计算方向
    direction = _compute_direction(start_coord, end_coord)

    return ParsedAction(
        action_type="swipe",
        args={
            "coordinate": start_coord,
            "direction": direction
        }
    )


def _parse_press_home(params: dict) -> ParsedAction:
    """解析 press_home 动作 → 映射为点击主页"""
    return ParsedAction(
        action_type="click",
        args={
            "coordinate": [100, 900],  # 主页按钮默认位置
            "component": "主页按钮图标"
        }
    )


def _parse_press_back(params: dict) -> ParsedAction:
    """解析 press_back 动作 → 映射为返回"""
    return ParsedAction(
        action_type="click",
        args={
            "coordinate": [50, 50],  # 返回按钮默认位置
            "component": "返回按钮"
        }
    )


def _parse_wait(params: dict) -> ParsedAction:
    """解析 wait 动作"""
    return ParsedAction(
        action_type="wait",
        args={"time": 1.0}
    )


def _parse_finish(params: dict) -> ParsedAction:
    """解析 finish 动作 → terminate"""
    status = params.get("status", "success")
    # UI-TARS: success/failure → 项目: success/failure
    return ParsedAction(
        action_type="terminate",
        args={"status": status}
    )


def _parse_done(params: dict) -> ParsedAction:
    """解析 agent.done() → terminate(success)"""
    return ParsedAction(
        action_type="terminate",
        args={"status": "success"},
        action_desc="agent.done()",
    )


def _parse_fail(params: dict) -> ParsedAction:
    """解析 agent.fail() → terminate(failure)"""
    return ParsedAction(
        action_type="terminate",
        args={"status": "failure"},
        action_desc="agent.fail()",
    )


def _parse_call_user(params: dict) -> ParsedAction:
    """解析 call_user() → terminate(need_user)"""
    return ParsedAction(
        action_type="terminate",
        args={"status": "need_user"},
        action_desc="call_user()",
    )


def _parse_box(
    box_str: str,
    image_size: Optional[tuple] = None,
    coordinate_space: str = "auto",
) -> list:
    """解析坐标字符串 → [x, y]（0~1000 项目坐标系）

    UI-TARS 可能输出三种格式：
    - 归一化(0~1): '(0.123,0.456)'
    - 项目坐标系(0~1000) 整数: '(220,800)'  ← 罕见
    - 绝对像素(0~img_w/img_h) 整数: '(770,600)' on 960x720 ROI
    - 官方格式: '<|box_start|>(0.123,0.456)<|box_end|>'

    通过 image_size 区分后两种：
    - image_size 给定时：
        x < 1.0 → 归一化 → x*1000
        x >= 1.0 → 绝对像素 → x*1000/image_w
    - image_size 未给：
        x < 1.0 → 归一化 → x*1000
        x >= 1.0 → 假定已经是 0~1000，直接保留（向后兼容）
    """
    if not box_str:
        return [500, 500]

    #  strip UI-TARS 官方 box token
    box_str = box_str.replace("<|box_start|>", "").replace("<|box_end|>", "")

    match = re.search(r"\(?\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)?", box_str)
    if not match:
        return [500, 500]

    x_raw = float(match.group(1))
    y_raw = float(match.group(2))

    if coordinate_space == "normalized_1000":
        x = int(round(x_raw))
        y = int(round(y_raw))
    elif coordinate_space == "normalized_01":
        x = int(round(x_raw * 1000))
        y = int(round(y_raw * 1000))
    elif coordinate_space == "original_pixel":
        if not image_size or not image_size[0] or not image_size[1]:
            raise ValueError("original_pixel 坐标需要有效的 image_size")
        x = int(round(x_raw * 1000.0 / image_size[0]))
        y = int(round(y_raw * 1000.0 / image_size[1]))
    elif coordinate_space != "auto":
        raise ValueError(f"未知坐标空间: {coordinate_space}")
    elif image_size is not None and (x_raw > 1.0 or y_raw > 1.0):
        img_w, img_h = image_size
        if img_w and img_h:
            x = int(round(x_raw * 1000.0 / img_w))
            y = int(round(y_raw * 1000.0 / img_h))
        else:
            x = int(round(x_raw))
            y = int(round(y_raw))
    elif x_raw > 1.0 or y_raw > 1.0:
        # 没有 image_size，假定已经是 0~1000
        x = int(round(x_raw))
        y = int(round(y_raw))
    else:
        # 归一化坐标
        x = int(round(x_raw * 1000))
        y = int(round(y_raw * 1000))

    x = max(0, min(1000, x))
    y = max(0, min(1000, y))
    return [x, y]


def _compute_direction(start: list, end: list) -> str:
    """根据起点和终点计算滑动方向"""
    dx = end[0] - start[0]
    dy = end[1] - start[1]

    # 优先判断移动幅度更大的方向
    if abs(dx) > abs(dy):
        return "right" if dx > 0 else "left"
    else:
        return "down" if dy > 0 else "up"


# ===== 向后兼容：复用现有 action_parser 的接口 =====

def parse_action(response_text: str) -> Optional[Dict[str, Any]]:
    """兼容接口：解析 UI-TARS 响应为字典格式

    与 utils/action_parser.py 的 parse_action 返回格式一致。
    """
    try:
        parsed = parse_uitars_action(response_text, raw_response=response_text)
        return {
            "action_type": parsed.action_type,
            "args": parsed.args,
            "thought": parsed.thought,
            "action_desc": parsed.action_desc,
            "raw_response": parsed.raw_response,
        }
    except Exception as e:
        logger.error(f"解析 UI-TARS 动作失败: {e}")
        return None
