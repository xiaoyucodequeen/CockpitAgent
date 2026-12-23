"""解析 LLM 响应中的工具调用"""
import json
import re
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


def parse_action(llm_response: str) -> Optional[Dict[str, Any]]:
    """解析 LLM 响应中的动作

    支持两种格式：
    1. <invoke> 标签格式（自定义格式）
    2. 豆包原生格式：{"name": "robot_use", "parameters": {...}}<|FunctionCallEnd|>
    3. 豆包原生格式：{"name": "robot_use", "arguments": {...}}<|FunctionCallEnd|>

    Args:
        llm_response: LLM 输出的完整响应

    Returns:
        dict: {
            "action_type": "click/swipe/wait/...",
            "args": {...},
            "thought": "...",
            "action_desc": "..."
        }
        如果解析失败返回 None
    """
    try:
        # 提取 Thought
        thought_match = re.search(r"Thought:\s*(.+?)(?:\n|$)", llm_response)
        thought = thought_match.group(1).strip() if thought_match else ""

        # 提取 Action
        action_match = re.search(r"Action:\s*(.+?)(?:\n|$)", llm_response)
        action_desc = action_match.group(1).strip() if action_match else ""

        # 尝试解析 <invoke> 标签格式（向后兼容）
        invoke_match = re.search(
            r"<invoke>(.+?)</invoke>",
            llm_response,
            re.DOTALL
        )

        # 尝试解析豆包原生格式（支持 parameters 和 arguments）
        doubao_params_match = re.search(
            r'\{"name"\s*:\s*"robot_use",\s*"parameters"\s*:\s*\{.+?\}\}',
            llm_response,
            re.DOTALL
        )

        doubao_args_match = re.search(
            r'\{"name"\s*:\s*"robot_use",\s*"arguments"\s*:\s*\{.+?\}\}',
            llm_response,
            re.DOTALL
        )

        # 选择匹配的格式
        if invoke_match:
            json_str = invoke_match.group(1).strip()
            tool_call = json.loads(json_str)

            # 验证工具调用格式（<invoke> 使用 arguments）
            if "name" not in tool_call or "arguments" not in tool_call:
                logger.error(f"工具调用格式错误: {tool_call}")
                return None

            args = tool_call["arguments"]

        elif doubao_params_match:
            # 豆包原生格式：使用 parameters
            json_str = doubao_params_match.group(0)

            # 移除 <|FunctionCallEnd|> 标记（如果有）
            json_str = re.sub(r'<\|FunctionCallEnd\|>', '', json_str)

            tool_call = json.loads(json_str)

            # 验证工具调用格式（豆包使用 parameters）
            if "name" not in tool_call or "parameters" not in tool_call:
                logger.error(f"工具调用格式错误: {tool_call}")
                return None

            # 将 parameters 转换为 arguments（统一格式）
            args = tool_call["parameters"]

        elif doubao_args_match:
            # 豆包原生格式：使用 arguments
            json_str = doubao_args_match.group(0)

            # 移除 <|FunctionCallEnd|> 标记（如果有）
            json_str = re.sub(r'<\|FunctionCallEnd\|>', '', json_str)

            tool_call = json.loads(json_str)

            # 验证工具调用格式
            if "name" not in tool_call or "arguments" not in tool_call:
                logger.error(f"工具调用格式错误: {tool_call}")
                return None

            args = tool_call["arguments"]

        else:
            logger.error(f"响应中未找到工具调用: {llm_response[:200]}")
            return None

        # 验证工具名称
        if tool_call["name"] != "robot_use":
            logger.error(f"不支持的工具: {tool_call['name']}")
            return None

        # 获取 action 类型
        action_type = args.get("action")
        if not action_type:
            logger.error("工具调用缺少 action 参数")
            return None

        return {
            "action_type": action_type,
            "args": args,
            "thought": thought,
            "action_desc": action_desc
        }

    except json.JSONDecodeError as e:
        logger.error(f"JSON 解析失败: {e}")
        logger.debug(f"响应内容: {llm_response[:500]}")
        return None
    except Exception as e:
        logger.error(f"解析动作失败: {e}", exc_info=True)
        return None


def fix_common_json_errors(json_str: str) -> str:
    """修复常见的 JSON 格式错误

    Args:
        json_str: 可能有错误的 JSON 字符串

    Returns:
        str: 修复后的 JSON 字符串
    """
    # 移除控制字符
    json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', json_str)

    # 修复单引号为双引号
    json_str = json_str.replace("'", '"')

    return json_str


def extract_invoke_content(llm_response: str) -> Optional[str]:
    """提取 <invoke> 标签内的内容

    Args:
        llm_response: LLM 响应

    Returns:
        str: invoke 内容，如果没有找到返回 None
    """
    invoke_match = re.search(
        r"<invoke>(.+?)</invoke>",
        llm_response,
        re.DOTALL
    )

    if invoke_match:
        return invoke_match.group(1).strip()

    return None
