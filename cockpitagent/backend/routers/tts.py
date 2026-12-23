"""TTS (Text-to-Speech) 语音合成路由"""
import logging
from fastapi import APIRouter
from pydantic import BaseModel

from managers.connection_manager import ConnectionManager

router = APIRouter(prefix="/api/tts", tags=["tts"])
logger = logging.getLogger(__name__)

# 全局连接管理器（将在main.py中注入）
manager: ConnectionManager = None  # type: ignore


def set_manager(mgr: ConnectionManager):
    """设置连接管理器实例"""
    global manager
    manager = mgr


class TTSRequest(BaseModel):
    text: str


class AudioPlayRequest(BaseModel):
    audio: str  # Base64编码的PCM音频数据
    sampleRate: int = 16000


@router.post("/speak")
async def speak_text(request: TTSRequest):
    """将文字发送到车端进行语音播放（TTS）
    
    TODO: 后续实现调用agent.py的文字转语音服务
    """
    return {"success": True, "message": "语音播放请求已接收", "text": request.text}


@router.post("/play-audio")
async def play_audio(request: AudioPlayRequest):
    """将录制的音频发送到agent端播放
    
    通过WebSocket广播给agent连接
    """
    if manager is None:
        logger.error("ConnectionManager未初始化")
        return {"success": False, "message": "服务器内部错误"}
    # 构造消息并广播给agent
    message = f"VOICE_AUDIO:{request.audio}:{request.sampleRate}"
    await manager.broadcast_to_agents(message)
    
    logger.info(f"语音音频已广播给agent，数据长度: {len(request.audio)}")
    return {"success": True, "message": "语音音频已发送"}
