"""WebSocket 连接管理器"""
import logging
from typing import List, Optional

from fastapi import WebSocket
from fastapi.websockets import WebSocketDisconnect

logger = logging.getLogger(__name__)


class ConnectionManager:
    """WebSocket 连接管理器"""

    def __init__(self):
        self.active_connections: List[WebSocket] = []
        self.latest_frame: Optional[str] = None
        # Monotonic version used to reject stale post-action camera frames.
        self.latest_frame_seq: int = 0
        self.agent_connections: List[WebSocket] = []  # 专门用于agent连接
        self.latest_robot_status: Optional[dict] = None  # 机器人状态缓存
    
    async def connect(self, websocket: WebSocket, is_agent: bool = False):
        """接受新的 WebSocket 连接"""
        await websocket.accept()
        
        if is_agent:
            self.agent_connections.append(websocket)
            # logger.info(f"新agent连接，当前agent数: {len(self.agent_connections)}")
        else:
            self.active_connections.append(websocket)
            client_count = len(self.active_connections)
            # logger.info(f"新客户端连接，当前客户端数: {client_count}")
            
            # 发送最新帧给新客户端
            if self.latest_frame:
                try:
                    await websocket.send_text(self.latest_frame)
                    # logger.info("已向新客户端发送最新帧")
                except Exception as e:
                    logger.error(f"发送最新帧失败: {e}")
                    await self.disconnect(websocket, is_agent)
                    return False
        return True
    
    async def disconnect(self, websocket: WebSocket, is_agent: bool = False):
        """断开 WebSocket 连接"""
        if is_agent and websocket in self.agent_connections:
            self.agent_connections.remove(websocket)
            # logger.info(f"agent断开，当前agent数: {len(self.agent_connections)}")
        elif websocket in self.active_connections:
            self.active_connections.remove(websocket)
            # logger.info(f"客户端断开，当前客户端数: {len(self.active_connections)}")
        else:
            # 尝试从两个列表中都移除（以防万一）
            if websocket in self.agent_connections:
                self.agent_connections.remove(websocket)
                # logger.info("从agent_connections中移除了WebSocket")
            if websocket in self.active_connections:
                self.active_connections.remove(websocket)
                # logger.info("从active_connections中移除了WebSocket")
    
    async def broadcast(self, message: str, sender: Optional[WebSocket] = None):
        """广播消息给所有客户端（除了发送者）

        Returns:
            int: 成功广播到的客户端数量
        """
        disconnected_clients = []
        broadcast_count = 0

        for connection in self.active_connections:
            if connection != sender:
                try:
                    await connection.send_text(message)
                    broadcast_count += 1
                except (WebSocketDisconnect, ConnectionResetError, RuntimeError) as e:
                    # 客户端已断开或连接被重置，记录并标记为待清理
                    # RuntimeError 包含 websockets 库内部的竞态条件异常
                    disconnected_clients.append(connection)
                except Exception as e:
                    logger.warning(f"广播消息失败: {e}")
                    disconnected_clients.append(connection)

        # 移除已断开的客户端
        for client in disconnected_clients:
            await self.disconnect(client)

        # 记录广播结果
        if broadcast_count > 0:
            logger.debug(f"广播消息成功: {broadcast_count} 个客户端")
        elif len(self.active_connections) > 0:
            logger.warning(f"广播消息失败: {len(self.active_connections)} 个活跃连接，但成功发送 0 个")

        return broadcast_count
    
    def update_latest_frame(self, frame: str):
        """更新最新帧"""
        self.latest_frame = frame
        self.latest_frame_seq += 1

    def get_latest_frame_snapshot(self) -> tuple[int, Optional[str]]:
        """Return the current frame and its monotonic version together."""
        return self.latest_frame_seq, self.latest_frame
    
    async def broadcast_to_agents(self, message: str):
        """广播消息给所有agent"""
        disconnected_agents = []
        broadcast_count = 0
        
        for agent in self.agent_connections:
            try:
                await agent.send_text(message)
                broadcast_count += 1
            except (WebSocketDisconnect, ConnectionResetError, RuntimeError) as e:
                # RuntimeError 包含 websockets 库内部的竞态条件异常
                disconnected_agents.append(agent)
            except Exception as e:
                logger.warning(f"向agent广播消息失败: {e}")
                disconnected_agents.append(agent)
        
        # 移除已断开的agent
        for agent in disconnected_agents:
            await self.disconnect(agent, is_agent=True)
        
        # logger.info(f"向 {broadcast_count} 个agent广播消息: {message[:50]}")
        return broadcast_count > 0

    def update_robot_status(self, status: dict):
        """更新机器人状态缓存"""
        self.latest_robot_status = status

    def is_robot_ready(self) -> bool:
        """检查机械臂是否处于正常状态（Mode 5: 使能且空闲）

        Returns:
            bool: True if robot is ready (mode == 5), False otherwise
        """
        if self.latest_robot_status is None:
            return False
        return self.latest_robot_status.get("mode") == 5

    def get_robot_status(self) -> Optional[dict]:
        """获取当前机械臂状态

        Returns:
            Optional[dict]: 机器人状态字典，如果未收到过状态则返回None
        """
        return self.latest_robot_status

    def get_robot_mode_name(self) -> Optional[str]:
        """获取机械臂模式名称

        Returns:
            Optional[str]: 模式名称，如果未收到过状态则返回None
        """
        if self.latest_robot_status is None:
            return None
        return self.latest_robot_status.get("mode_name")
