"""总线协议相关路由 - 使用 SQLAlchemy ORM 重构版"""
import json
import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from sqlalchemy import select, delete, update, func
from sqlalchemy.exc import IntegrityError

from config.settings import BASE_DIR
from database import get_db
from database.models.bus_protocol import BusMessage, BusSignal
from models.schemas import (
    BusMessageRequest,
    BusMessageResponse,
    BusSignalRequest,
    BusSignalResponse,
    PaginatedMessageResponse,
    PaginatedSignalResponse,
)

router = APIRouter(prefix="/api/bus-protocol", tags=["bus-protocol"])
logger = logging.getLogger(__name__)


# ========== 消息相关接口 ==========

@router.get("/messages", response_model=PaginatedMessageResponse)
async def get_messages(page: int = 1, page_size: int = 20):
    """获取消息列表（分页）"""
    try:
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 100:
            page_size = 20

        offset = (page - 1) * page_size

        async with get_db() as db:
            # 获取总数
            total_result = await db.execute(select(func.count()).select_from(BusMessage))
            total = total_result.scalar() or 0

            # 获取分页数据
            result = await db.execute(
                select(BusMessage)
                .order_by(BusMessage.id)
                .limit(page_size)
                .offset(offset)
            )
            messages = result.scalars().all()

            items = [
                BusMessageResponse(
                    id=msg.id,
                    is_extended_frame=msg.is_extended_frame,
                    is_fd=msg.is_fd,
                    name=msg.name,
                    description=msg.description or '',
                    created_at=msg.created_at.isoformat() if msg.created_at else None,
                    updated_at=msg.updated_at.isoformat() if msg.updated_at else None,
                )
                for msg in messages
            ]

            total_pages = (total + page_size - 1) // page_size if total > 0 else 0

            return PaginatedMessageResponse(
                items=items,
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages
            )
    except Exception as e:
        logger.error(f"获取消息列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/messages/{message_id}", response_model=BusMessageResponse)
async def get_message(message_id: int):
    """获取单个消息"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(BusMessage).where(BusMessage.id == message_id)
            )
            msg = result.scalar_one_or_none()

            if not msg:
                raise HTTPException(status_code=404, detail="消息不存在")

            return BusMessageResponse(
                id=msg.id,
                is_extended_frame=msg.is_extended_frame,
                is_fd=msg.is_fd,
                name=msg.name,
                description=msg.description or '',
                created_at=msg.created_at.isoformat() if msg.created_at else None,
                updated_at=msg.updated_at.isoformat() if msg.updated_at else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取消息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/messages", response_model=BusMessageResponse)
async def create_message(request: BusMessageRequest):
    """创建消息"""
    try:
        async with get_db() as db:
            new_message = BusMessage(
                id=request.id,
                is_extended_frame=request.is_extended_frame,
                is_fd=request.is_fd,
                name=request.name,
                description=request.description,
            )
            db.add(new_message)
            # flush 以获取生成的值
            await db.flush()

            return BusMessageResponse(
                id=new_message.id,
                is_extended_frame=new_message.is_extended_frame,
                is_fd=new_message.is_fd,
                name=new_message.name,
                description=new_message.description or '',
                created_at=new_message.created_at.isoformat() if new_message.created_at else None,
                updated_at=new_message.updated_at.isoformat() if new_message.updated_at else None,
            )
    except IntegrityError:
        raise HTTPException(status_code=400, detail="消息ID已存在")
    except Exception as e:
        logger.error(f"创建消息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/messages/{message_id}", response_model=BusMessageResponse)
async def update_message(message_id: int, request: BusMessageRequest):
    """更新消息"""
    try:
        async with get_db() as db:
            # 检查消息是否存在
            result = await db.execute(
                select(BusMessage).where(BusMessage.id == message_id)
            )
            msg = result.scalar_one_or_none()
            if not msg:
                raise HTTPException(status_code=404, detail="消息不存在")

            # 如果ID改变，检查新ID是否已存在
            if request.id != message_id:
                result = await db.execute(
                    select(BusMessage).where(BusMessage.id == request.id)
                )
                if result.scalar_one_or_none():
                    raise HTTPException(status_code=400, detail="新消息ID已存在")

            # 更新消息
            msg.id = request.id
            msg.is_extended_frame = request.is_extended_frame
            msg.is_fd = request.is_fd
            msg.name = request.name
            msg.description = request.description

            # 如果ID改变了，需要更新关联的信号
            if request.id != message_id:
                await db.execute(
                    update(BusSignal)
                    .where(BusSignal.message_id == message_id)
                    .values(message_id=request.id)
                )

            return BusMessageResponse(
                id=msg.id,
                is_extended_frame=msg.is_extended_frame,
                is_fd=msg.is_fd,
                name=msg.name,
                description=msg.description or '',
                created_at=msg.created_at.isoformat() if msg.created_at else None,
                updated_at=msg.updated_at.isoformat() if msg.updated_at else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新消息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/messages/{message_id}")
async def delete_message(message_id: int):
    """删除消息（级联删除关联的信号）"""
    try:
        async with get_db() as db:
            result = await db.execute(
                delete(BusMessage).where(BusMessage.id == message_id)
            )
            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="消息不存在")
            return {"success": True, "message": "消息删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除消息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ========== 信号相关接口 ==========

@router.get("/signals", response_model=PaginatedSignalResponse)
async def get_signals(message_id: Optional[int] = None, page: int = 1, page_size: int = 20):
    """获取信号列表（分页，可选按消息ID筛选）"""
    try:
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 100:
            page_size = 20

        offset = (page - 1) * page_size

        async with get_db() as db:
            # 获取总数
            if message_id:
                total_result = await db.execute(
                    select(func.count())
                    .select_from(BusSignal)
                    .where(BusSignal.message_id == message_id)
                )
            else:
                total_result = await db.execute(
                    select(func.count()).select_from(BusSignal)
                )
            total = total_result.scalar() or 0

            # 获取分页数据
            if message_id:
                result = await db.execute(
                    select(BusSignal)
                    .where(BusSignal.message_id == message_id)
                    .order_by(BusSignal.start_bit)
                    .limit(page_size)
                    .offset(offset)
                )
            else:
                result = await db.execute(
                    select(BusSignal)
                    .order_by(BusSignal.message_id, BusSignal.start_bit)
                    .limit(page_size)
                    .offset(offset)
                )
            signals = result.scalars().all()

            items = [
                BusSignalResponse(
                    id=sig.id,
                    message_id=sig.message_id,
                    bit_length=sig.bit_length,
                    factor=sig.factor,
                    is_big_endian=sig.is_big_endian,
                    # 注意：原模型没有 is_float 和 is_signed，从schema中获取
                    is_float=getattr(sig, 'is_float', False),
                    is_signed=getattr(sig, 'is_signed', False),
                    name=sig.name,
                    offset=sig.offset,
                    start_bit=sig.start_bit,
                    description=sig.description or '',
                    created_at=sig.created_at.isoformat() if sig.created_at else None,
                    updated_at=sig.updated_at.isoformat() if sig.updated_at else None,
                )
                for sig in signals
            ]

            total_pages = (total + page_size - 1) // page_size if total > 0 else 0

            return PaginatedSignalResponse(
                items=items,
                total=total,
                page=page,
                page_size=page_size,
                total_pages=total_pages
            )
    except Exception as e:
        logger.error(f"获取信号列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/signals/{signal_id}", response_model=BusSignalResponse)
async def get_signal(signal_id: int):
    """获取单个信号"""
    try:
        async with get_db() as db:
            result = await db.execute(
                select(BusSignal).where(BusSignal.id == signal_id)
            )
            sig = result.scalar_one_or_none()

            if not sig:
                raise HTTPException(status_code=404, detail="信号不存在")

            return BusSignalResponse(
                id=sig.id,
                message_id=sig.message_id,
                bit_length=sig.bit_length,
                factor=sig.factor,
                is_big_endian=sig.is_big_endian,
                is_float=getattr(sig, 'is_float', False),
                is_signed=getattr(sig, 'is_signed', False),
                name=sig.name,
                offset=sig.offset,
                start_bit=sig.start_bit,
                description=sig.description or '',
                created_at=sig.created_at.isoformat() if sig.created_at else None,
                updated_at=sig.updated_at.isoformat() if sig.updated_at else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取信号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/signals", response_model=BusSignalResponse)
async def create_signal(request: BusSignalRequest):
    """创建信号"""
    try:
        async with get_db() as db:
            # 检查消息是否存在
            result = await db.execute(
                select(BusMessage).where(BusMessage.id == request.message_id)
            )
            if not result.scalar_one_or_none():
                raise HTTPException(status_code=404, detail="消息不存在")

            new_signal = BusSignal(
                message_id=request.message_id,
                bit_length=request.bit_length,
                factor=request.factor,
                is_big_endian=request.is_big_endian,
                name=request.name,
                offset=request.offset,
                start_bit=request.start_bit,
                description=request.description,
            )
            db.add(new_signal)
            await db.flush()

            return BusSignalResponse(
                id=new_signal.id,
                message_id=new_signal.message_id,
                bit_length=new_signal.bit_length,
                factor=new_signal.factor,
                is_big_endian=new_signal.is_big_endian,
                is_float=getattr(new_signal, 'is_float', False),
                is_signed=getattr(new_signal, 'is_signed', False),
                name=new_signal.name,
                offset=new_signal.offset,
                start_bit=new_signal.start_bit,
                description=new_signal.description or '',
                created_at=new_signal.created_at.isoformat() if new_signal.created_at else None,
                updated_at=new_signal.updated_at.isoformat() if new_signal.updated_at else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"创建信号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/signals/{signal_id}", response_model=BusSignalResponse)
async def update_signal(signal_id: int, request: BusSignalRequest):
    """更新信号"""
    try:
        async with get_db() as db:
            # 检查信号是否存在
            result = await db.execute(
                select(BusSignal).where(BusSignal.id == signal_id)
            )
            sig = result.scalar_one_or_none()
            if not sig:
                raise HTTPException(status_code=404, detail="信号不存在")

            # 检查消息是否存在
            result = await db.execute(
                select(BusMessage).where(BusMessage.id == request.message_id)
            )
            if not result.scalar_one_or_none():
                raise HTTPException(status_code=404, detail="消息不存在")

            # 更新信号
            sig.message_id = request.message_id
            sig.bit_length = request.bit_length
            sig.factor = request.factor
            sig.is_big_endian = request.is_big_endian
            sig.name = request.name
            sig.offset = request.offset
            sig.start_bit = request.start_bit
            sig.description = request.description

            return BusSignalResponse(
                id=sig.id,
                message_id=sig.message_id,
                bit_length=sig.bit_length,
                factor=sig.factor,
                is_big_endian=sig.is_big_endian,
                is_float=getattr(sig, 'is_float', False),
                is_signed=getattr(sig, 'is_signed', False),
                name=sig.name,
                offset=sig.offset,
                start_bit=sig.start_bit,
                description=sig.description or '',
                created_at=sig.created_at.isoformat() if sig.created_at else None,
                updated_at=sig.updated_at.isoformat() if sig.updated_at else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"更新信号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/signals/{signal_id}")
async def delete_signal(signal_id: int):
    """删除信号"""
    try:
        async with get_db() as db:
            result = await db.execute(
                delete(BusSignal).where(BusSignal.id == signal_id)
            )
            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="信号不存在")
            return {"success": True, "message": "信号删除成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"删除信号失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ========== 导入功能 ==========

@router.post("/import")
async def import_from_cheryet():
    """从cheryET.json导入总线协议数据"""
    try:
        # 读取cheryET.json文件
        cheryet_file = BASE_DIR / "tests" / "cheryET.json"
        if not cheryet_file.exists():
            raise HTTPException(status_code=404, detail="cheryET.json文件不存在")

        with open(cheryet_file, 'r', encoding='utf-8') as f:
            data = json.load(f)

        if 'messages' not in data:
            raise HTTPException(status_code=400, detail="JSON格式错误：缺少messages字段")

        async with get_db() as db:
            # 清空现有数据
            await db.execute(delete(BusSignal))
            await db.execute(delete(BusMessage))

            # 导入消息和信号
            imported_messages = 0
            imported_signals = 0

            for message_data in data['messages']:
                # 创建消息
                msg = BusMessage(
                    id=message_data.get('id'),
                    is_extended_frame=message_data.get('is_extended_frame', False),
                    is_fd=message_data.get('is_fd', False),
                    name=message_data.get('name', ''),
                    description=message_data.get('description', ''),
                )
                db.add(msg)
                # flush 确保 message 在数据库中
                await db.flush()
                imported_messages += 1

                # 插入信号
                if 'signals' in message_data and message_data['signals']:
                    for signal_data in message_data['signals']:
                        sig = BusSignal(
                            message_id=message_data.get('id'),
                            bit_length=signal_data.get('bit_length', 0),
                            factor=str(signal_data.get('factor', '1')),
                            is_big_endian=signal_data.get('is_big_endian', False),
                            name=signal_data.get('name', ''),
                            offset=str(signal_data.get('offset', '0')),
                            start_bit=signal_data.get('start_bit', 0),
                            description=signal_data.get('description', ''),
                        )
                        db.add(sig)
                        imported_signals += 1

            return {
                "success": True,
                "message": f"导入成功：{imported_messages} 条消息，{imported_signals} 个信号",
                "imported_messages": imported_messages,
                "imported_signals": imported_signals
            }
    except HTTPException:
        raise
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="cheryET.json文件不存在")
    except json.JSONDecodeError as e:
        logger.error(f"解析JSON失败: {e}")
        raise HTTPException(status_code=400, detail=f"JSON格式错误: {str(e)}")
    except Exception as e:
        logger.error(f"导入失败: {e}")
        raise HTTPException(status_code=500, detail=f"导入失败: {str(e)}")
