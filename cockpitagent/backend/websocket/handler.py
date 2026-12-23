"""WebSocket处理函数"""
import logging
from collections.abc import Callable
from typing import Awaitable

from fastapi import WebSocket
from fastapi.websockets import WebSocketDisconnect

from managers.connection_manager import ConnectionManager
from managers.operation_manager import OperationManager

logger = logging.getLogger(__name__)

# 全局管理器实例（将在main.py中注入）
manager: ConnectionManager = None  # type: ignore
operation_manager: OperationManager = None  # type: ignore


def set_managers(mgr: ConnectionManager, op_mgr: OperationManager):
    """设置管理器实例"""
    global manager, operation_manager
    manager = mgr
    operation_manager = op_mgr


async def _handle_agent_connect(websocket: WebSocket) -> None:
    """处理 agent 连接标识"""
    if websocket in manager.active_connections:
        manager.active_connections.remove(websocket)
    if websocket not in manager.agent_connections:
        manager.agent_connections.append(websocket)
    await websocket.send_text("AGENT_CONNECTED")
    logger.info("Agent连接已确认")


async def _handle_operation_complete(message: str) -> None:
    """处理操作完成确认"""
    parts = message.split(':')
    if len(parts) >= 3:
        operation_id = parts[1]
        success_flag = parts[2] == "SUCCESS"
        error_msg = parts[3] if len(parts) > 3 else "操作完成"

        operation_manager.complete_operation(
            operation_id,
            success=success_flag,
            message=error_msg
        )


async def _handle_frame(message: str, sender: WebSocket) -> None:
    """处理帧消息"""
    manager.update_latest_frame(message)
    await manager.broadcast(message, sender=sender)


async def _handle_robot_status(message: str, sender: WebSocket) -> None:
    """处理机器人状态消息"""
    try:
        status_json = message.split('ROBOT_STATUS:')[1]
        logger.debug(f"收到机器人状态: {status_json[:100]}")
        await manager.broadcast(f"ROBOT_STATUS:{status_json}", sender=sender)

        # 缓存机器人状态供装饰器使用
        import json
        try:
            status = json.loads(status_json)
            manager.update_robot_status(status)
        except json.JSONDecodeError as e:
            logger.warning(f"解析机器人状态JSON失败: {e}")
    except Exception as e:
        logger.error(f"处理机器人状态消息失败: {e}")


async def _forward_to_agents(message: str) -> None:
    """转发消息给所有 agent"""
    try:
        await manager.broadcast_to_agents(message)
    except Exception as e:
        logger.error(f"转发消息到 agent 失败: {e}")


# 消息处理函数映射
_MESSAGE_HANDLERS: dict[str, tuple[Callable[[str, WebSocket], Awaitable[None]], bool]] = {
    "AGENT_CONNECT": (_handle_agent_connect, True),
    "OPERATION_COMPLETE:": (_handle_operation_complete, True),
    "FRAME:": (_handle_frame, False),
    "ROBOT_STATUS:": (_handle_robot_status, False),
    "VOICE_AUDIO_STREAM:": (_forward_to_agents, False),
}


async def _dispatch_message(message: str, websocket: WebSocket, is_agent_ref: list[bool]) -> bool:
    """分发消息到对应的处理器

    Args:
        message: 接收到的消息
        websocket: WebSocket 连接
        is_agent_ref: 引用类型，用于更新是否为 agent 连接

    Returns:
        bool: 是否应该继续处理下一条消息（True=continue, False=break）
    """
    for prefix, (handler, should_continue) in _MESSAGE_HANDLERS.items():
        if message == prefix or message.startswith(prefix):
            if prefix == "AGENT_CONNECT":
                await handler(websocket)
                is_agent_ref[0] = True
            elif prefix in ("FRAME:", "ROBOT_STATUS:"):
                await handler(message, websocket)
            else:
                await handler(message)
            return should_continue

    # 未知消息类型，继续处理
    return True


async def handle_websocket(websocket: WebSocket):
    """WebSocket 处理函数，处理客户端连接和消息"""
    is_agent = False
    is_agent_ref = [is_agent]  # 使用可变对象以便在嵌套函数中更新

    # 接受连接
    success = await manager.connect(websocket)
    if not success:
        return

    try:
        # 接收消息
        while True:
            message = await websocket.receive_text()

            # 处理特殊消息（不需要 continue 的）
            if message == 'VOICE_AUDIO_STREAM_END':
                await _forward_to_agents(message)
                continue

            # 使用消息分发器
            should_continue = await _dispatch_message(message, websocket, is_agent_ref)
            is_agent = is_agent_ref[0]

            if not should_continue:
                continue

    except WebSocketDisconnect:
        logger.info("客户端正常断开连接（WebSocketDisconnect）")
    except ConnectionResetError as e:
        # 典型场景：浏览器/agent 非正常关闭连接，Windows 下会出现 WinError 10054
        logger.warning(f"客户端连接被远端重置（ConnectionResetError）: {e}")
    except RuntimeError as e:
        # websockets 库内部竞态条件（如 keepalive ping 与 write_frame 冲突）
        logger.debug(f"WebSocket 运行时异常（通常为内部竞态）: {e}")
    except Exception as e:
        logger.error(f"WebSocket 未处理异常: {type(e).__name__}: {e}")
    finally:
        await manager.disconnect(websocket, is_agent=is_agent)
