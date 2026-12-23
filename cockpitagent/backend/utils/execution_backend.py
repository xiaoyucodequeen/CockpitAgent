"""执行后端抽象层

提供 ExecutionBackend 抽象类，支持：
- PhysicalBackend: 物理机械臂执行（通过 WebSocket）
- OracleBackend: 仿真执行（假设 100% 成功）

消融实验中使用：
- B4/B3/B6/B1 (物理): execution_mode="physical"
- B5 (Oracle): execution_mode="oracle"

噪声注入（实验2）：
- physical 模式下，noise_level_mm 控制坐标偏移
"""
import asyncio
import json
import logging
import random
import uuid
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


class ExecutionBackend:
    """执行后端抽象基类"""

    async def execute(
        self,
        action: dict,
        step_number: int = 0,
        session_id: Optional[str] = None,
        connection_manager = None,
        operation_manager = None,
    ) -> Tuple[bool, Optional[str]]:
        """执行动作

        Args:
            action: 动作字典 {action_type, args, thought, action_desc}
            step_number: 步骤编号
            session_id: 会话 ID
            connection_manager: WebSocket 连接管理器
            operation_manager: 操作管理器

        Returns:
            (success, error_message)
        """
        raise NotImplementedError


class PhysicalBackend(ExecutionBackend):
    """物理执行后端（机械臂）

    通过 WebSocket 向控制 agent 发送命令。
    支持噪声注入：在坐标上添加随机偏移。
    支持 ROI 安全约束：拒绝点击屏幕区域外的坐标。
    """

    def __init__(
        self,
        noise_level_mm: int = 0,
        roi_bbox: Optional[Tuple[int, int, int, int]] = None,
    ):
        """
        Args:
            noise_level_mm: 噪声等级（毫米），0 表示无噪声
            roi_bbox: 屏幕 ROI (x, y, w, h) in 4000x3000 坐标系，None 表示不限制
        """
        self.noise_level_mm = noise_level_mm
        self.roi_bbox = roi_bbox  # (x, y, w, h)

    async def execute(
        self,
        action: dict,
        step_number: int = 0,
        session_id: Optional[str] = None,
        connection_manager = None,
        operation_manager = None,
    ) -> Tuple[bool, Optional[str]]:
        action_type = action["action_type"]
        args = action.get("args", {})

        try:
            if action_type == "click":
                return await self._execute_click(
                    args, connection_manager, operation_manager
                )
            elif action_type == "swipe":
                return await self._execute_swipe(
                    args, connection_manager, operation_manager
                )
            elif action_type == "wait":
                duration = args.get("time", 1.0)
                await asyncio.sleep(duration)
                return True, None
            elif action_type in ("check", "replan"):
                text = args.get("text", "")
                logger.info(f"记录: {action_type} - {text}")
                return True, None
            elif action_type == "brake":
                return await self._execute_brake(
                    args, connection_manager, operation_manager
                )
            elif action_type == "left_turn_signal":
                return await self._execute_turn_signal(
                    "left", connection_manager, operation_manager
                )
            elif action_type == "right_turn_signal":
                return await self._execute_turn_signal(
                    "right", connection_manager, operation_manager
                )
            elif action_type == "type":
                return False, "type 操作需要特殊处理，请在调用方实现"
            else:
                return False, f"未知动作类型: {action_type}"

        except Exception as e:
            logger.error(f"执行动作失败: {e}", exc_info=True)
            return False, str(e)

    async def _execute_click(self, args, connection_manager, operation_manager) -> Tuple[bool, Optional[str]]:
        coordinate = args.get("coordinate")
        component = args.get("component", "UI element")

        if not coordinate:
            return False, "click 操作缺少 coordinate"

        # 坐标转换：1000x1000 -> 4000x3000（机械臂坐标系）
        x = int(coordinate[0] * 4)
        y = int(coordinate[1] * 3)

        # 噪声注入（实验2）
        if self.noise_level_mm > 0:
            # 将 mm 转换为像素偏移（假设 1mm ≈ 4px @ 4000x3000）
            pixel_noise = self.noise_level_mm * 4
            x += int(random.uniform(-pixel_noise, pixel_noise))
            y += int(random.uniform(-pixel_noise, pixel_noise))

        # ROI 安全约束：拒绝屏幕区域外的点击
        if self.roi_bbox:
            rx, ry, rw, rh = self.roi_bbox
            if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
                logger.error(
                    f"[ROI-Safety] 拒绝越界点击: {component} "
                    f"归一化坐标=({coordinate[0]}, {coordinate[1]}) -> 机械臂=({x}, {y}), "
                    f"ROI=({rx}, {ry}, {rx+rw}, {ry+rh})"
                )
                return False, f"点击坐标 ({x}, {y}) 超出屏幕 ROI 范围"

        # 全局边界限制（硬约束）
        x = max(0, min(4000, x))
        y = max(0, min(3000, y))

        if self.noise_level_mm > 0:
            logger.info(f"噪声注入: coordinate({coordinate[0]}, {coordinate[1]}) -> robot({x}, {y}) [noise={self.noise_level_mm}mm]")

        logger.info(f"执行点击: {component} at ({x}, {y})")

        # 发送前端可视化
        x_960 = int(coordinate[0] * 0.96)
        y_720 = int(coordinate[1] * 0.72)
        viz_message = {
            "type": "operation_click",
            "data": {"x_960": x_960, "y_720": y_720, "component": component}
        }
        await connection_manager.broadcast(json.dumps(viz_message))

        # 执行点击
        operation_id = str(uuid.uuid4())
        operation_manager.create_operation(operation_id)
        message = f"CLICK:{x},{y}:{operation_id}"
        success = await connection_manager.broadcast_to_agents(message)

        if not success:
            return False, "没有可用的 agent 连接"

        result = await operation_manager.wait_for_operation(operation_id)
        return result["success"], None if result["success"] else result.get("message", "点击操作失败")

    async def _execute_swipe(self, args, connection_manager, operation_manager) -> Tuple[bool, Optional[str]]:
        coordinate = args.get("coordinate", [500, 500])
        direction = args.get("direction", "down")

        x = int(coordinate[0] * 4)
        y = int(coordinate[1] * 3)

        # ROI 安全约束
        if self.roi_bbox:
            rx, ry, rw, rh = self.roi_bbox
            if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
                logger.error(
                    f"[ROI-Safety] 拒绝越界滑动: 起点=({x}, {y}), ROI=({rx}, {ry}, {rx+rw}, {ry+rh})"
                )
                return False, f"滑动起点 ({x}, {y}) 超出屏幕 ROI 范围"

        logger.info(f"执行滑动: 从 ({x}, {y}) 向 {direction}")

        # 前端可视化
        start_x_960 = int(coordinate[0] * 0.96)
        start_y_720 = int(coordinate[1] * 0.72)
        # 滑动距离：车机屏幕 4000x3000，800 像素约占宽度 20%
        # 关键不是距离而是速度——滑动后快速离开屏幕才能触发翻页
        swipe_distance = 800
        direction_offsets = {
            "up": (0, -swipe_distance),
            "down": (0, swipe_distance),
            "left": (-swipe_distance, 0),
            "right": (swipe_distance, 0)
        }
        offset_x, offset_y = direction_offsets.get(direction, (0, swipe_distance))
        viz_message = {
            "type": "operation_swipe",
            "data": {
                "start_x_960": start_x_960,
                "start_y_720": start_y_720,
                "end_x_960": start_x_960 + offset_x,
                "end_y_720": start_y_720 + offset_y,
                "direction": direction
            }
        }
        await connection_manager.broadcast(json.dumps(viz_message))

        operation_id = str(uuid.uuid4())
        operation_manager.create_operation(operation_id)
        # v2: 消息中加入滑动距离，agent 不再使用固定默认值
        message = f"SWIPE_DIRECTION:{x},{y},{direction},{swipe_distance}:{operation_id}"
        success = await connection_manager.broadcast_to_agents(message)

        if not success:
            return False, "没有可用的 agent 连接"

        result = await operation_manager.wait_for_operation(operation_id)
        return result["success"], None if result["success"] else result.get("message", "滑动操作失败")

    async def _execute_brake(self, args, connection_manager, operation_manager) -> Tuple[bool, Optional[str]]:
        brake_type = args.get("brake_type", "hard")
        if brake_type not in ["hard", "soft"]:
            return False, f"无效的刹车类型: {brake_type}"

        command = "BOTTOM_MOTOR_HARD_BRAKE" if brake_type == "hard" else "BOTTOM_MOTOR_SOFT_BRAKE"
        logger.info(f"执行刹车: {brake_type} ({command})")

        operation_id = str(uuid.uuid4())
        operation_manager.create_operation(operation_id)
        message = f"SERIAL_COMMAND:{command}:{operation_id}"
        success = await connection_manager.broadcast_to_agents(message)

        if not success:
            return False, "没有可用的 agent 连接"

        result = await operation_manager.wait_for_operation(operation_id, timeout=10.0)
        return result["success"], None if result["success"] else result.get("message", "刹车操作失败")

    async def _execute_turn_signal(self, direction: str, connection_manager, operation_manager) -> Tuple[bool, Optional[str]]:
        command = "LEFT_MOTOR_LEVER_LEFT_LIGHT_ON" if direction == "left" else "LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON"
        logger.info(f"执行: 打开{'左' if direction == 'left' else '右'}转向灯")

        operation_id = str(uuid.uuid4())
        operation_manager.create_operation(operation_id)
        message = f"SERIAL_COMMAND:{command}:{operation_id}"
        success = await connection_manager.broadcast_to_agents(message)

        if not success:
            return False, "没有可用的 agent 连接"

        result = await operation_manager.wait_for_operation(operation_id, timeout=10.0)
        return result["success"], None if result["success"] else result.get("message", f"转向灯操作失败")


class OracleBackend(ExecutionBackend):
    """Oracle 执行后端（仿真模式）

    不调用物理机械臂，假设所有动作 100% 成功。
    用于 B5 baseline（消除物理执行层的影响）。
    """

    def __init__(self, delay_sec: float = 0.5):
        """
        Args:
            delay_sec: 模拟执行延迟（秒）
        """
        self.delay_sec = delay_sec

    async def execute(
        self,
        action: dict,
        step_number: int,
        session_id: Optional[str],
        connection_manager,
        operation_manager,
    ) -> Tuple[bool, Optional[str]]:
        action_type = action.get("action_type", "")
        args = action.get("args", {})

        # 模拟执行延迟
        await asyncio.sleep(self.delay_sec)

        if action_type == "click":
            coordinate = args.get("coordinate", [0, 0])
            component = args.get("component", "UI element")
            # 统一缩放为 robot frame (4000x3000)，与 PhysicalBackend 一致
            robot_x = int(coordinate[0] * 4)
            robot_y = int(coordinate[1] * 3)
            logger.info(
                f"[Oracle] 模拟点击: {component} at "
                f"robot=({robot_x}, {robot_y}) normalized=({coordinate[0]}, {coordinate[1]})"
            )
            return True, None

        elif action_type == "swipe":
            coordinate = args.get("coordinate", [500, 500])
            direction = args.get("direction", "down")
            robot_x = int(coordinate[0] * 4)
            robot_y = int(coordinate[1] * 3)
            logger.info(
                f"[Oracle] 模拟滑动: 从 robot=({robot_x}, {robot_y}) 向 {direction} "
                f"normalized=({coordinate[0]}, {coordinate[1]})"
            )
            return True, None

        elif action_type == "wait":
            duration = args.get("time", 1.0)
            logger.info(f"[Oracle] 模拟等待: {duration}秒")
            await asyncio.sleep(duration)
            return True, None

        elif action_type in ("check", "replan"):
            text = args.get("text", "")
            logger.info(f"[Oracle] 记录: {action_type} - {text}")
            return True, None

        elif action_type == "brake":
            brake_type = args.get("brake_type", "hard")
            logger.info(f"[Oracle] 模拟刹车: {brake_type}")
            return True, None

        elif action_type in ("left_turn_signal", "right_turn_signal"):
            logger.info(f"[Oracle] 模拟转向灯: {action_type}")
            return True, None

        elif action_type == "type":
            text = args.get("text", "")
            logger.info(f"[Oracle] 模拟输入: {text}")
            return True, None

        elif action_type == "terminate":
            status = args.get("status", "success")
            logger.info(f"[Oracle] 模拟终止: {status}")
            return True, None

        else:
            logger.warning(f"[Oracle] 未知动作类型: {action_type}")
            return True, None  # Oracle 模式下未知动作也返回成功
