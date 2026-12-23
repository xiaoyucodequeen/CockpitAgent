"""Control Agent for autonomous driving testing platform.

This module handles:
- WebSocket communication with the backend server
- Serial port communication for CAN bus
- Camera frame capture and streaming
- Robot operations (click, double-click, swipe)
- Audio playback
"""

import asyncio
import base64
import json
import logging
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

import cv2
import serial
import serial.tools.list_ports
import websockets
from websockets.client import ClientConnection

# ============================================================================
# Configuration
# ============================================================================

# Environment-based configuration
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
WEBSOCKET_URL = os.getenv("WEBSOCKET_URL", "ws://localhost:8081/ws")
ROBOT_IP = os.getenv("ROBOT_IP", "127.0.0.1")
ROBOT_PORT = int(os.getenv("ROBOT_PORT", "29999"))

# Camera settings
CAMERA_WIDTH = int(os.getenv("CAMERA_WIDTH", "4000"))
CAMERA_HEIGHT = int(os.getenv("CAMERA_HEIGHT", "3000"))
FRAME_WIDTH = int(os.getenv("FRAME_WIDTH", "1280"))
FRAME_HEIGHT = int(os.getenv("FRAME_HEIGHT", "960"))
JPEG_QUALITY = int(os.getenv("JPEG_QUALITY", "85"))
TARGET_FPS = int(os.getenv("TARGET_FPS", "30"))
FRAME_INTERVAL = 1.0 / TARGET_FPS

# Serial settings
SERIAL_BAUD_RATE = int(os.getenv("SERIAL_BAUD_RATE", "115200"))

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

# Log startup configuration
logger.info(f"WebSocket URL: {WEBSOCKET_URL}")
logger.info(f"Robot IP: {ROBOT_IP}, Port: {ROBOT_PORT}")

# ============================================================================
# Constants - Message Formats
# ============================================================================

# WebSocket message types
MSG_FRAME = "FRAME"
MSG_AGENT_CONNECT = "AGENT_CONNECT"
MSG_AGENT_CONNECTED = "AGENT_CONNECTED"
MSG_ROBOT_STATUS = "ROBOT_STATUS"
MSG_SERIAL_ALIVE = "SERIAL_ALIVE"
MSG_OPERATION_COMPLETE = "OPERATION_COMPLETE"

# Robot command messages
MSG_CLICK = "CLICK"
MSG_DOUBLE_CLICK = "DOUBLE_CLICK"
MSG_SWIPE = "SWIPE"
MSG_SWIPE_DIRECTION = "SWIPE_DIRECTION"
MSG_CLICK_MULTI = "CLICK_MULTI"
MSG_CLEAR_ROBOT_ERROR = "CLEAR_ROBOT_ERROR"
MSG_SERIAL_COMMAND = "SERIAL_COMMAND"

# Audio messages
MSG_VOICE_AUDIO = "VOICE_AUDIO"
MSG_VOICE_AUDIO_STREAM = "VOICE_AUDIO_STREAM"
MSG_VOICE_AUDIO_STREAM_END = "VOICE_AUDIO_STREAM_END"

# Operation results
OP_SUCCESS = "SUCCESS"
OP_FAILED = "FAILED"

# Supported serial commands
SERIAL_COMMANDS = {
    'LEFT_MOTOR_BUTTON_WIPERS_ON',
    'LEFT_MOTOR_LEVER_LEFT_LIGHT_ON',
    'LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON',
    'RIGHT_MOTOR_BOTTOM_P',
    'RIGHT_MOTOR_LEVER_R',
    'RIGHT_MOTOR_LEVER_D',
    'BOTTOM_MOTOR_HARD_BRAKE',
    'BOTTOM_MOTOR_SOFT_BRAKE',
}

# Robot mode names
ROBOT_MODE_NAMES = {
    1: "初始化",
    2: "抱闸松开",
    3: "下电",
    4: "未使能",
    5: "使能且空闲",
    6: "拖拽模式",
    7: "运行中",
    8: "单次运动",
    9: "错误",
    10: "暂停",
    11: "碰撞检测"
}

# UUID pattern for operation_id validation
UUID_PATTERN = re.compile(r'^[0-9a-fA-F-]{36}$')

# Global state
running = True

# Thread pool for robot operations
robot_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="RobotOp")


# ============================================================================
# Serial Manager
# ============================================================================

class SerialManager:
    """Manages serial port communication for CAN bus."""

    def __init__(self, baud_rate: int = SERIAL_BAUD_RATE) -> None:
        self.serial_port: Optional[serial.Serial] = None
        self.baud_rate = baud_rate
        self.is_connected = False
        self.listening = False
        self.listen_thread: Optional[threading.Thread] = None
        self.message_queue: queue.Queue[str] = queue.Queue()
        self.pending_operations: dict[str, str] = {}
        self.ws: Optional[ClientConnection] = None
        self.lock = threading.Lock()

    def connect_first_port(self) -> bool:
        """Connect to the first available USB serial port (sorted by port number)."""
        try:
            # Filter only USB serial ports
            all_ports = list(serial.tools.list_ports.comports())
            usb_ports = []

            for port in all_ports:
                # Check if it's a USB serial port
                # USB ports typically have 'USB' in description or hwid contains 'USB'
                is_usb = (
                    'USB' in port.description.upper() or
                    'USB' in port.hwid.upper() or
                    any(keyword in port.description.upper() for keyword in [
                        'CP210', 'FTDI', 'CH340', 'CH341', 'PL2303',
                        'UART', 'SERIAL', 'ADB'
                    ])
                )
                if is_usb:
                    usb_ports.append(port)

            if not usb_ports:
                logger.error("未找到可用的USB串口设备")
                logger.info(f"检测到 {len(all_ports)} 个非USB串口设备:")
                for p in all_ports:
                    logger.info(f"  - {p.device}: {p.description}")
                return False

            # Sort ports by port number (extract number from COMx or /dev/ttyUSBx)
            def get_port_number(port):
                device = port.device
                # Windows: COM1, COM2, etc.
                if device.upper().startswith('COM'):
                    try:
                        return int(device[3:])
                    except ValueError:
                        return float('inf')
                # Linux: /dev/ttyUSB0, /dev/ttyACM0, etc.
                elif 'tty' in device:
                    match = re.search(r'\d+', device)
                    if match:
                        return int(match.group())
                return float('inf')

            sorted_ports = sorted(usb_ports, key=get_port_number)

            # Log all available USB ports for debugging
            logger.info(f"检测到 {len(sorted_ports)} 个USB串口设备:")
            for p in sorted_ports:
                logger.info(f"  - {p.device}: {p.description}")

            port = sorted_ports[0].device
            logger.info(f"尝试连接USB串口: {port} (波特率: {self.baud_rate})")

            self.serial_port = serial.Serial(port, self.baud_rate, timeout=1)
            self.is_connected = True
            logger.info(f"成功连接到USB串口: {port}")
            return True
        except Exception as e:
            logger.error(f"连接USB串口失败: {e}")
            self.is_connected = False
            return False

    def disconnect(self) -> None:
        """Disconnect the serial port."""
        self.stop_listening()
        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.close()
            except Exception:
                pass
        self.is_connected = False
        logger.info("串口连接已断开")

    def start_listening(self, ws: ClientConnection) -> None:
        """Start the serial message listening thread."""
        if self.listening:
            return

        if not self.is_connected or self.serial_port is None:
            logger.error("串口未连接，无法启动监听")
            return

        self.ws = ws
        self.listening = True
        self.listen_thread = threading.Thread(target=self._listen_serial, daemon=True)
        self.listen_thread.start()
        logger.info("串口监听线程已启动")

    def stop_listening(self) -> None:
        """Stop the serial listening thread."""
        self.listening = False
        if self.listen_thread and self.listen_thread.is_alive():
            self.listen_thread.join(timeout=1)
        self.ws = None

    def _listen_serial(self) -> None:
        """Background thread for listening to serial messages."""
        buffer = b''
        while self.listening and self.is_connected:
            try:
                if not (self.serial_port and self.serial_port.is_open):
                    break

                if self.serial_port.in_waiting > 0:
                    data = self.serial_port.read(self.serial_port.in_waiting)
                    buffer += data

                    # Parse lines (handle both \n and \r)
                    while b'\n' in buffer or b'\r' in buffer:
                        if b'\n' in buffer:
                            line, buffer = buffer.split(b'\n', 1)
                        elif b'\r' in buffer:
                            line, buffer = buffer.split(b'\r', 1)
                        else:
                            break

                        if line:
                            self._process_line(line)
                else:
                    time.sleep(0.01)

            except serial.SerialException as e:
                logger.error(f"串口读取错误: {e}")
                break
            except Exception as e:
                logger.error(f"串口监听线程错误: {e}")
                time.sleep(0.1)

    def _process_line(self, line: bytes) -> None:
        """Process a single line from the serial port."""
        try:
            message = line.decode('utf-8').strip()
            if message:
                if message.startswith("success_"):
                    logger.debug(f"[串口接收] 收到操作完成消息: {message}")
                else:
                    logger.debug(f"[串口接收] 收到消息: {message}")
                self.message_queue.put(message)
        except UnicodeDecodeError:
            logger.debug(f"收到非UTF-8数据(HEX): {line.hex()}")

    def send_command(self, command: str) -> bool:
        """Send a command to the serial port."""
        if not self.is_connected or self.serial_port is None:
            logger.error("串口未连接，无法发送命令")
            return False

        try:
            command_with_newline = command + '\n'
            self.serial_port.write(command_with_newline.encode('utf-8'))
            self.serial_port.flush()
            logger.info(f"发送串口命令: {command} (已添加换行符)")
            return True
        except Exception as e:
            logger.error(f"发送串口命令失败: {e}")
            return False

    async def process_messages(self) -> None:
        """Process queued serial messages (called from main event loop)."""
        while not self.message_queue.empty():
            try:
                message = self.message_queue.get_nowait()
                await self._handle_message(message)
            except queue.Empty:
                break
            except Exception as e:
                logger.error(f"处理串口消息失败: {e}")

    async def _handle_message(self, message: str) -> None:
        """Handle a single serial message."""
        if message == "ALIVE":
            await self._send_alive()
        elif message.startswith("success_"):
            await self._handle_success_message(message)
        else:
            logger.info(f"[串口消息] 收到其他消息: {message}")

    async def _send_alive(self) -> None:
        """Send alive status to websocket."""
        if self.ws:
            try:
                await self.ws.send(MSG_SERIAL_ALIVE)
                logger.info("发送ALIVE消息到websocket")
            except Exception as e:
                logger.error(f"发送ALIVE消息失败: {e}")

    async def _handle_success_message(self, message: str) -> None:
        """Handle success completion message from serial."""
        # Format: success_COMMAND_operation_id or success_COMMAND_PARAM_operation_id
        rest = message[8:]  # Remove "success_" prefix
        last_underscore = rest.rfind('_')

        if last_underscore == -1:
            logger.warning(f"⚠ 收到不带 operation_id 的 success 消息: {message}")
            return

        operation_id = rest[last_underscore + 1:]
        command_part = rest[:last_underscore]

        # Validate operation_id (UUID format contains hyphens)
        if '-' not in operation_id or len(operation_id) < 30:
            logger.warning(f"⚠ 收到 success 消息但无法提取有效的 operation_id: {message}")
            return

        operation_id = operation_id.upper()

        with self.lock:
            if operation_id in self.pending_operations:
                matched_cmd = self.pending_operations.pop(operation_id)
                logger.info(f"✓ 操作完成: operation_id={operation_id}, 命令={matched_cmd}")
            else:
                logger.warning(
                    f"⚠ 收到操作完成消息但未找到匹配的操作: "
                    f"operation_id={operation_id}, 命令部分={command_part}"
                )

        if operation_id and self.ws:
            await self._send_operation_complete(operation_id, OP_SUCCESS, "操作完成")

    async def _send_operation_complete(
        self,
        operation_id: str,
        status: str,
        message: str
    ) -> None:
        """Send operation complete message to websocket."""
        try:
            await self.ws.send(f"{MSG_OPERATION_COMPLETE}:{operation_id}:{status}:{message}")
            logger.info(f"✓ 发送操作完成确认: {operation_id}")
        except Exception as e:
            logger.error(f"发送操作完成消息失败: {e}")


# Global serial manager
serial_manager: Optional[SerialManager] = None


# ============================================================================
# Audio Player
# ============================================================================

class AudioStreamPlayer:
    """Real-time audio stream player."""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        self.audio_queue: asyncio.Queue[str] = asyncio.Queue()
        self.sync_queue: queue.Queue[str] = queue.Queue()
        self.is_playing = False
        self.play_task: Optional[asyncio.Task] = None
        self.play_thread: Optional[threading.Thread] = None

    async def start(self) -> None:
        """Start the player."""
        if self.is_playing:
            return
        self.is_playing = True
        self.play_task = asyncio.create_task(self._transfer_loop())
        self.play_thread = threading.Thread(target=self._play_thread, daemon=True)
        self.play_thread.start()

    async def stop(self) -> None:
        """Stop the player."""
        self.is_playing = False

        # Clear queues
        self._clear_queue(self.audio_queue)
        self._clear_queue(self.sync_queue)

        # Wait for task completion
        if self.play_task:
            try:
                await asyncio.wait_for(self.play_task, timeout=1.0)
            except Exception:
                pass

        # Wait for thread completion
        if self.play_thread and self.play_thread.is_alive():
            self.play_thread.join(timeout=1.0)

    @staticmethod
    def _clear_queue(q: queue.Queue | asyncio.Queue) -> None:
        """Clear all items from a queue."""
        while not q.empty():
            try:
                q.get_nowait()
            except Exception:
                pass

    async def add_audio_chunk(self, audio_base64: str) -> None:
        """Add an audio chunk to the queue."""
        if self.is_playing:
            await self.audio_queue.put(audio_base64)

    async def _transfer_loop(self) -> None:
        """Transfer data from asyncio queue to sync queue."""
        try:
            while self.is_playing:
                try:
                    audio_base64 = await asyncio.wait_for(self.audio_queue.get(), timeout=0.1)
                    self.sync_queue.put(audio_base64)
                except asyncio.TimeoutError:
                    continue
        except Exception as e:
            logger.error(f"传输循环出错: {e}")

    def _play_thread(self) -> None:
        """Playback thread (synchronous)."""
        try:
            import numpy as np
            import sounddevice as sd

            blocksize = 1024
            with sd.OutputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype='float32',
                blocksize=blocksize
            ) as stream:
                while self.is_playing:
                    try:
                        audio_base64 = self.sync_queue.get(timeout=0.1)

                        # Decode and play
                        audio_bytes = base64.b64decode(audio_base64)
                        audio_int16 = np.frombuffer(audio_bytes, dtype=np.int16)
                        audio_float = audio_int16.astype(np.float32) / 32768.0
                        stream.write(audio_float)

                    except queue.Empty:
                        continue
                    except Exception as e:
                        logger.error(f"播放音频块失败: {e}")

        except ImportError:
            logger.error("播放音频需要安装 sounddevice 和 numpy: pip install sounddevice numpy")
        except Exception as e:
            logger.error(f"音频播放线程出错: {e}")
        finally:
            logger.info("音频流播放线程已结束")


# Global audio stream player
_audio_stream_player: Optional[AudioStreamPlayer] = None


async def get_audio_stream_player(sample_rate: int = 16000) -> AudioStreamPlayer:
    """Get or create the audio stream player."""
    global _audio_stream_player
    if _audio_stream_player is None or not _audio_stream_player.is_playing:
        _audio_stream_player = AudioStreamPlayer(sample_rate)
    return _audio_stream_player


async def play_voice_audio(audio_base64: str, sample_rate: int = 16000) -> bool:
    """Play recorded voice audio (complete audio).

    Args:
        audio_base64: Base64-encoded PCM audio data (Int16 format)
        sample_rate: Sample rate, default 16000

    Returns:
        bool: Whether playback was successful
    """
    try:
        import numpy as np
        import sounddevice as sd

        audio_bytes = base64.b64decode(audio_base64)
        audio_int16 = np.frombuffer(audio_bytes, dtype=np.int16)
        audio_float = audio_int16.astype(np.float32) / 32768.0

        logger.info(f"播放语音音频，采样数: {len(audio_float)}, 采样率: {sample_rate}")

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: sd.play(audio_float, sample_rate, blocking=True))

        logger.info("语音音频播放完成")
        return True
    except ImportError:
        logger.error("播放音频需要安装 sounddevice 和 numpy: pip install sounddevice numpy")
        return False
    except Exception as e:
        logger.error(f"播放语音音频失败: {e}")
        return False


# ============================================================================
# Robot Operations
# ============================================================================

def _execute_click_operation(x: float, y: float) -> bool:
    """Execute click operation in a separate thread."""
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()
        robot_controller.move_to_bbox_center_single_click(x, y)
        return True
    except Exception as e:
        logger.error(f"点击操作执行失败: {e}")
        return False


def _execute_double_click_operation(x: float, y: float) -> bool:
    """Execute double-click operation in a separate thread."""
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()
        robot_controller.move_to_bbox_center_double_click(x, y)
        return True
    except Exception as e:
        logger.error(f"双击操作执行失败: {e}")
        return False


def _execute_swipe_operation(x1: float, y1: float, x2: float, y2: float) -> bool:
    """Execute swipe operation in a separate thread."""
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()
        robot_controller.move_to_bbox_center_swipe(x1, y1, x2, y2)
        return True
    except Exception as e:
        logger.error(f"滑动操作执行失败: {e}")
        return False


def _execute_swipe_direction_operation(
    x: float, y: float, direction: str, distance: float = 1200.0
) -> bool:
    """Execute directional swipe operation in a separate thread.

    Args:
        x: Starting x coordinate
        y: Starting y coordinate
        direction: Swipe direction (up/down/left/right)
        distance: Swipe distance in pixels (default 1200 for 4000px screen)
    """
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()

        # Calculate end coordinates based on direction
        x1, y1 = float(x), float(y)

        if direction == "up":
            x2, y2 = x1, max(0, y1 - distance)
        elif direction == "down":
            x2, y2 = x1, y1 + distance
        elif direction == "left":
            x2, y2 = max(0, x1 - distance), y1
        elif direction == "right":
            x2, y2 = x1 + distance, y1
        else:
            logger.error(f"无效的滑动方向: {direction}")
            return False

        logger.info(f"方向性滑动: ({x1}, {y1}) 向 {direction} 到 ({x2}, {y2}), 距离: {distance}px")
        robot_controller.move_to_bbox_center_swipe(x1, y1, x2, y2, direction=direction)
        return True
    except Exception as e:
        logger.error(f"方向性滑动操作执行失败: {e}")
        return False


def _execute_multi_click_operation(coordinates_list: list[str]) -> bool:
    """Execute multi-click operation in a separate thread."""
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()

        coords = [
            [float(x.split(',')[0]), float(x.split(',')[1])]
            for x in coordinates_list
        ]
        robot_controller.click_muli_bbox_center(coords)
        return True
    except Exception as e:
        logger.error(f"批量点击操作执行失败: {e}")
        return False


def _execute_clear_robot_error_operation() -> bool:
    """Execute clear robot error and return to original position operation in a separate thread."""
    try:
        from hardware.robot_controller import RobotController
        robot_controller = RobotController.get_instance()

        logger.info("开始清除机械臂错误...")
        # Clear robot error
        robot_controller.dashboard.ClearError()
        time.sleep(1)  # Wait for error to clear
        robot_controller.dashboard.Stop()  # Stop any current motion after clearing error
        logger.info("移动机械臂到初始位置...")
        # Move to original position
        success = robot_controller.move_to_original_position()

        if success:
            logger.info("机械臂错误已清除，已返回初始位置")
        else:
            logger.error("返回初始位置失败")

        return success
    except Exception as e:
        logger.error(f"清除机械臂错误操作执行失败: {e}")
        import traceback
        traceback.print_exc()
        return False


async def _execute_robot_operation(
    executor_func: Callable,
    *args,
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Execute a robot operation and send completion status.

    This is a unified handler for all robot operations to reduce code duplication.
    """
    try:
        loop = asyncio.get_event_loop()
        success = await loop.run_in_executor(robot_executor, executor_func, *args)

        status = OP_SUCCESS if success else OP_FAILED
        message = "操作完成" if success else "操作执行失败"

        if operation_id and ws:
            await ws.send(f"{MSG_OPERATION_COMPLETE}:{operation_id}:{status}:{message}")

        return success

    except Exception as e:
        logger.error(f"机器人操作失败: {e}")
        if operation_id and ws:
            await ws.send(f"{MSG_OPERATION_COMPLETE}:{operation_id}:{OP_FAILED}:{str(e)}")
        return False


async def handle_click_message(
    x: str,
    y: str,
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Handle CLICK message."""
    x_coord = float(x)
    y_coord = float(y)
    return await _execute_robot_operation(
        _execute_click_operation,
        x_coord,
        y_coord,
        operation_id=operation_id,
        ws=ws
    )


async def handle_double_click_message(
    x: str,
    y: str,
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Handle DOUBLE_CLICK message."""
    x_coord = float(x)
    y_coord = float(y)
    return await _execute_robot_operation(
        _execute_double_click_operation,
        x_coord,
        y_coord,
        operation_id=operation_id,
        ws=ws
    )


async def handle_swipe_message(
    x1: str,
    y1: str,
    x2: str,
    y2: str,
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Handle SWIPE message."""
    coords = (float(x1), float(y1), float(x2), float(y2))
    return await _execute_robot_operation(
        _execute_swipe_operation,
        *coords,
        operation_id=operation_id,
        ws=ws
    )


async def handle_swipe_direction_message(
    x: str,
    y: str,
    direction: str,
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None,
    distance: float = 1200.0,
) -> bool:
    """Handle SWIPE_DIRECTION message.

    Args:
        x: Starting x coordinate
        y: Starting y coordinate
        direction: Swipe direction (up/down/left/right)
        operation_id: Optional operation ID
        ws: WebSocket connection
        distance: Swipe distance in pixels
    """
    x_coord = float(x)
    y_coord = float(y)
    return await _execute_robot_operation(
        _execute_swipe_direction_operation,
        x_coord,
        y_coord,
        direction,
        distance,
        operation_id=operation_id,
        ws=ws
    )


async def handle_click_multi_message(
    coordinates_list: list[str],
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Handle CLICK_MULTI message."""
    return await _execute_robot_operation(
        _execute_multi_click_operation,
        coordinates_list,
        operation_id=operation_id,
        ws=ws
    )


async def handle_clear_robot_error_message(
    operation_id: Optional[str] = None,
    ws: Optional[ClientConnection] = None
) -> bool:
    """Handle CLEAR_ROBOT_ERROR message."""
    return await _execute_robot_operation(
        _execute_clear_robot_error_operation,
        operation_id=operation_id,
        ws=ws
    )


async def send_robot_status_to_websocket(
    status: dict,
    ws: ClientConnection
) -> None:
    """Send robot status to websocket (called by RobotController)."""
    try:
        status_json = json.dumps(status, ensure_ascii=False)
        await ws.send(f"{MSG_ROBOT_STATUS}:{status_json}")
    except Exception as e:
        logger.error(f"✗ 发送机器人状态失败: {e}, 状态: {status}")


# ============================================================================
# Serial Command Handler
# ============================================================================

class SerialCommandHandler:
    """Handles serial command processing with operation tracking."""

    def __init__(self, manager: SerialManager) -> None:
        self.manager = manager

    async def handle(
        self,
        command: str,
        operation_id: Optional[str] = None,
        ws: Optional[ClientConnection] = None
    ) -> bool:
        """Handle a serial command."""
        command = command.upper()
        if operation_id:
            operation_id = operation_id.upper()

        logger.info(f"处理串口命令: {command}, 操作ID: {operation_id}")

        if not self.manager.is_connected:
            logger.error("串口未连接，无法执行命令")
            if operation_id and ws:
                await ws.send(f"{MSG_OPERATION_COMPLETE}:{operation_id}:{OP_FAILED}:串口未连接")
            return False

        # Parse command to extract base command and parameters
        base_command, duration = self._parse_brake_command(command)

        if base_command not in SERIAL_COMMANDS and not duration:
            logger.error(f"未知的串口命令: {command}")
            if operation_id and ws:
                await ws.send(f"{MSG_OPERATION_COMPLETE}:{operation_id}:{OP_FAILED}:未知命令")
            return False

        # Build command to send
        command_to_send, final_operation_id = self._build_command(command, operation_id)

        # Track pending operation
        if final_operation_id:
            with self.manager.lock:
                self.manager.pending_operations[final_operation_id] = command_to_send

        # Send command
        success = self.manager.send_command(command_to_send)

        if not success:
            logger.error(f"发送串口命令失败: {command_to_send}")
            if final_operation_id:
                with self.manager.lock:
                    self.manager.pending_operations.pop(final_operation_id, None)
            if final_operation_id and ws:
                await ws.send(f"{MSG_OPERATION_COMPLETE}:{final_operation_id}:{OP_FAILED}:发送命令失败")
            return False

        logger.info(f"串口命令已发送: {command_to_send}, 操作ID: {final_operation_id}")
        return True

    @staticmethod
    def _parse_brake_command(command: str) -> tuple[str, Optional[int]]:
        """Parse brake command to extract base command and duration.

        Returns:
            (base_command, duration_seconds) or (command, None) if not a brake command
        """
        if command.startswith('BOTTOM_MOTOR_HARD_BRAKE_') or command.startswith('BOTTOM_MOTOR_SOFT_BRAKE_'):
            parts = command.rsplit('_', 1)
            if len(parts) == 2 and parts[1].isdigit():
                base_command = parts[0]
                duration = int(parts[1])
                logger.info(f"检测到带时间后缀的刹车命令: {command}, 基础命令: {base_command}, 持续时间: {duration}秒")
                return base_command, duration
        return command, None

    @staticmethod
    def _build_command(command: str, operation_id: Optional[str]) -> tuple[str, Optional[str]]:
        """Build the command to send and extract final operation_id.

        Returns:
            (command_to_send, final_operation_id)
        """
        # Check if command already has a UUID operation_id
        if '_' in command:
            parts = command.rsplit('_', 1)
            if len(parts) == 2:
                last_part = parts[1]
                if UUID_PATTERN.match(last_part):
                    # Command already has operation_id
                    if operation_id and last_part != operation_id.upper():
                        # Replace with new operation_id
                        return f"{parts[0]}_{operation_id.upper()}", operation_id.upper()
                    return command, last_part.upper()

        # Add operation_id if provided
        if operation_id:
            return f"{command}_{operation_id.upper()}", operation_id.upper()

        return command, None


# ============================================================================
# Message Parser
# ============================================================================

class MessageParser:
    """Parses and dispatches incoming WebSocket messages."""

    def __init__(self) -> None:
        self.serial_handler: Optional[SerialCommandHandler] = None

    def set_serial_handler(self, handler: SerialCommandHandler) -> None:
        """Set the serial command handler."""
        self.serial_handler = handler

    async def parse_and_handle(
        self,
        message: str,
        ws: ClientConnection
    ) -> None:
        """Parse a message and dispatch to appropriate handler."""
        if not message:
            return

        # Use pattern matching for dispatch
        if message.startswith(f"{MSG_CLICK}:"):
            await self._parse_coords_message(message, MSG_CLICK, self._handle_click)
        elif message.startswith(f"{MSG_DOUBLE_CLICK}:"):
            await self._parse_coords_message(message, MSG_DOUBLE_CLICK, self._handle_double_click)
        elif message.startswith(f"{MSG_SWIPE}:"):
            await self._parse_swipe_message(message)
        elif message.startswith(f"{MSG_SWIPE_DIRECTION}:"):
            await self._parse_swipe_direction_message(message)
        elif message.startswith(f"{MSG_CLICK_MULTI}:"):
            await self._parse_multi_click_message(message)
        elif message.startswith(f"{MSG_CLEAR_ROBOT_ERROR}:"):
            await self._parse_clear_robot_error_message(message)
        elif message.startswith(f"{MSG_FRAME}:"):
            pass  # Ignore our own frames
        elif message == MSG_AGENT_CONNECTED:
            logger.debug("收到连接确认消息")
        elif message.startswith(f"{MSG_VOICE_AUDIO}:"):
            await self._handle_voice_audio(message)
        elif message.startswith(f"{MSG_VOICE_AUDIO_STREAM}:"):
            await self._handle_audio_stream(message)
        elif message == MSG_VOICE_AUDIO_STREAM_END:
            await self._stop_audio_stream()
        elif message.startswith(f"{MSG_SERIAL_COMMAND}:"):
            await self._handle_serial_command(message, ws)
        else:
            self._handle_unknown(message)

    async def _parse_coords_message(
        self,
        message: str,
        msg_type: str,
        handler: Callable[[str, str, Optional[str], ClientConnection], Awaitable]
    ) -> None:
        """Parse a message with x,y coordinates."""
        try:
            parts = message.split(':')
            coords = parts[1]
            operation_id = parts[2] if len(parts) > 2 else None
            x, y = coords.split(',')
            await handler(x, y, operation_id, self.ws_from_context())
        except Exception as e:
            logger.error(f"解析{msg_type}消息失败: {e}")

    async def _handle_click(
        self,
        x: str,
        y: str,
        operation_id: Optional[str],
        ws: ClientConnection
    ) -> None:
        asyncio.create_task(handle_click_message(x, y, operation_id, ws))

    async def _handle_double_click(
        self,
        x: str,
        y: str,
        operation_id: Optional[str],
        ws: ClientConnection
    ) -> None:
        asyncio.create_task(handle_double_click_message(x, y, operation_id, ws))

    async def _parse_swipe_message(self, message: str) -> None:
        """Parse SWIPE message."""
        try:
            parts = message.split(':')
            coords = parts[1]
            operation_id = parts[2] if len(parts) > 2 else None
            x1, y1, x2, y2 = coords.split(',')
            asyncio.create_task(handle_swipe_message(x1, y1, x2, y2, operation_id, self.ws_from_context()))
        except Exception as e:
            logger.error(f"解析SWIPE消息失败: {e}")

    async def _parse_swipe_direction_message(self, message: str) -> None:
        """Parse SWIPE_DIRECTION message.

        Format: SWIPE_DIRECTION:x,y,direction[,distance][:operation_id]
        Example: SWIPE_DIRECTION:500,500,down:uuid
        Example: SWIPE_DIRECTION:500,500,down,1200:uuid
        """
        try:
            parts = message.split(':')
            coords_and_direction = parts[1]
            operation_id = parts[2] if len(parts) > 2 else None

            # Parse x,y,direction[,distance]
            params = coords_and_direction.split(',')
            if len(params) < 3:
                logger.error(f"SWIPE_DIRECTION 消息格式错误: {message}")
                return

            x, y, direction = params[0], params[1], params[2]
            distance = float(params[3]) if len(params) > 3 else 1200.0
            asyncio.create_task(handle_swipe_direction_message(x, y, direction, operation_id, self.ws_from_context(), distance))
        except Exception as e:
            logger.error(f"解析SWIPE_DIRECTION消息失败: {e}")

    async def _parse_multi_click_message(self, message: str) -> None:
        """Parse CLICK_MULTI message."""
        try:
            parts = message.split(':')
            coords = parts[1]
            operation_id = parts[2] if len(parts) > 2 else None
            coordinates_list = coords.split(';')
            asyncio.create_task(handle_click_multi_message(coordinates_list, operation_id, self.ws_from_context()))
        except Exception as e:
            logger.error(f"解析CLICK_MULTI消息失败: {e}")

    async def _parse_clear_robot_error_message(self, message: str) -> None:
        """Parse CLEAR_ROBOT_ERROR message.

        Format: CLEAR_ROBOT_ERROR:operation_id
        Example: CLEAR_ROBOT_ERROR:uuid
        """
        try:
            parts = message.split(':')
            operation_id = parts[1] if len(parts) > 1 else None
            asyncio.create_task(handle_clear_robot_error_message(operation_id, self.ws_from_context()))
        except Exception as e:
            logger.error(f"解析CLEAR_ROBOT_ERROR消息失败: {e}")

    async def _handle_voice_audio(self, message: str) -> None:
        """Handle VOICE_AUDIO message."""
        try:
            parts = message.split(':')
            audio_base64 = parts[1]
            sample_rate = int(parts[2]) if len(parts) > 2 else 16000
            asyncio.create_task(play_voice_audio(audio_base64, sample_rate))
        except Exception as e:
            logger.error(f"解析VOICE_AUDIO消息失败: {e}")

    async def _handle_audio_stream(self, message: str) -> None:
        """Handle VOICE_AUDIO_STREAM message."""
        try:
            parts = message.split(':')
            audio_base64 = parts[1]
            sample_rate = int(parts[2]) if len(parts) > 2 else 16000

            player = await get_audio_stream_player(sample_rate)
            if not player.is_playing:
                await player.start()
            await player.add_audio_chunk(audio_base64)
        except Exception as e:
            logger.error(f"处理音频流失败: {e}")

    async def _stop_audio_stream(self) -> None:
        """Stop audio stream playback."""
        global _audio_stream_player
        if _audio_stream_player and _audio_stream_player.is_playing:
            await _audio_stream_player.stop()

    async def _handle_serial_command(
        self,
        message: str,
        ws: ClientConnection
    ) -> None:
        """Handle SERIAL_COMMAND message."""
        if self.serial_handler is None:
            logger.error("串口处理器未初始化")
            return

        try:
            parts = message.split(':')
            command = parts[1] if len(parts) > 1 else None
            operation_id = parts[2] if len(parts) > 2 else None
            if command:
                asyncio.create_task(self.serial_handler.handle(command, operation_id, ws))
            else:
                logger.error("串口命令格式错误: 缺少命令")
        except Exception as e:
            logger.error(f"解析串口命令消息失败: {e}")

    def _handle_unknown(self, message: str) -> None:
        """Handle unknown message type."""
        # Check if it's base64 image data
        if len(message) > 1000 and any(c in message for c in ['+', '/', '=']):
            logger.debug("收到疑似图像数据，忽略")
        else:
            logger.warning(f"收到未知消息: {message[:50]}")

    @staticmethod
    def ws_from_context() -> ClientConnection:
        """Get ws from context (placeholder, actual ws passed in handlers)."""
        # This is a workaround - actual ws is passed to handlers
        raise NotImplementedError("Use passed ws parameter")


# ============================================================================
# Main Agent Loop
# ============================================================================

async def receive_messages(
    ws: ClientConnection,
    parser: MessageParser
) -> None:
    """Receive and process messages from the server."""
    global running

    try:
        while running:
            try:
                message = await asyncio.wait_for(ws.recv(), timeout=1.0)

                # Create a wrapper that captures ws
                async def parse_with_ws(msg: str, websocket: ClientConnection):
                    # Temporarily set ws for the parser
                    original_ws_from_context = parser.ws_from_context
                    parser.ws_from_context = lambda: websocket
                    try:
                        await parser.parse_and_handle(msg, websocket)
                    finally:
                        parser.ws_from_context = original_ws_from_context

                await parse_with_ws(message, ws)

            except asyncio.TimeoutError:
                continue
            except websockets.exceptions.ConnectionClosed:
                logger.info("WebSocket连接已关闭（接收消息）")
                break
    except Exception as e:
        logger.error(f"接收消息时出错: {e}")


async def send_frames() -> None:
    """Main loop for capturing and sending camera frames."""
    global running, serial_manager

    cap: Optional[cv2.VideoCapture] = None
    ws: Optional[ClientConnection] = None
    receive_task: Optional[asyncio.Task] = None
    robot_controller = None

    # Initialize serial manager
    serial_manager = _init_serial_manager()

    # Initialize robot controller
    robot_controller = _init_robot_controller()

    # Initialize message parser
    parser = MessageParser()
    if serial_manager:
        parser.set_serial_handler(SerialCommandHandler(serial_manager))

    while running:
        try:
            # Initialize camera
            cap = await _init_camera(cap)

            # Connect WebSocket
            ws, receive_task = await _init_websocket(ws, receive_task, robot_controller, parser)

            if ws is None:
                await asyncio.sleep(3)
                continue

            # Ensure receive task is running
            if receive_task is None or receive_task.done():
                receive_task = asyncio.create_task(receive_messages(ws, parser))

            # Process serial messages
            if serial_manager:
                await serial_manager.process_messages()

            # Capture and send frame
            success = await _capture_and_send_frame(cap, ws)
            if not success:
                cap.release()
                cap = None
                await asyncio.sleep(1)
                continue

            await asyncio.sleep(FRAME_INTERVAL)

        except Exception as e:
            logger.error(f"发送帧时出错: {e}，尝试恢复...")
            await _cleanup_connections(receive_task, ws, robot_controller, serial_manager)
            receive_task = None
            ws = None
            await asyncio.sleep(2)

    # Final cleanup
    await _final_cleanup(cap, ws, receive_task, robot_controller, serial_manager)


def _init_serial_manager() -> Optional[SerialManager]:
    """Initialize the serial manager."""
    try:
        manager = SerialManager()
        if manager.connect_first_port():
            logger.info("串口连接成功")
            return manager
        else:
            logger.warning("串口连接失败，将继续运行但无法使用串口功能")
            return None
    except Exception as e:
        logger.error(f"初始化串口管理器失败: {e}")
        return None


def _init_robot_controller():
    """Initialize the robot controller."""
    try:
        from hardware.robot_controller import RobotController
        controller = RobotController.get_instance()
        logger.info("RobotController 实例已创建")
        return controller
    except Exception as e:
        logger.error(f"创建 RobotController 实例失败: {e}")
        return None


# Camera cache: (index, backend_code) discovered on first successful open
_camera_cache: Optional[tuple[int, Optional[int]]] = None


def _open_camera_cached() -> Optional[cv2.VideoCapture]:
    """Try to open camera using cached index/backend from previous session."""
    global _camera_cache
    if _camera_cache is None:
        return None

    idx, backend = _camera_cache
    cap = cv2.VideoCapture(idx, backend) if backend is not None else cv2.VideoCapture(idx)
    if cap.isOpened():
        logger.info(f"使用缓存摄像头: 索引={idx}")
        return cap

    cap.release()
    _camera_cache = None
    return None


def _probe_and_open_camera() -> Optional[cv2.VideoCapture]:
    """Probe available cameras and open the best one. Returns opened cap or None.

    Avoids repeated open/close cycles by opening directly and keeping the cap.
    Resolution probing is reduced to a single set/get of the target resolution.
    """
    global _camera_cache

    max_cameras_to_check = 2
    backends_to_try = [
        (cv2.CAP_MSMF, "MSMF"),
        (None, "DEFAULT"),
        (cv2.CAP_DSHOW, "DSHOW"),
    ]

    best_cap: Optional[cv2.VideoCapture] = None
    best_idx: Optional[int] = None
    best_backend: Optional[int] = None
    best_resolution = 0

    for i in range(max_cameras_to_check):
        for backend_code, backend_name in backends_to_try:
            cap = None
            try:
                if backend_code is not None:
                    cap = cv2.VideoCapture(i, backend_code)
                else:
                    cap = cv2.VideoCapture(i)

                if not cap.isOpened():
                    cap.release()
                    continue

                # Quick resolution check: set target resolution once and read back
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
                actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                resolution = actual_w * actual_h

                is_likely_usb = actual_w >= 1920 or actual_h >= 1080
                if is_likely_usb:
                    logger.info(
                        f"找到USB摄像头: 索引={i}, 分辨率={actual_w}x{actual_h}, "
                        f"后端={cap.getBackendName()}"
                    )
                    if resolution > best_resolution:
                        # Close previous best if any
                        if best_cap is not None:
                            best_cap.release()
                        best_resolution = resolution
                        best_cap = cap
                        best_idx = i
                        best_backend = backend_code
                        cap = None  # ownership transferred to best_cap
                    else:
                        cap.release()
                else:
                    cap.release()

                # Camera opened successfully with this backend, skip others for this index
                break

            except Exception as e:
                logger.debug(f"检查摄像头 {i} (后端={backend_name}) 时出错: {e}")
                if cap is not None:
                    cap.release()
                continue

    if best_cap is not None:
        _camera_cache = (best_idx, best_backend)
        logger.info(f"选择USB摄像头: 索引={best_idx}, 后端={best_backend if best_backend else 'DEFAULT'}")
        return best_cap

    logger.warning("未检测到USB摄像头，将尝试默认摄像头")
    return None


async def _init_camera(cap: Optional[cv2.VideoCapture]) -> Optional[cv2.VideoCapture]:
    """Initialize or reinitialize the camera."""
    if cap is not None and cap.isOpened():
        return cap

    logger.info("正在初始化摄像头...")

    # 1) Try cached camera first (fast path for reconnect)
    opened_cap = _open_camera_cached()
    if opened_cap is not None:
        _configure_camera(opened_cap)
        return opened_cap

    # 2) Probe and open in one pass
    opened_cap = _probe_and_open_camera()
    if opened_cap is not None:
        _configure_camera(opened_cap)
        return opened_cap

    # 3) Fallback to default camera index 0
    logger.info("使用默认摄像头索引: 0")
    opened_cap = cv2.VideoCapture(0)
    if not opened_cap.isOpened():
        logger.warning("无法打开摄像头，3秒后重试...")
        await asyncio.sleep(3)
        return opened_cap

    _configure_camera(opened_cap)
    return opened_cap


def _configure_camera(cap: cv2.VideoCapture) -> None:
    """Apply camera settings after successful open."""
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
    cap.set(cv2.CAP_PROP_BRIGHTNESS, 128)
    cap.set(cv2.CAP_PROP_CONTRAST, 128)
    cap.set(cv2.CAP_PROP_SATURATION, 180)

    actual_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    logger.info(f"摄像头已打开，实际分辨率: {actual_width}x{actual_height}")


async def _init_websocket(
    ws: Optional[ClientConnection],
    receive_task: Optional[asyncio.Task],
    robot_controller,
    parser: MessageParser
) -> tuple[Optional[ClientConnection], Optional[asyncio.Task]]:
    """Initialize or reconnect WebSocket connection."""
    if ws is not None:
        return ws, receive_task

    logger.info(f"正在连接服务器: {WEBSOCKET_URL}...")
    try:
        ws = await websockets.connect(WEBSOCKET_URL, ping_interval=None)
        logger.info(f"已连接到服务器: {WEBSOCKET_URL}")

        # Agent handshake
        await ws.send(MSG_AGENT_CONNECT)
        response = await ws.recv()

        if response == MSG_AGENT_CONNECTED:
            logger.info("Agent身份已确认")
        else:
            logger.error("Agent身份确认失败")

        # Set robot controller callback
        if robot_controller is not None:
            # 先连接机械臂，确保反馈连接可用
            if not robot_controller.dashboard:
                if robot_controller.connect_robot():
                    logger.info("机械臂连接成功")
                    # 连接成功后自动回到初始位置
                    logger.info("正在移动机械臂到初始位置...")
                    try:
                        success = robot_controller.move_to_original_position()
                        if success:
                            logger.info("机械臂已移动到初始位置")
                        else:
                            logger.warning("机械臂移动到初始位置失败")
                    except Exception as e:
                        logger.error(f"移动机械臂到初始位置时出错: {e}")
                else:
                    logger.warning("机械臂连接失败，将无法获取机器人状态")

            loop = asyncio.get_event_loop()

            async def status_callback(status: dict):
                await send_robot_status_to_websocket(status, ws)

            robot_controller.set_status_callback(status_callback, loop)

            if robot_controller._start_persistent_feed_thread():
                logger.info("RobotController 持久化反馈线程已启动")
            else:
                logger.warning("RobotController 持久化反馈线程启动失败")

        # Start serial listening
        if serial_manager is not None and serial_manager.is_connected:
            serial_manager.start_listening(ws)

        return ws, receive_task

    except Exception as e:
        logger.error(f"连接服务器失败: {e}，3秒后重试...")
        return None, None


async def _capture_and_send_frame(
    cap: cv2.VideoCapture,
    ws: ClientConnection
) -> bool:
    """Capture a frame from camera and send to websocket."""
    ret, frame = cap.read()
    if not ret:
        logger.warning("无法读取摄像头帧")
        return False

    resized_frame = cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT))
    _, buffer = cv2.imencode('.jpg', resized_frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    jpg_as_text = base64.b64encode(buffer).decode('utf-8')

    await ws.send(f"{MSG_FRAME}:{jpg_as_text}")
    return True


async def _cleanup_connections(
    receive_task: Optional[asyncio.Task],
    ws: Optional[ClientConnection],
    robot_controller,
    serial_manager: Optional[SerialManager]
) -> None:
    """Clean up connections after error."""
    if receive_task and not receive_task.done():
        receive_task.cancel()
        try:
            await receive_task
        except asyncio.CancelledError:
            pass

    if ws:
        try:
            await ws.close()
        except Exception:
            pass

    if robot_controller is not None:
        robot_controller.set_status_callback(None, None)

    if serial_manager is not None:
        serial_manager.stop_listening()


async def _final_cleanup(
    cap: Optional[cv2.VideoCapture],
    ws: Optional[ClientConnection],
    receive_task: Optional[asyncio.Task],
    robot_controller,
    serial_manager: Optional[SerialManager]
) -> None:
    """Final cleanup before exiting."""
    logger.info("正在关闭连接...")

    if receive_task and not receive_task.done():
        receive_task.cancel()
        try:
            await receive_task
        except asyncio.CancelledError:
            pass

    if ws:
        try:
            await ws.close()
        except Exception:
            pass

    if cap:
        cap.release()

    if serial_manager is not None:
        serial_manager.disconnect()
        logger.info("串口连接已清理")

    if robot_controller is not None:
        robot_controller.set_status_callback(None, None)
        robot_controller.cleanup_connections()
        logger.info("RobotController 连接已清理")

    # Shutdown thread pool
    logger.info("正在关闭机器人操作线程池...")
    robot_executor.shutdown(wait=True)
    logger.info("已退出")


# ============================================================================
# Main Entry Point
# ============================================================================

async def main() -> None:
    """Main entry point."""
    global running

    logger.info("程序运行中，按 Ctrl+C 退出...")
    task = asyncio.create_task(send_frames())

    try:
        await task
    except asyncio.CancelledError:
        pass
    except KeyboardInterrupt:
        logger.info("\n收到退出信号，正在关闭...")
        running = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        logger.info("程序已退出")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("\n程序已退出")
