"""操作完成确认管理器"""
import asyncio
import logging
from typing import Dict

logger = logging.getLogger(__name__)


class OperationManager:
    """操作完成确认管理器"""
    
    def __init__(self):
        self.pending_operations: Dict[str, asyncio.Event] = {}  # {operation_id: asyncio.Event}
        self.operation_results: Dict[str, dict] = {}   # {operation_id: result}
    
    def create_operation(self, operation_id: str) -> asyncio.Event:
        """创建一个新的操作等待事件"""
        # logger.info(f"创建操作等待事件: {operation_id}")
        # 统一转换为小写，因为 UUID 不区分大小写，但字典查找区分大小写
        operation_id = operation_id.lower()
        event = asyncio.Event()
        self.pending_operations[operation_id] = event
        return event
    
    def complete_operation(self, operation_id: str, success: bool = True, message: str = "操作完成"):
        """标记操作完成"""
        # 统一转换为小写，因为 UUID 不区分大小写，但字典查找区分大小写
        operation_id = operation_id.lower()
        if operation_id in self.pending_operations:
            self.operation_results[operation_id] = {"success": success, "message": message}
            self.pending_operations[operation_id].set()
            logger.debug(f"操作完成: {operation_id}, 成功: {success}")
        else:
            logger.warning(f"收到操作完成消息，但操作ID不在待处理列表中: {operation_id}, 待处理操作: {list(self.pending_operations.keys())}")
    
    async def wait_for_operation(self, operation_id: str, timeout: float = 30.0) -> dict:
        """等待操作完成"""
        # 统一转换为小写，因为 UUID 不区分大小写，但字典查找区分大小写
        operation_id = operation_id.lower()
        # logger.info(f"等待操作完成: {operation_id}")
        # logger.info(f"pending_operations keys: {list(self.pending_operations.keys())}")
        if operation_id not in self.pending_operations:
            logger.error(f"操作ID不存在: {operation_id}")
            return {"success": False, "message": "操作ID不存在"}
        
        try:
            await asyncio.wait_for(self.pending_operations[operation_id].wait(), timeout=timeout)
            result = self.operation_results.get(operation_id, {"success": False, "message": "未知错误"})
            
            # 清理已完成的操作
            self.pending_operations.pop(operation_id, None)
            self.operation_results.pop(operation_id, None)
            
            return result
        except asyncio.TimeoutError:
            # 清理超时的操作
            self.pending_operations.pop(operation_id, None)
            self.operation_results.pop(operation_id, None)
            return {"success": False, "message": "操作超时"}
