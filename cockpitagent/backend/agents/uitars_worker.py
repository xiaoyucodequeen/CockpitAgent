"""UI-TARS Worker

封装对 UI-TARS vLLM 端点的调用。
输入：摄像头帧 (bytes) + 子任务文本 + 历史
输出：解析后的动作 JSON（统一成 {action_type, args, thought, action_desc} 格式）

使用 OpenAI 兼容 API 调 vLLM（POST /v1/chat/completions），传图像 base64。
坐标系：UI-TARS 输出 0~1 归一化，转换为 0~1000 对接现有 action_executor。
"""
import asyncio
import base64
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp
from config.settings import (
    MODEL_BASE_URL,
    MODEL_ID,
    MODEL_API_KEY,
    UITARS_BASE_URL,
    UITARS_MODEL_ID,
    UITARS_API_KEY,
    UITARS_2B_BASE_URL,
    UITARS_2B_MODEL_ID,
    UITARS_2B_CLICK_DONE_BASE_URL,
    UITARS_2B_CLICK_DONE_MODEL_ID,
    UITARS_2B_CLICK_DONE_API_KEY,
    USE_DISTILLED_MODEL,
    UITARS_MAX_TOKENS,
    UITARS_2B_MAX_TOKENS,
    UITARS_2B_CLICK_DONE_MAX_TOKENS,
    UITARS_FREQUENCY_PENALTY,
    UITARS_2B_FREQUENCY_PENALTY,
    DISTILLED_C_UITARS_BASE_URL,
    DISTILLED_C_UITARS_MODEL_ID,
    DISTILLED_C_UITARS_API_KEY,
    DISTILLED_C_UITARS_MAX_TOKENS,
    QWEN_BASE_URL,
    QWEN_MODEL_ID,
    QWEN_API_KEY,
    QWEN_MAX_TOKENS,
    QUANTIZED_UITARS_BASE_URL,
    QUANTIZED_UITARS_MODEL_ID,
    QUANTIZED_UITARS_API_KEY,
    QUANTIZED_UITARS_MAX_TOKENS,
    QUANTIZED_UITARS_FREQUENCY_PENALTY,
)
from pydantic import BaseModel, Field
from utils.timing_collector import timed

logger = logging.getLogger(__name__)

# 打印发给模型的完整 prompt（system + user，不含图像）。用 LOG_FULL_PROMPT=0 关闭。
# 默认关闭完整 prompt 日志，避免后端页面被大段提示词淹没。
# 需要排查模型输入时，可显式设置 LOG_FULL_PROMPT=1 临时打开。
LOG_FULL_PROMPT = os.getenv("LOG_FULL_PROMPT", "0") == "1"


# 与 C_seed42 LoRA 训练数据逐字一致（运行时由 image_url 提供图像 token）。
DISTILLED_CLICK_PROMPT = """You are a GUI grounding agent. Given one screenshot and one user instruction, identify the target and output exactly one click action.

## Output Format
Action: click(start_box='<|box_start|>(x,y)<|box_end|>')

## Rules
- x and y must be integers from 0 to 1000.
- Output exactly one Action line.
- Do not output Thought, explanations, or any other text.

## User Instruction
{task}"""


CLICK_DONE_1000_PROMPT = """你是GUI操作模型。根据当前截图和任务，只输出一个动作。

若当前截图已明确满足任务目标：
Action: agent.done()

否则点击当前步骤所需目标：
Action: click(start_box='<|box_start|>(x,y)<|box_end|>')

要求：x、y为0～1000整数；只输出一行Action；不要输出Thought、解释或多个动作。

任务：{task}"""


# ===== UI-TARS 系统提示词 =====

UITARS_SYSTEM_PROMPT = """你是一个车机触屏自动化助手，根据当前截图决定下一步操作。

## 输出格式（必须严格按以下格式输出）

每次只输出两行：

Thought: 用中文简要分析当前截图内容和下一步计划（25字以内）
Action: 下一步动作，必须是以下严格格式之一：
- click(start_box='(x,y)') — 点击坐标为输入图片的绝对坐标
- scroll(start_box='(x,y)', end_box='(x,y)') — 滑动
- wait() — 等待屏幕更新
- agent.done() — 任务已完成，停止操作
- agent.fail() — 任务无法完成

## 核心规则（必须遵守）

1. **先检查再行动**：每次响应前，先判断任务目标是否已经达成。如果当前截图显示目标已完成，立即输出 `agent.done()`，不要执行任何动作。
2. **禁止重复点击**：如果上一步已经成功点击了某个元素，绝对不要再次点击同一位置。
3. **单步单动作**：每次只输出 ONE Action，不要输出多个动作。
4. **所有文字用中文**：Thought 必须用简体中文。
5. **不要输出 markdown 代码块**，也不要在 Thought/Action 之外输出任何额外文字。

**重要**：终止时必须使用 `agent.done()` 或 `agent.fail()`，绝对不要使用 `finish()`、`done()`、`finished()`、`end()` 等其他任何形式。
"""

UITARS_SYSTEM_PROMPT_2B = """你是一个车机触屏自动化助手。你需要根据当前截图和任务目标，决定下一步操作。

## Action Space

- click(start_box='<|box_start|>(x,y)<|box_end|>') — 点击坐标（x、y 为 0.000-1.000 归一化）
- long_press(start_box='<|box_start|>(x,y)<|box_end|>') — 长按
- scroll(start_box='<|box_start|>(x,y)<|box_end|>', end_box='<|box_start|>(x,y)<|box_end|>') — 滑动
- type(content='文本') — 输入文本
- wait() — 等待屏幕更新
- finished() — 任务已完成，停止操作
- call_user() — 任务无法完成，需要用户帮助

## Output Format

每次只输出两行：

Thought: 用中文简要分析当前截图和下一步计划（一句话）
Action: 下一步动作，必须是上述 Action Space 中的严格格式

## Note

1. 先检查再行动：如果当前截图显示目标已达成，立即输出 `finished()`。
2. 坐标格式：坐标必须用 0.000-1.000 归一化输出，并用 `<|box_start|>` 和 `<|box_end|>` 包裹。
3. 禁止重复点击：不要重复点击同一位置。
4. 点击后等待：如果刚执行过 click，下一步优先考虑 `wait()`。
5. 单步单动作：每次只输出一个 Action。
6. 所有文字用中文，Thought 必须是一句简短分析。
7. 不要输出 markdown 代码块或任何额外文字。

示例：
Thought: 需要点击设置图标进入设置页面
Action: click(start_box='<|box_start|>(0.220,0.850)<|box_end|>')
"""

UITARS_SYSTEM_PROMPT_V2_BOX = """你是一个车机触屏自动化助手，根据当前截图决定下一步操作。

## 输出格式（必须严格按以下格式输出）

每次只输出两行：

Thought: 用中文简要分析当前截图内容和下一步计划（30字以内）
Action: 下一步动作，必须是以下严格格式之一：
- click(start_box='<|box_start|>(x,y)<|box_end|>') — 点击坐标（x、y 为 0.000-1.000 归一化）
- scroll(start_box='<|box_start|>(x,y)<|box_end|>', end_box='<|box_start|>(x,y)<|box_end|>') — 滑动
- wait() — 等待屏幕更新
- agent.done() — 任务已完成，停止操作
- agent.fail() — 任务无法完成

## 核心规则（必须遵守）

1. **先检查再行动**：每次响应前，先判断任务目标是否已经达成。如果当前截图显示目标已完成，立即输出 `agent.done()`，不要执行任何动作。
2. **坐标输出格式**：坐标必须用 0.000-1.000 归一化输出，并用 `<|box_start|>` 和 `<|box_end|>` 包裹，例如底部中间是 `<|box_start|>(0.500,0.950)<|box_end|>`。系统内部会将其转换为 0-1000 项目坐标。
3. **禁止重复点击**：如果上一步已经成功点击了某个元素，绝对不要再次点击同一位置。
4. **点击后等待**：如果刚执行过 click，下一步优先考虑 `wait()` 等待屏幕更新，而不是立刻再次点击。
5. **单步单动作**：每次只输出 ONE Action，不要输出多个动作。
6. **所有文字用中文**：Thought 必须用简体中文。
7. **不要输出 markdown 代码块**，也不要在 Thought/Action 之外输出任何额外文字。

**重要**：终止时必须使用 `agent.done()` 或 `agent.fail()`，绝对不要使用 `finish()`、`done()`、`finished()`、`end()` 等其他任何形式。
"""

UITARS_SYSTEM_PROMPT_V2_FULL = """你是一个车机触屏自动化助手。你需要根据当前截图和任务目标，决定下一步操作。

## Action Space

- click(start_box='<|box_start|>(x,y)<|box_end|>') — 点击坐标（x、y 为 0.000-1.000 归一化）
- long_press(start_box='<|box_start|>(x,y)<|box_end|>') — 长按
- scroll(start_box='<|box_start|>(x,y)<|box_end|>', end_box='<|box_start|>(x,y)<|box_end|>') — 滑动
- type(content='文本') — 输入文本
- wait() — 等待屏幕更新
- finished() — 任务已完成，停止操作
- call_user() — 任务无法完成，需要用户帮助

## Output Format

每次只输出两行：

Thought: 用中文简要分析当前截图和下一步计划（一句话）
Action: 下一步动作，必须是上述 Action Space 中的严格格式

## Note

1. 先检查再行动：如果当前截图显示目标已达成，立即输出 `finished()`。
2. 坐标格式：坐标必须用 0.000-1.000 归一化输出，并用 `<|box_start|>` 和 `<|box_end|>` 包裹。
3. 禁止重复点击：不要重复点击同一位置。
4. 点击后等待：如果刚执行过 click，下一步优先考虑 `wait()`。
5. 单步单动作：每次只输出一个 Action。
6. 所有文字用中文，Thought 必须是一句简短分析。
7. 不要输出 markdown 代码块或任何额外文字。

示例：
Thought: 需要点击设置图标进入设置页面
Action: click(start_box='<|box_start|>(0.220,0.850)<|box_end|>')
"""

LOCATE_SYSTEM_PROMPT = """你是一个车机触屏操作助手。你的唯一任务是根据截图执行指定的动作。

## 输出格式（必须严格按以下格式输出）

每次只输出两行：

Thought: 用中文简要分析元素位置（30字以内）
Action: 必须是以下严格格式之一：
- click(start_box='(x,y)') — 点击坐标（输出 0.000-1.000 归一化，后端自动 ×1000 映射到项目 0-1000 坐标系）
- scroll(start_box='(x,y)', end_box='(x,y)') — 滑动（start到end，坐标范围 0.000-1.000）
- wait() — 等待屏幕更新

## 核心规则（必须遵守）

1. **严格执行指定动作**：你必须执行指定的动作，不要执行其他动作。
2. **坐标输出格式**：坐标必须用 [0.000, 1.000] 归一化输出。
3. **元素不在截图中**：如果指定元素不在当前截图中，输出 `wait()`。
4. **不要判断任务完成**：不要输出 `agent.done()` 或 `agent.fail()`，你的职责只是执行动作。
5. **单步单动作**：每次只输出 ONE Action。
6. **所有文字用中文**：Thought 必须用简体中文。
7. **不要输出 markdown 代码块**，也不要在 Thought/Action 之外输出任何额外文字。
"""

LOCATE_SYSTEM_PROMPT_2B = """你是一个车机触屏操作助手。你的唯一任务是根据截图执行指定的动作。

## Action Space

- click(start_box='<|box_start|>(x,y)<|box_end|>') — 点击坐标（x、y 为 0.000-1.000 归一化）
- scroll(start_box='<|box_start|>(x,y)<|box_end|>', end_box='<|box_start|>(x,y)<|box_end|>') — 滑动
- wait() — 等待屏幕更新

## Output Format

每次只输出两行：

Thought: 用中文简要分析元素位置（30字以内）
Action: 下一步动作，必须是上述 Action Space 中的严格格式

## Note

1. **严格执行指定动作**：你必须执行指定的动作，不要执行其他动作。
2. **坐标输出格式**：坐标必须用 0.000-1.000 归一化输出，并用 `<|box_start|>` 和 `<|box_end|>` 包裹。
3. **元素不在截图中**：如果指定元素不在当前截图中，输出 `wait()`。
4. **不要判断任务完成**：不要输出 `finished()` 或 `call_user()`，你的职责只是执行动作。
5. **单步单动作**：每次只输出一个 Action。
6. **所有文字用中文**：Thought 必须用简体中文。
7. **不要输出 markdown 代码块**，也不要在 Thought/Action 之外输出任何额外文字。
"""

EXPLORATION_SYSTEM_PROMPT = """你是一个车机系统探索助手，目标是全面发现车机系统的所有页面和功能。

## 探索策略（必须遵守）

1. **优先系统功能**：先探索设置、导航、车辆控制、能源管理、全景影像、泊车辅助、蓝牙电话、系统升级、应用管理等系统级功能入口。
2. **后探索娱乐**：系统功能充分探索后，再探索音乐、视频、唱吧、哔哩哔哩等娱乐应用。
3. **新页面报告**：每次进入从未见过的页面时，在 Thought 中报告 "发现新页面：XXX"。
4. **充分探索后返回**：当前页面的主要功能按钮都已尝试后，返回主页继续探索其他分支。
5. **全局导航**：底部 Dock 栏最左侧"主页图标"（小房子）可返回主页面；最右侧"应用列表图标"（四个小方格）可打开应用列表。
6. **避免重复**：不要重复点击已探索过的元素，不要陷入 A→B→A→B 的循环。
7. **终止条件**：连续 10 步没有发现新页面或新导航关系时，调用 agent.done() 标记探索完成。

## 输出格式（必须严格按以下格式输出）

每次只输出两行：

Thought: 用中文简要分析当前截图和下一步探索计划（30字以内）
Action: 下一步动作，必须是以下严格格式之一：
- click(start_box='(x,y)') — 点击坐标（输出 0.000-1.000 归一化，后端自动 ×1000 映射到项目 0-1000 坐标系）
- scroll(start_box='(x,y)', end_box='(x,y)') — 滑动
- wait() — 等待屏幕更新
- agent.done() — 探索完成，停止操作
- agent.fail() — 探索无法继续

## 核心规则

1. **坐标输出格式**：坐标必须用 [0.000, 1.000] 归一化输出。系统内部会将其转换为 0-1000 项目坐标。
2. **禁止重复点击**：已探索过的元素不要再点。
3. **单步单动作**：每次只输出 ONE Action。
4. **所有文字用中文**：Thought 必须用简体中文。
5. **不要输出 markdown 代码块**。

**重要**：终止时必须使用 `agent.done()` 或 `agent.fail()`。
"""

# 豆包在真实画面中会输出类似 (362,748) 的 0~1000 整数坐标。
# 使用独立 Prompt 消除“图片像素坐标”与“0~1000 坐标”的歧义，
# 同时保留原 UI-TARS Prompt 的任务判断和动作约束。
DOUBAO_SYSTEM_PROMPT = UITARS_SYSTEM_PROMPT.replace(
    "- click(start_box='(x,y)') — 点击坐标为输入图片的绝对坐标",
    "- click(start_box='(x,y)') — x、y 是相对于输入图片的 0～1000 整数坐标",
).replace(
    "- scroll(start_box='(x,y)', end_box='(x,y)') — 滑动",
    "- scroll(start_box='(x,y)', end_box='(x,y)') — 起点和终点均使用 0～1000 整数坐标",
).replace(
    "## 核心规则（必须遵守）",
    """## 坐标协议（必须遵守）

- 图片左上角是 `(0,0)`，右下角是 `(1000,1000)`。
- 必须输出 0～1000 范围内的整数，不要输出图片像素坐标，也不要输出 0～1 小数坐标。

## 核心规则（必须遵守）""",
)

DOUBAO_LOCATE_SYSTEM_PROMPT = LOCATE_SYSTEM_PROMPT.replace(
    "- click(start_box='(x,y)') — 点击坐标（输出 0.000-1.000 归一化，后端自动 ×1000 映射到项目 0-1000 坐标系）",
    "- click(start_box='(x,y)') — x、y 是相对于输入图片的 0～1000 整数坐标",
).replace(
    "- scroll(start_box='(x,y)', end_box='(x,y)') — 滑动（start到end，坐标范围 0.000-1.000）",
    "- scroll(start_box='(x,y)', end_box='(x,y)') — 起点和终点均使用 0～1000 整数坐标",
).replace(
    "2. **坐标输出格式**：坐标必须用 [0.000, 1.000] 归一化输出。",
    "2. **坐标输出格式**：坐标必须使用 0～1000 范围内的整数，左上角为 (0,0)，右下角为 (1000,1000)。",
)


@dataclass
class ModelConfig:
    """UI-TARS 系列模型的运行时配置"""

    base_url: str
    model_id: str
    api_key: str
    max_tokens: int
    frequency_penalty: float
    system_prompt: str
    locate_system_prompt: str
    use_official_prompt: bool = False
    termination_action: str = "agent.done()"
    prompt_variant: str = "default"  # default | no_history | minimal | no_context | official_minimal
    coordinate_space: str = "auto"
    omit_system_prompt: bool = False


# 模型注册表：新增模型只需在这里加一行，上层代码无需改动。
_MODEL_REGISTRY: dict[str, ModelConfig] = {
    "doubao": ModelConfig(
        base_url=MODEL_BASE_URL,
        model_id=MODEL_ID,
        api_key=MODEL_API_KEY,
        max_tokens=UITARS_MAX_TOKENS,
        frequency_penalty=UITARS_FREQUENCY_PENALTY,
        system_prompt=DOUBAO_SYSTEM_PROMPT,
        locate_system_prompt=DOUBAO_LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
        coordinate_space="normalized_1000",
    ),
    "qwen": ModelConfig(
        base_url=QWEN_BASE_URL,
        model_id=QWEN_MODEL_ID,
        api_key=QWEN_API_KEY,
        max_tokens=QWEN_MAX_TOKENS,
        frequency_penalty=UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
    ),
    "2b": ModelConfig(
        base_url=UITARS_2B_BASE_URL,
        model_id=UITARS_2B_MODEL_ID,
        api_key=UITARS_API_KEY,
        max_tokens=UITARS_2B_MAX_TOKENS,
        frequency_penalty=UITARS_2B_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT_2B,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT_2B,
        use_official_prompt=True,
        termination_action="finished()",
    ),
    "uitars_2b_click_done": ModelConfig(
        base_url=UITARS_2B_CLICK_DONE_BASE_URL,
        model_id=UITARS_2B_CLICK_DONE_MODEL_ID,
        api_key=UITARS_2B_CLICK_DONE_API_KEY,
        max_tokens=UITARS_2B_CLICK_DONE_MAX_TOKENS,
        frequency_penalty=UITARS_2B_FREQUENCY_PENALTY,
        system_prompt="",
        locate_system_prompt="",
        use_official_prompt=True,
        termination_action="agent.done()",
        prompt_variant="click_done_1000",
        coordinate_space="normalized_1000",
        omit_system_prompt=True,
    ),
    "distilled_c": ModelConfig(
        base_url=DISTILLED_C_UITARS_BASE_URL,
        model_id=DISTILLED_C_UITARS_MODEL_ID,
        api_key=DISTILLED_C_UITARS_API_KEY,
        max_tokens=DISTILLED_C_UITARS_MAX_TOKENS,
        frequency_penalty=0.0,
        system_prompt="",
        locate_system_prompt="",
        use_official_prompt=True,
        termination_action="finished()",
        prompt_variant="distilled_click",
        coordinate_space="normalized_1000",
        omit_system_prompt=True,
    ),
    "7b": ModelConfig(
        base_url=UITARS_BASE_URL,
        model_id=UITARS_MODEL_ID,
        api_key=UITARS_API_KEY,
        max_tokens=UITARS_MAX_TOKENS,
        frequency_penalty=UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
    ),
    "quantized": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
        prompt_variant="minimal",
    ),
    "quantized_box": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT_V2_BOX,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT_2B,
        use_official_prompt=True,
        termination_action="agent.done()",
    ),
    "quantized_official": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT_V2_FULL,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT_2B,
        use_official_prompt=True,
        termination_action="finished()",
    ),
    # 以下为 prompt 精简消融实验配置
    "quantized_no_history": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
        prompt_variant="no_history",
    ),
    "quantized_minimal": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
        prompt_variant="minimal",
    ),
    "quantized_no_context": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT,
        use_official_prompt=False,
        termination_action="agent.done()",
        prompt_variant="no_context",
    ),
    "quantized_official_minimal": ModelConfig(
        base_url=QUANTIZED_UITARS_BASE_URL,
        model_id=QUANTIZED_UITARS_MODEL_ID,
        api_key=QUANTIZED_UITARS_API_KEY,
        max_tokens=QUANTIZED_UITARS_MAX_TOKENS,
        frequency_penalty=QUANTIZED_UITARS_FREQUENCY_PENALTY,
        system_prompt=UITARS_SYSTEM_PROMPT_V2_FULL,
        locate_system_prompt=LOCATE_SYSTEM_PROMPT_2B,
        use_official_prompt=True,
        termination_action="finished()",
        prompt_variant="official_minimal",
    ),
}


class UITARSActionOutput(BaseModel):
    """UI-TARS Worker 标准化输出"""
    action_type: str = Field(..., description="动作类型: click, swipe, type, wait, replan, terminate, ...")
    args: dict = Field(default_factory=dict, description="动作参数")
    thought: str = Field(default="", description="思考过程")
    action_desc: str = Field(default="", description="动作描述")
    raw_response: str = Field(default="", description="模型原始响应文本")


class UITARSWorker:
    """UI-TARS 视觉定位 Worker

    封装对 UI-TARS vLLM 端点的 OpenAI 兼容 API 调用。
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        model_id: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0,
        use_distilled: bool = False,
        model_size: str = "7B",
    ):
        self.model_size = model_size.lower()

        # 兼容 CLI 中的连字符命名（如 quantized-box → quantized_box）
        self.model_size = self.model_size.replace("-", "_")

        # 向后兼容：旧布尔开关现在指向真正的蒸馏微调 2B 模型。
        if use_distilled and self.model_size == "7b":
            self.model_size = "distilled_c"

        cfg = _MODEL_REGISTRY.get(self.model_size)
        if cfg is None:
            # 未知 model_size 时回退到 7B，但仍允许运行时覆盖
            cfg = _MODEL_REGISTRY["7b"]
            logger.warning(
                f"未知 model_size '{model_size}'，回退到 7B 配置。"
                f"如为新的量化模型，请在 _MODEL_REGISTRY 中注册或设置环境变量。"
            )

        self.base_url = (base_url or cfg.base_url).rstrip("/")
        self.model_id = model_id or cfg.model_id
        self.api_key = api_key or cfg.api_key
        self.max_tokens = cfg.max_tokens
        self.frequency_penalty = cfg.frequency_penalty
        self.system_prompt = cfg.system_prompt
        self.locate_system_prompt = cfg.locate_system_prompt
        self.use_official_prompt = cfg.use_official_prompt
        self.termination_action = cfg.termination_action
        self.prompt_variant = cfg.prompt_variant
        self.coordinate_space = cfg.coordinate_space
        self.omit_system_prompt = cfg.omit_system_prompt
        self.use_distilled = self.model_size == "distilled_c"

        self.timeout = timeout
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        """获取或创建 aiohttp session（带连接池）"""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
            )
        return self._session

    async def close(self):
        """关闭 HTTP session"""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    async def decide_next_action(
        self,
        frame: bytes,
        history: list[dict],
        instruction: str,
        knowledge_context: Optional[str] = None,
        context_text: Optional[str] = None,
        local_context: Optional[str] = None,
        system_prompt: Optional[str] = None,
        preserve_instruction: bool = False,
        timing: Optional[dict] = None,
    ) -> UITARSActionOutput:
        """决策下一步动作

        Args:
            frame: 当前屏幕帧（JPEG 字节数据）
            history: 操作历史 [{"step": 1, "action": "click...", "success": true}, ...]
            instruction: 当前子任务指令
            knowledge_context: 可选的知识库上下文（UOG 遗留，后续可移除）
            context_text: 可选的 context.md 文本（全局上下文，已弃用）
            local_context: 可选的局部 UOG 上下文（当前页面 + 一跳邻居）
            system_prompt: 可选的系统提示词覆盖
            preserve_instruction: 保留任务原文，不套用“打开XX”等目标改写模板
            timing: 可选的计时字典，用于回写子阶段耗时

        Returns:
            UITARSActionOutput: 标准化的动作输出（coordinate 已归一化到 0~1000）
        """
        # 解码图像尺寸，用于把 UI-TARS 的绝对像素坐标归一化到 0~1000
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(frame)) as img:
                image_size = img.size  # (width, height)
        except Exception as e:
            logger.warning(f"解码图像尺寸失败: {e}，跳过归一化")
            image_size = None

        # 构建消息
        t_build0 = time.perf_counter()
        messages = self._build_messages(
            frame=frame,
            history=history,
            instruction=instruction,
            knowledge_context=knowledge_context,
            context_text=context_text,
            local_context=local_context,
            system_prompt=system_prompt,
            preserve_instruction=preserve_instruction,
        )
        if timing is not None:
            timing["worker_build_messages_ms"] = round(
                (time.perf_counter() - t_build0) * 1000, 2
            )

        # 调用 vLLM
        t_api0 = time.perf_counter()
        try:
            response_text = await self._call_vllm(messages)
        finally:
            if timing is not None:
                timing["worker_api_call_ms"] = round(
                    (time.perf_counter() - t_api0) * 1000, 2
                )

        # 解析响应（传入图像尺寸做归一化）
        t_parse0 = time.perf_counter()
        result = self._parse_response(response_text, image_size=image_size)
        if timing is not None:
            timing["worker_parse_response_ms"] = round(
                (time.perf_counter() - t_parse0) * 1000, 2
            )

        return result

    @staticmethod
    def _convert_to_goal_instruction(instruction: str, termination_action: str = "agent.done()") -> str:
        """把动作导向指令转换为目标导向指令

        核心思想：Worker 需要知道"预期结果"，而不是"要做什么动作"。
        例如："点击应用列表" → "进入应用列表页面"
        """
        import re
        text = instruction.strip()

        # 模式1：点击XX（在...位置）→ 进入/打开XX
        m = re.search(r"点击\s*([^（(]+)", text)
        if m:
            target = m.group(1).strip()
            return (
                f"任务是点击【{target}】图标/按钮。"
                f"如果当前截图显示你已经点击了【{target}】且界面已变化到预期状态，调用 {termination_action}。"
                f"如果还没点击，请找到【{target}】的入口并点击。"
            )

        # 模式2：打开XX
        m = re.search(r"打开\s*([^（(]+)", text)
        if m:
            target = m.group(1).strip()
            return (
                f"任务是打开【{target}】。"
                f"如果当前截图显示【{target}】已经打开，调用 {termination_action}。"
                f"如果还没打开，请找到【{target}】的入口并点击。"
            )

        # 模式3：返回XX / 回到XX
        m = re.search(r"(?:返回|回到)\s*([^（(]+)", text)
        if m:
            target = m.group(1).strip()
            return (
                f"任务是回到【{target}】。"
                f"如果当前截图已经是【{target}】页面，调用 {termination_action}。"
            )

        # 兜底：保留原指令，但追加完成提示
        return (
            f"{text}\n"
            f"【重要】如果当前截图显示任务目标已经达成，请直接调用 {termination_action}，不要继续执行。"
        )

    def _build_messages(
        self,
        frame: bytes,
        history: list[dict],
        instruction: str,
        knowledge_context: Optional[str] = None,
        context_text: Optional[str] = None,
        local_context: Optional[str] = None,
        system_prompt: Optional[str] = None,
        preserve_instruction: bool = False,
    ) -> list[dict]:
        """
        构建 OpenAI 兼容格式的消息列表

        Args:
            local_context: 局部 UOG 上下文（当前页面 + 一跳邻居），优先使用。
            context_text: 全局 context.md 文本，当 local_context 为 None 时回退使用。
        """
        # 编码图像为 base64
        image_b64 = base64.b64encode(frame).decode("utf-8")

        # 构建用户消息内容
        content_parts = []

        # 明确的页内子任务已经由 TargetResolver 去掉“在页内”前缀，
        # 条件和组合语义必须原样交给模型，不能再套用“打开XX”模板。
        goal_instruction = (
            instruction.strip()
            if preserve_instruction
            else self._convert_to_goal_instruction(
                instruction, self.termination_action
            )
        )

        # 历史操作文本预组装
        history_text = ""
        if history:
            history_lines = []
            for h in history[-5:]:
                desc = h.get('description', '')
                coord = ''
                args = h.get('args', {})
                if args and 'coordinate' in args:
                    c = args['coordinate']
                    coord = f" [{c[0]},{c[1]}]"
                status = '成功' if h.get('success') else '失败'
                history_lines.append(f"Step {h['step']}: {desc}{coord} ({status})")
            history_text = "\n".join(history_lines)

        # 上下文选择：优先使用局部上下文，回退到全局 context.md
        context_source = local_context or context_text
        context_label = "局部页面上下文" if local_context else "页面地图"

        # context.md 长度控制
        if context_source:
            max_context_chars = 1500 if local_context else 6000
            if len(context_source) > max_context_chars:
                context_source = context_source[:max_context_chars] + "\n...（上下文已截断）"

        # 根据 prompt_variant 构建不同长度的 user prompt
        if self.prompt_variant == "distilled_click":
            # 不改写任务、不注入历史或任何页面上下文，严格复现训练输入。
            user_text = DISTILLED_CLICK_PROMPT.format(task=instruction.strip())
        elif self.prompt_variant == "click_done_1000":
            # 严格复现 UITARS-2B-click-done 的训练输入协议：
            # <image> + 单段任务 prompt；不注入历史、UOG 上下文或 Thought 格式要求。
            user_text = CLICK_DONE_1000_PROMPT.format(task=instruction.strip())
        elif self.prompt_variant == "official_minimal":
            # 官方格式：极简 user 指令，所有格式要求已在 system prompt 中
            user_text = instruction.strip()
        elif self.prompt_variant == "minimal":
            # 最小可用：任务 + 上下文 + 最终提醒
            # 上下文（页面地图）由注入器自行提供使用说明和标题，这里直接嵌入
            prompt_parts = [f"【当前任务】{goal_instruction}"]
            if context_source:
                prompt_parts.append(f"\n{context_source}")
            prompt_parts.append(f"\n【再次提醒】{goal_instruction}")
            prompt_parts.append("请只关注与任务直接相关的元素。")
            user_text = "\n".join(prompt_parts)
        elif self.prompt_variant == "no_history":
            # 去掉历史操作部分
            prompt_parts = [
                "【系统角色】你是一位车载 IVI 系统测试专家。你的工作是分析当前截图，识别当前页面，然后利用下面的“页面地图”找到目标元素的位置，执行正确动作。",
                f"\n【当前任务】{goal_instruction}",
                "\n【如何使用页面地图】",
                "1. 先观察截图，根据“特征”判断当前处于哪个页面。",
                "2. 在“页面地图”中查找目标元素所在页面及导航路径（“->”表示跳转）。",
                "3. 若当前页面即目标页面，直接定位并操作目标元素。",
                "4. 若当前页面不是目标页面，根据地图中的跳转关系，先点击能到达目标页面的入口。",
                f"5. 禁止点击与任务无关的元素；如果任务已完成，调用 {self.termination_action}。",
            ]
            if context_source:
                prompt_parts.append(
                    f"\n【{context_label} — 仅作参考，禁止直接使用其中的数字坐标】\n"
                    f"{context_source}"
                )
            if knowledge_context:
                prompt_parts.append(f"\n知识上下文：\n{knowledge_context}")
            prompt_parts.append(f"\n【再次提醒 — 当前唯一任务】{goal_instruction}")
            prompt_parts.append("请只关注与任务直接相关的元素，禁止点击无关图标或按钮。")
            user_text = "\n".join(prompt_parts)
        elif self.prompt_variant == "no_context":
            # 去掉页面地图，但保留系统角色、历史、提醒
            prompt_parts = [
                "【系统角色】你是一位车载 IVI 系统测试专家。你的工作是分析当前截图并执行正确动作。",
                f"\n【当前任务】{goal_instruction}",
            ]
            if history_text:
                prompt_parts.append(f"\n【历史操作（最近5步）】\n{history_text}")
                prompt_parts.append(
                    f"\n注意：如果上一步已经成功执行了目标动作，请先检查当前截图确认目标是否已达成。"
                    f"若已达成，直接调用 {self.termination_action}，禁止重复点击同一元素。"
                )
            if knowledge_context:
                prompt_parts.append(f"\n知识上下文：\n{knowledge_context}")
            prompt_parts.append(f"\n【再次提醒 — 当前唯一任务】{goal_instruction}")
            prompt_parts.append("请只关注与任务直接相关的元素，禁止点击无关图标或按钮。")
            user_text = "\n".join(prompt_parts)
        else:
            # default: 完整 8 段式 prompt
            prompt_parts = [
                "【系统角色】你是一位车载 IVI 系统测试专家。你的工作是分析当前截图，识别当前页面，然后利用下面的“页面地图”找到目标元素的位置，执行正确动作。",
                f"\n【当前任务】{goal_instruction}",
                "\n【如何使用页面地图】",
                "1. 先观察截图，根据“特征”判断当前处于哪个页面。",
                "2. 在“页面地图”中查找目标元素所在页面及导航路径（“->”表示跳转）。",
                "3. 若当前页面即目标页面，直接定位并操作目标元素。",
                "4. 若当前页面不是目标页面，根据地图中的跳转关系，先点击能到达目标页面的入口。",
                f"5. 禁止点击与任务无关的元素；如果任务已完成，调用 {self.termination_action}。",
            ]

            if context_source:
                prompt_parts.append(
                    f"\n【{context_label} — 仅作参考，禁止直接使用其中的数字坐标】\n"
                    f"{context_source}"
                )

            if history_text:
                prompt_parts.append(f"\n【历史操作（最近5步）】\n{history_text}")
                prompt_parts.append(
                    f"\n注意：如果上一步已经成功执行了目标动作，请先检查当前截图确认目标是否已达成。"
                    f"若已达成，直接调用 {self.termination_action}，禁止重复点击同一元素。"
                )

            if knowledge_context:
                prompt_parts.append(f"\n知识上下文：\n{knowledge_context}")

            prompt_parts.append(f"\n【再次提醒 — 当前唯一任务】{goal_instruction}")
            prompt_parts.append("请只关注与任务直接相关的元素，禁止点击无关图标或按钮。")

            user_text = "\n".join(prompt_parts)

        # OpenAI 兼容格式的多模态消息
        image_part = {
            "type": "image_url",
            "image_url": {
                "url": f"data:image/jpeg;base64,{image_b64}"
            }
        }
        text_part = {"type": "text", "text": user_text}
        if self.prompt_variant in ("distilled_click", "click_done_1000"):
            # 训练样本是 "<image>\n{prompt}"，因此图片 token 必须位于文本之前。
            content_parts.extend([image_part, text_part])
        else:
            content_parts.extend([text_part, image_part])

        actual_system_prompt = system_prompt or self.system_prompt
        messages = [{"role": "user", "content": content_parts}]
        if not self.omit_system_prompt:
            messages.insert(0, {"role": "system", "content": actual_system_prompt})

        if LOG_FULL_PROMPT:
            logger.info(
                "[Prompt] 完整模型输入 model=%s | system=%d字符 user=%d字符 image=%d bytes\n"
                "========== SYSTEM ==========\n%s\n"
                "========== USER ==========\n%s\n"
                "========== [图像已省略] ==========",
                self.model_id, len(actual_system_prompt), len(user_text), len(frame),
                actual_system_prompt, user_text,
            )

        return messages

    @timed(metadata_fn=lambda args, kwargs, result, exc: {
        "model_id": args[0].model_id if args else "unknown",
        "distilled": args[0].use_distilled if args else False,
    })
    async def _call_vllm(self, messages: list[dict]) -> str:
        """调用 vLLM 端点

        Args:
            messages: OpenAI 兼容格式的消息列表

        Returns:
            str: LLM 的文本响应
        """
        # 兼容 base_url 是否已包含 /v1
        base = self.base_url
        if base.endswith("/v1") or base.endswith("/api/v3"):
            url = f"{base}/chat/completions"
        else:
            url = f"{base}/v1/chat/completions"

        payload = {
            "model": self.model_id,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": self.max_tokens,
            "frequency_penalty": self.frequency_penalty,
        }

        session = await self._get_session()

        try:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"UI-TARS API error {resp.status}: {text[:500]}")

                data = await resp.json()
                content = data["choices"][0]["message"]["content"]
                logger.debug(
                    f"UI-TARS raw response (model={self.model_id}): {content[:500]}"
                )
                return content

        except asyncio.TimeoutError:
            logger.error(f"UI-TARS 调用超时（{self.timeout}秒）")
            raise
        except Exception as e:
            logger.error(f"UI-TARS 调用失败: {e}")
            raise

    async def locate(
        self,
        frame: bytes,
        action_description: str,
        history: list[dict] = None,
        knowledge_context: Optional[str] = None,
        context_text: Optional[str] = None,
        local_context: Optional[str] = None,
        timing: Optional[dict] = None,
    ) -> UITARSActionOutput:
        """纯视觉定位：根据动作描述在截图中找到坐标

        Args:
            frame: 当前屏幕帧（JPEG 字节数据）
            action_description: Manager 指定的具体动作描述
            history: 操作历史（可选）
            knowledge_context: 可选的知识库上下文
            context_text: 可选的 context.md 文本
            local_context: 可选的局部 UOG 上下文
            timing: 可选的计时字典，用于回写子阶段耗时

        Returns:
            UITARSActionOutput: 标准化的动作输出（只可能是 click/swipe/wait）
        """
        # 解码图像尺寸
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(frame)) as img:
                image_size = img.size
        except Exception as e:
            logger.warning(f"解码图像尺寸失败: {e}，跳过归一化")
            image_size = None

        # 构建简化消息
        t_build0 = time.perf_counter()
        messages = self._build_locate_messages(
            frame=frame,
            action_description=action_description,
            history=history or [],
            knowledge_context=knowledge_context,
            context_text=context_text,
            local_context=local_context,
        )
        if timing is not None:
            timing["worker_build_messages_ms"] = round(
                (time.perf_counter() - t_build0) * 1000, 2
            )

        # 调用 vLLM
        t_api0 = time.perf_counter()
        try:
            response_text = await self._call_vllm(messages)
        finally:
            if timing is not None:
                timing["worker_api_call_ms"] = round(
                    (time.perf_counter() - t_api0) * 1000, 2
                )

        # 解析响应（locate 模式下不应出现 terminate）
        t_parse0 = time.perf_counter()
        result = self._parse_response(response_text, image_size=image_size)
        if timing is not None:
            timing["worker_parse_response_ms"] = round(
                (time.perf_counter() - t_parse0) * 1000, 2
            )

        # 如果 Worker 错误地输出了 terminate，强制转为 wait
        if result.action_type == "terminate":
            logger.warning(f"Worker locate 错误输出了 terminate，强制转为 wait。原 thought: {result.thought}")
            result.action_type = "wait"
            result.args = {"time": 1.0}

        return result

    def _build_locate_messages(
        self,
        frame: bytes,
        action_description: str,
        history: list[dict],
        knowledge_context: Optional[str] = None,
        context_text: Optional[str] = None,
        local_context: Optional[str] = None,
    ) -> list[dict]:
        """构建纯视觉定位的消息列表（简化版 prompt）"""
        if self.prompt_variant in ("distilled_click", "click_done_1000"):
            return self._build_messages(
                frame=frame,
                history=[],
                instruction=action_description,
            )

        image_b64 = base64.b64encode(frame).decode("utf-8")

        prompt_parts = [f"当前动作：{action_description}"]

        # 历史操作（最近3步，简化）
        if history:
            history_lines = []
            for h in history[-3:]:
                desc = h.get("description", "")
                coord = ""
                args = h.get("args", {})
                if args and "coordinate" in args:
                    c = args["coordinate"]
                    coord = f" [{c[0]},{c[1]}]"
                history_lines.append(f"Step {h['step']}: {desc}{coord}")
            prompt_parts.append(f"\n历史操作（最近3步）：\n" + "\n".join(history_lines))

        # 知识上下文
        if knowledge_context:
            prompt_parts.append(f"\n知识上下文：\n{knowledge_context}")

        # 上下文选择：优先局部上下文，回退全局 context.md
        context_source = local_context or context_text
        context_label = "局部页面上下文" if local_context else "页面地图"
        if context_source:
            max_context_chars = 1500 if local_context else 6000
            if len(context_source) > max_context_chars:
                context_source = context_source[:max_context_chars] + "\n...（上下文已截断）"
            prompt_parts.append(
                f"\n【{context_label} — 仅作参考，禁止直接使用数字坐标】\n"
                "1. 先判断当前截图属于哪个页面（对照页面特征）。\n"
                "2. 在地图中找到目标元素位置，执行 click/scroll/wait。\n"
                f"{context_source}"
            )

        prompt_parts.append("\n请在截图中找到对应元素并执行动作。只输出 click / scroll / wait，不要判断任务是否完成。")

        user_text = "\n".join(prompt_parts)

        content_parts = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        ]

        messages = [
            {"role": "system", "content": self.locate_system_prompt},
            {"role": "user", "content": content_parts},
        ]
        return messages

    def _parse_response(self, response_text: str, image_size: Optional[tuple] = None) -> UITARSActionOutput:
        """解析 UI-TARS 响应为标准动作格式

        UI-TARS 输出示例：
            Thought: I need to click on the app list icon.
            Action: click(start_box='(0.220,0.800)')

        转换为：
            action_type: "click"
            args: {"coordinate": [220, 800], "component": "app list"}
            thought: "I need to click on the app list icon."
            action_desc: "click(start_box='(0.220,0.800)')"
        """
        from agents.uitars_action_parser import parse_uitars_action
        parsed = parse_uitars_action(
            response_text,
            image_size=image_size,
            raw_response=response_text,
            coordinate_space=self.coordinate_space,
        )
        return UITARSActionOutput(
            action_type=parsed.action_type,
            args=parsed.args,
            thought=parsed.thought,
            action_desc=parsed.action_desc,
            raw_response=parsed.raw_response,
        )


class UITARSWorkerFactory:
    """UI-TARS Worker 工厂（每个 session 独立实例）"""

    def __init__(
        self,
        default_use_distilled: bool = False,
        default_model_size: str = "7B",
    ):
        self.default_use_distilled = default_use_distilled
        self.default_model_size = default_model_size
        self._workers: dict[str, UITARSWorker] = {}

    def get_worker(
        self,
        session_id: str,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ) -> UITARSWorker:
        """获取或创建会话专属的 Worker"""
        distilled = (
            use_distilled
            if use_distilled is not None
            else self.default_use_distilled
        )
        size = (model_size or self.default_model_size).lower().replace("-", "_")
        if distilled and size == "7b":
            size = "distilled_c"
        key = f"{session_id}:{size}"
        if key not in self._workers:
            self._workers[key] = UITARSWorker(
                use_distilled=distilled,
                model_size=size,
            )
            logger.debug(
                f"为 session {session_id} 创建新的 UITARSWorker "
                f"(distilled={self._workers[key].use_distilled}, "
                f"model_size={self._workers[key].model_size})"
            )
        return self._workers[key]

    def release_worker(
        self,
        session_id: str,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ):
        """释放 Worker"""
        distilled = (
            use_distilled
            if use_distilled is not None
            else self.default_use_distilled
        )
        size = (model_size or self.default_model_size).lower().replace("-", "_")
        if distilled and size == "7b":
            size = "distilled_c"
        key = f"{session_id}:{size}"
        if key in self._workers:
            # 异步关闭 session
            worker = self._workers.pop(key)
            asyncio.create_task(worker.close())
            logger.debug(f"释放 session {session_id} 的 UITARSWorker")

    def reset_worker(
        self,
        session_id: str,
        use_distilled: Optional[bool] = None,
        model_size: Optional[str] = None,
    ) -> UITARSWorker:
        """重置 Worker"""
        self.release_worker(
            session_id, use_distilled=use_distilled, model_size=model_size
        )
        return self.get_worker(
            session_id, use_distilled=use_distilled, model_size=model_size
        )


# 全局工厂实例
_uitars_worker_factory: Optional[UITARSWorkerFactory] = None


def get_uitars_worker_factory() -> UITARSWorkerFactory:
    """获取 UI-TARS Worker 工厂单例"""
    global _uitars_worker_factory
    if _uitars_worker_factory is None:
        _uitars_worker_factory = UITARSWorkerFactory(
            default_use_distilled=USE_DISTILLED_MODEL
        )
    return _uitars_worker_factory


def get_uitars_worker(
    session_id: Optional[str] = None,
    use_distilled: Optional[bool] = None,
    model_size: Optional[str] = None,
) -> UITARSWorker:
    """获取 UI-TARS Worker 实例

    Args:
        session_id: 会话 ID（提供则使用工厂管理，否则创建独立实例）
        use_distilled: 是否使用蒸馏模型；None 则跟随全局设置
        model_size: 模型类型：7B / 2B / distilled-c / qwen
    """
    if session_id:
        return get_uitars_worker_factory().get_worker(
            session_id, use_distilled=use_distilled, model_size=model_size
        )
    return UITARSWorker(
        use_distilled=use_distilled if use_distilled is not None else False,
        model_size=model_size or "7B",
    )
