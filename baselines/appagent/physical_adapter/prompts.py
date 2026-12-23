"""Click-only prompt variants that retain AppAgent's reasoning structure."""

from __future__ import annotations

import ast
import re
from pathlib import Path


def _load_upstream_template(name: str) -> str:
    """Read a literal prompt from upstream without importing/executing it."""

    path = Path(__file__).resolve().parents[1] / "upstream" / "scripts" / "prompts.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            if isinstance(value, str):
                return value
    raise RuntimeError(f"upstream AppAgent prompt {name!r} was not found")


UPSTREAM_REFLECT_TEMPLATE = _load_upstream_template("self_explore_reflect_template")


def _without_stale_numeric_tags(summary: str) -> str:
    """Remove frame-local label references before showing history on a new frame."""

    value = re.sub(
        r"\b(?:label(?:ed|led)?|tag(?:ged)?)\s*(?:with\s*)?['\"]?\d+['\"]?",
        "previous-frame label",
        summary,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"(?:编号|标签|标号)\s*['\"]?\d+['\"]?", "上一帧编号", value)
    return re.sub(r"\btap\(\s*\d+\s*\)", "the previous tap", value, flags=re.IGNORECASE)


CLICK_ONLY_EXPLORE_TEMPLATE = """You are an agent that is trained to complete certain tasks on an in-vehicle infotainment screen. You will be given a screenshot of the screen. The interactive UI elements on the screenshot are labeled with numeric tags starting from 1.

Numeric tags are temporary and are regenerated for every new screenshot. Never reuse a tag from past actions; choose only from what the current screenshot shows. Before tapping anything, check whether the current screen already satisfies the task. If it does, output FINISH.

You can call the following function to interact with those labeled elements:

1. tap(n)
This function physically taps a UI element shown on the screen using a robotic arm.
"n" is the numeric tag assigned to the UI element. For example, output tap(5), not tap(element=5).

The task you need to complete is to <task_description>. Your past actions to proceed with this task are summarized as follows: <last_act>
Now, given the following labeled screenshot, think and call the function needed to proceed with the task.
Your output must contain four parts in exactly this format:
Observation: <Describe what you observe in the image>
Thought: <To complete the given task, what is the next step I should do>
Action: <Call tap with one valid numeric tag. If you believe the task is completed or there is nothing to be done, output FINISH. Do not output any other action.>
Summary: <Summarize your past actions along with your latest action in one or two sentences. Do not include the numeric tag in your summary>
You can only take one action at a time."""


def build_explore_prompt(task_description: str, last_action: str) -> str:
    return (
        CLICK_ONLY_EXPLORE_TEMPLATE.replace("<task_description>", task_description)
        .replace("<last_act>", _without_stale_numeric_tags(last_action))
    )


def build_reflection_prompt(element_index: int, task_description: str, last_action: str) -> str:
    # The official reflection policy is reused verbatim; only the action token
    # is fixed to tapping because no other physical action is exposed.
    return (
        UPSTREAM_REFLECT_TEMPLATE.replace("<action>", "tapping")
        .replace("<ui_element>", str(element_index))
        .replace("<task_desc>", task_description)
        .replace("<last_act>", last_action)
    )


CLICK_ONLY_TASK_TEMPLATE = """You are an agent that performs tasks on an in-vehicle infotainment screen. Interactive UI elements are labeled with numeric tags starting from 1, with each tag placed at the element center.

Numeric tags are temporary and are regenerated for every new screenshot. A tag mentioned in past actions is invalid on the current screenshot. Determine the current state from the current screenshot only. Before tapping anything, check whether the requested task is already satisfied; if it is, output FINISH.

You can call only these functions:
1. tap(n) - physically tap the labeled UI element whose numeric tag is n. For example: tap(5).
2. grid() - request a grid overlay only when the desired target has no numeric tag. This does not operate the vehicle; it only changes visual grounding for the next decision.

<ui_document>
The task you need to complete is to <task_description>. Your past actions are summarized as follows: <last_act>
Return exactly:
Observation: <Describe what you observe>
Thought: <State the next step>
Action: <tap(n), grid(), or FINISH; no other action is allowed>
Summary: <Summarize past actions and the latest decision without numeric tags>
You can take only one action at a time."""


CLICK_ONLY_GRID_TEMPLATE = """You are an agent performing a task on an in-vehicle infotainment screen. The screenshot is overlaid by a numbered grid.

Grid numbers are temporary and apply only to the current screenshot. Before tapping anything, check whether the current screen already satisfies the task; if it does, output FINISH.

You can call only:
tap(area: int, subarea: str)
The subarea must be one of center, top-left, top, top-right, left, right, bottom-left, bottom, or bottom-right. This selects one physical tap point inside the grid area.

The task is to <task_description>. Your past actions are: <last_act>
Return exactly:
Observation: <Describe what you observe>
Thought: <State the next step>
Action: <tap(area, \"subarea\") or FINISH; no other action is allowed>
Summary: <Summarize past actions and the latest decision without grid numbers>
You can take only one action at a time."""


def build_task_prompt(
    task_description: str,
    last_action: str,
    ui_documentation: str,
) -> str:
    docs = ""
    if ui_documentation:
        docs = (
            "You have access to AppAgent documentation describing UI element functionality. "
            "Prioritize documented elements when relevant:\n" + ui_documentation
        )
    return (
        CLICK_ONLY_TASK_TEMPLATE.replace("<ui_document>", docs)
        .replace("<task_description>", task_description)
        .replace("<last_act>", _without_stale_numeric_tags(last_action))
    )


def build_grid_prompt(task_description: str, last_action: str) -> str:
    return (
        CLICK_ONLY_GRID_TEMPLATE.replace("<task_description>", task_description)
        .replace("<last_act>", _without_stale_numeric_tags(last_action))
    )
