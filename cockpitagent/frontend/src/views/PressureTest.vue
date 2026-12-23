<template>
  <div class="camera-container">
    <!-- 日志侧边栏按钮 -->
    <div class="log-toggle" @click="toggleLogDrawer">
      <span class="log-arrow" :class="{ 'open': logDrawerVisible }">▶</span>
      <span class="log-text">日志</span>
    </div>
    
    <!-- 日志 Drawer -->
    <el-drawer
      v-model="logDrawerVisible"
      title="操作日志"
      direction="rtl"
      size="400px"
    >
      <div class="log-content">
        <div class="log-header">
          <el-button size="small" @click="clearLogs">清空日志</el-button>
        </div>
        <div class="log-list" ref="logListRef">
          <div
            v-for="(log, index) in logs"
            :key="index"
            class="log-item"
            :class="log.type"
          >
            <div class="log-time">{{ log.time }}</div>
            <div class="log-message">{{ log.message }}</div>
          </div>
          <div v-if="logs.length === 0" class="log-empty">暂无日志</div>
        </div>
      </div>
    </el-drawer>

    <!-- 总线验证配置对话框 -->
    <el-dialog
      v-model="busVerificationDialogVisible"
      width="600px"
      :close-on-click-modal="false"
      title="总线验证配置"
    >
      <el-form :model="busVerificationForm" label-width="140px">
        <el-form-item label="选择消息" required>
          <el-select
            v-model="busVerificationForm.messageId"
            placeholder="请选择数据库中的消息"
            clearable
            style="width: 100%"
            :loading="isLoadingMessages"
            @change="handleMessageChange"
          >
            <el-option
              v-for="msg in messagesList"
              :key="msg.id"
              :label="`${msg.name} (ID: ${msg.id})`"
              :value="msg.id"
            />
          </el-select>
        </el-form-item>
        
        <el-form-item label="消息信息号字段" required>
          <el-select
            v-model="busVerificationForm.signalId"
            placeholder="请选择消息信息号字段"
            clearable
            style="width: 100%"
            :loading="isLoadingSignals"
            :disabled="!busVerificationForm.messageId"
          >
            <el-option
              v-for="signal in signalsList"
              :key="signal.id"
              :label="`${signal.name} (ID: ${signal.id})`"
              :value="signal.id"
            />
          </el-select>
        </el-form-item>
        
        <el-form-item label="比较运算符" required>
          <el-select
            v-model="busVerificationForm.operator"
            placeholder="请选择比较运算符"
            style="width: 100%"
          >
            <el-option label="大于" value="gt" />
            <el-option label="等于" value="eq" />
            <el-option label="小于" value="lt" />
            <el-option label="大于等于" value="gte" />
            <el-option label="小于等于" value="lte" />
          </el-select>
        </el-form-item>
        
        <el-form-item label="比较值" required>
          <el-input-number
            v-model="busVerificationForm.value"
            :precision="2"
            :step="0.01"
            style="width: 100%"
            placeholder="请输入数值（可以是小数）"
          />
        </el-form-item>
      </el-form>
      
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="busVerificationDialogVisible = false">取消</el-button>
          <el-button 
            type="primary" 
            @click="confirmBusVerification"
            :disabled="!busVerificationForm.messageId || !busVerificationForm.signalId || !busVerificationForm.operator || busVerificationForm.value === null || busVerificationForm.value === undefined"
          >
            确认
          </el-button>
        </span>
      </template>
    </el-dialog>
    
    <PageHeader title="远程操作" :icon="Lightning">
      <ConnectionStatus
        ref="connectionStatusRef"
        @frame="handleFrame"
        @message="handleMessage"
      />
    </PageHeader>
    <div class="main-content-wrapper" :class="{ resizing: isResizing }">
      <!-- 左侧：虚拟座舱 -->
      <div class="cockpit-wrapper" :style="{ width: cockpitWidth + 'px' }">
        <Cockpit2D :width="cockpitWidth" @serialCommand="handleSerialCommand" />
      </div>
      <!-- 分割栏 -->
      <div 
        class="resize-handle" 
        @mousedown="startResize"
        @touchstart="startResize"
      ></div>
      <!-- 右侧：摄像头画面 -->
      <div class="camera-content" :class="{ 'operation-disabled': isOperationInProgress }" @mousemove="handleMouseMove" @mouseleave="handleMouseLeave" @click="handleClick" @dblclick="handleDoubleClick" @mousedown="handleMouseDown" @mouseup="handleMouseUp" @contextmenu="handleContextMenu" @touchstart="handleTouchStart" @touchmove="handleTouchMove" @touchend="handleTouchEnd">
      <div v-if="frameSrc" class="camera-image-wrapper">
        <img
          :src="frameSrc"
          alt="Camera Feed"
          class="camera-image"
          ref="cameraImage"
        />
        <!-- Bbox overlay -->
        <div v-if="screenBbox" class="bbox-overlay">
          <div
            class="bbox-box"
            :style="{
              left: (screenBbox.x_960 / 960 * 100) + '%',
              top: (screenBbox.y_720 / 720 * 100) + '%',
              width: (screenBbox.width_960 / 960 * 100) + '%',
              height: (screenBbox.height_720 / 720 * 100) + '%'
            }"
          >
            <div class="bbox-label">屏幕区域</div>
            <div class="bbox-info">
              <div>960×720: ({{ screenBbox.x_960 }}, {{ screenBbox.y_720 }})</div>
              <div>尺寸: {{ screenBbox.width_960 }}×{{ screenBbox.height_720 }}</div>
            </div>
          </div>
        </div>
      </div>
      <div v-else class="no-video">
        <p>等待视频流...</p>
      </div>
      <div
        v-if="showTooltip && pixelCoords"
        class="pixel-tooltip"
        :style="{ left: tooltipX + 'px', top: tooltipY + 'px' }"
      >
        <div class="tooltip-line">960×720: ({{ pixelCoords.x }}, {{ pixelCoords.y }})</div>
        <div class="tooltip-line">1280×960: ({{ pixelCoords.x1280 }}, {{ pixelCoords.y960 }})</div>
        <div class="tooltip-line">4000×3000: ({{ pixelCoords.x4000 }}, {{ pixelCoords.y3000 }})</div>
      </div>
      
      <!-- 操作进行中的蒙层 -->
      <div v-if="isOperationInProgress" class="operation-overlay">
        <div class="operation-loading">
          <div class="loading-spinner"></div>
          <div class="loading-text">{{ getOperationText() }}...</div>
        </div>
      </div>
      </div>
    </div>
    
    <!-- 底部控制按钮 -->
    <div class="camera-controls">
      <!-- 远程语音控制按钮 -->
      <div class="voice-control-input">
        <button
          type="button"
          class="btn-voice-record"
          :class="{ recording: isVoiceRecording || isPressingVoiceButton }"
          :style="(isVoiceRecording || isPressingVoiceButton) ? 'background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%); box-shadow: 0 4px 12px rgba(239, 68, 68, 0.4);' : ''"
          @mousedown.prevent="handleVoiceControlStart"
          @touchstart.prevent="handleVoiceControlStart"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            width="20"
            height="20"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          >
            <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"></path>
            <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
            <line x1="12" y1="19" x2="12" y2="23"></line>
            <line x1="8" y1="23" x2="16" y2="23"></line>
          </svg>
          <span>{{ isVoiceRecording ? '松开 结束远程语音' : '按住 发送远程语音' }}</span>
        </button>
      </div>
      <div class="switch-container">
        <el-popover
          placement="top"
          trigger="click"
          :width="200"
        >
          <template #reference>
            <el-switch
              v-model="enableClick"
              active-text="点击"
            />
          </template>
          <div class="popover-content">
            <p><strong>点击功能</strong></p>
            <p>打开后，单击摄像头画面会触发机器人执行点击操作</p>
          </div>
        </el-popover>
        <el-popover
          placement="top"
          trigger="click"
          :width="200"
        >
          <template #reference>
            <el-switch
              v-model="enableDoubleClick"
              active-text="双击"
              style="margin-left: 20px;"
            />
          </template>
          <div class="popover-content">
            <p><strong>双击功能</strong></p>
            <p>打开后，双击摄像头画面会触发机器人执行双击操作</p>
          </div>
        </el-popover>
        <el-popover
          placement="top"
          trigger="click"
          :width="200"
        >
          <template #reference>
            <el-switch
              v-model="enableSwipe"
              active-text="滑动"
              style="margin-left: 20px;"
            />
          </template>
          <div class="popover-content">
            <p><strong>滑动功能</strong></p>
            <p>打开后，使用鼠标右键拖动或在移动端手指滑动拖动会触发机器人执行滑动操作</p>
          </div>
        </el-popover>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, nextTick, computed } from 'vue'
import { ElButton, ElMessage, ElSwitch, ElPopover, ElDrawer, ElDialog, ElForm, ElFormItem, ElInputNumber, ElScrollbar, ElRadioGroup, ElRadio } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { Lightning, Opportunity } from '@element-plus/icons-vue'
import type { LoadingInstance } from 'element-plus/es/components/loading/src/loading'
import { API_BASE_URL, API_ENDPOINTS, getApiUrl, WS_URL } from '@/config/api'
import ConnectionStatus from '@/components/ConnectionStatus.vue'
import Cockpit2D from '@/components/Cockpit2D.vue'

// 生产环境性能优化：禁用console.log以减少性能开销
if (import.meta.env.PROD) {
  const noop = () => {}
  console.log = noop
  console.debug = noop
  console.info = noop
  // 保留 console.warn 和 console.error 以便排查问题
}

// 响应式数据
const frameSrc = ref('')
const showTooltip = ref(false)
const pixelCoords = ref<{
  x: number
  y: number
  x1280: number
  y960: number
  x4000: number
  y3000: number
} | null>(null)
const tooltipX = ref(0)
const tooltipY = ref(0)
const loadingInstance = ref<LoadingInstance | null>(null)

// 操作状态管理
const isOperationInProgress = ref(false)
const currentOperationType = ref<'click' | 'double_click' | 'swipe' | 'recording'| ''>('')
const enableClick = ref(false)
const enableDoubleClick = ref(false)
const enableSwipe = ref(false)
const clickTimer = ref<ReturnType<typeof setTimeout> | null>(null)
const asyncVerificationCheckTimer = ref<ReturnType<typeof setInterval> | null>(null)
const isDragging = ref(false)
const dragStartCoords = ref<{
  x: number
  y: number
  x4000: number
  y3000: number
} | null>(null)
// 最小滑动距离（像素），在4000×3000分辨率下，50像素约等于208像素
const MIN_SWIPE_DISTANCE = 50

// 远程语音控制相关（从 AI 测试页面迁移）
const isVoiceRecording = ref(false) // 远程语音控制录音状态
const isPressingVoiceButton = ref(false) // 是否正在按住远程语音按钮
const voiceRecordStartTime = ref<number | null>(null) // 语音录制开始时间
let audioContext: AudioContext | null = null
let audioProcessor: AudioWorkletNode | null = null
let voiceMediaStream: MediaStream | null = null // 远程语音控制的媒体流
let voiceStreamWebSocket: WebSocket | null = null // 用于实时发送音频流的WebSocket
let audioWorkletModuleUrl: string | null = null // AudioWorklet 模块 URL，避免重复创建
let audioWorkletPreloaded = false // AudioWorklet 模块是否已预加载
let preloadAudioContext: AudioContext | null = null // 用于预加载的 AudioContext
let preloadedMediaStream: MediaStream | null = null // 预获取的媒体流
let isPreloadingResources = false // 是否正在预加载资源

// 日志相关
const logDrawerVisible = ref(false)
const logs = ref<Array<{
  time: string
  message: string
  type: 'info' | 'success' | 'warning' | 'error'
}>>([])

// 总线验证配置相关
const busVerificationDialogVisible = ref(false)
const busVerificationForm = ref({
  messageId: null as number | null,
  signalId: null as number | null,
  operator: '' as 'gt' | 'eq' | 'lt' | 'gte' | 'lte' | '',
  value: null as number | null
})
const messagesList = ref<Array<{ id: number; name: string; description: string }>>([])
const signalsList = ref<Array<{ id: number; name: string; message_id: number }>>([])
const isLoadingMessages = ref(false)
const isLoadingSignals = ref(false)
const currentStepIndexForBusVerification = ref<number | null>(null)

// ========== 远程语音控制逻辑（从 AI 测试页面迁移） ==========
// 连接音频流WebSocket（支持自动重连）
const connectVoiceStreamWebSocket = () => {
  return new Promise<void>((resolve, reject) => {
    try {
      // 如果已连接，直接返回
      if (voiceStreamWebSocket && voiceStreamWebSocket.readyState === WebSocket.OPEN) {
        resolve()
        return
      }

      // 如果正在连接中，等待连接完成
      if (voiceStreamWebSocket && voiceStreamWebSocket.readyState === WebSocket.CONNECTING) {
        const checkInterval = setInterval(() => {
          if (voiceStreamWebSocket && voiceStreamWebSocket.readyState === WebSocket.OPEN) {
            clearInterval(checkInterval)
            resolve()
          } else if (voiceStreamWebSocket && voiceStreamWebSocket.readyState === WebSocket.CLOSED) {
            clearInterval(checkInterval)
            // 连接失败，重新连接
            connectVoiceStreamWebSocket().then(resolve).catch(reject)
          }
        }, 100)
        return
      }

      // 创建新连接
      const ws = new WebSocket(WS_URL)

      ws.onopen = () => {
        console.log('音频流WebSocket已连接')
        voiceStreamWebSocket = ws
        resolve()
      }

      ws.onerror = (error) => {
        console.error('音频流WebSocket连接错误:', error)
        reject(error)
      }

      ws.onclose = () => {
        console.log('音频流WebSocket已关闭')
        if (voiceStreamWebSocket === ws) {
          voiceStreamWebSocket = null
        }
      }
    } catch (error) {
      reject(error)
    }
  })
}

// 断开音频流WebSocket
const disconnectVoiceStreamWebSocket = () => {
  if (voiceStreamWebSocket) {
    try {
      if (voiceStreamWebSocket.readyState === WebSocket.OPEN) {
        voiceStreamWebSocket.send('VOICE_AUDIO_STREAM_END')
      }
      voiceStreamWebSocket.close()
    } catch (error) {
      console.error('关闭音频流WebSocket失败:', error)
    }
    voiceStreamWebSocket = null
  }
}

// 预加载 AudioWorklet 模块（在页面加载时提前初始化，减少首次录音延迟）
const preloadAudioWorklet = async () => {
  if (audioWorkletPreloaded) return
  
  try {
    // 创建 AudioWorklet 模块代码的 blob URL（提前准备，不占用 AudioContext）
    if (!audioWorkletModuleUrl) {
      const workletCode = `
        class PCMProcessor extends AudioWorkletProcessor {
          process(inputs, outputs, parameters) {
            const input = inputs[0];
            if (input && input.length > 0) {
              const channelData = input[0];
              // 将当前音频帧数据发送到主线程
              this.port.postMessage(channelData);
            }
            return true;
          }
        }
        registerProcessor('pcm-processor', PCMProcessor);
      `
      const blob = new Blob([workletCode], { type: 'application/javascript' })
      audioWorkletModuleUrl = URL.createObjectURL(blob)
    }
    
    // 创建临时的 AudioContext 用于预加载和验证模块
    // 在 iOS 上，提前加载模块有助于"预热"系统，减少后续加载时间
    preloadAudioContext = new (window.AudioContext || (window as any).webkitAudioContext)({ sampleRate: 16000 })
    
    // 预加载模块（验证代码并预热系统）
    await preloadAudioContext.audioWorklet.addModule(audioWorkletModuleUrl)
    audioWorkletPreloaded = true
    console.log('AudioWorklet 模块预加载完成')
    
    // 注意：虽然每个 AudioContext 需要单独加载模块，但预加载可以：
    // 1. 提前验证模块代码是否正确
    // 2. 在 iOS 上预热系统，减少后续加载时间
    // 3. 提前编译模块代码
    
    // 保持预加载的 AudioContext 打开（不关闭），以便在可能的情况下重用
    // 如果内存紧张，可以在实际使用时关闭
  } catch (error) {
    console.warn('预加载 AudioWorklet 失败，将在首次使用时加载:', error)
    // 即使预加载失败，也不影响后续使用
    if (preloadAudioContext) {
      try {
        await preloadAudioContext.close()
      } catch (e) {
        // ignore
      }
      preloadAudioContext = null
    }
  }
}

// 预加载所有语音控制资源（WebSocket 连接和 getUserMedia）
const preloadVoiceResources = async () => {
  if (isPreloadingResources) return
  isPreloadingResources = true
  
  try {
    console.log('开始预加载语音控制资源...')
    
    // 并行预加载 WebSocket 和 getUserMedia
    await Promise.allSettled([
      // 预连接 WebSocket
      (async () => {
        try {
          if (!voiceStreamWebSocket || voiceStreamWebSocket.readyState !== WebSocket.OPEN) {
            await connectVoiceStreamWebSocket()
            console.log('WebSocket 预连接完成')
          }
        } catch (error) {
          console.warn('WebSocket 预连接失败，将在使用时重试:', error)
        }
      })(),
      
      // 预获取 getUserMedia（需要用户权限，可能失败）
      (async () => {
        try {
          // 检查是否已有权限
          const permissions = await navigator.permissions.query({ name: 'microphone' as PermissionName }).catch(() => null)
          
          // 如果权限已授予或未询问，尝试获取流
          if (!permissions || permissions.state === 'granted' || permissions.state === 'prompt') {
            const stream = await navigator.mediaDevices.getUserMedia({
              audio: {
                echoCancellation: true, 
                // 开启降噪 (过滤风扇、空调等稳态噪音)
                noiseSuppression: true, 
                // 开启自动增益 (自动调整音量，人声更突出)
                autoGainControl: true,
                // 采样率对齐 Qwen 模型 (通常 16000)
                sampleRate: 16000, 
                sampleSize: 16,
                channelCount: 1
              }
            })
            
            // 先停止流（我们只是预获取权限，不占用资源）
            stream.getTracks().forEach(track => track.stop())
            console.log('getUserMedia 权限预获取完成')
          } else {
            console.log('麦克风权限未授予，将在使用时请求')
          }
        } catch (error) {
          // 权限被拒绝或需要用户交互，这是正常的
          console.log('getUserMedia 预获取失败（可能需要用户交互）:', error)
        }
      })()
    ])
    
    console.log('语音控制资源预加载完成')
  } catch (error) {
    console.warn('预加载语音控制资源时出错:', error)
  } finally {
    isPreloadingResources = false
  }
}

// 检测是否为触摸设备
const isTouchDevice = () => {
  return 'ontouchstart' in window || navigator.maxTouchPoints > 0
}

// 远程语音控制 - 开始录音
const handleVoiceControlStart = async (event?: MouseEvent | TouchEvent) => {
  if (event) {
    event.preventDefault()
    event.stopPropagation()
  }
  // 如果已经在录制或正在按下，忽略
  if (isVoiceRecording.value || isPressingVoiceButton.value) return

  isPressingVoiceButton.value = true

  // 添加全局事件监听器，确保即使鼠标移出按钮也能正确处理
  const handleGlobalMouseUp = (e: MouseEvent | TouchEvent) => {
    if (isPressingVoiceButton.value) {
      handleVoiceControlStop(e)
    }
    document.removeEventListener('mouseup', handleGlobalMouseUp as any)
    document.removeEventListener('touchend', handleGlobalMouseUp as any)
    document.removeEventListener('touchcancel', handleGlobalMouseUp as any)
  }
  document.addEventListener('mouseup', handleGlobalMouseUp as any)
  document.addEventListener('touchend', handleGlobalMouseUp as any)
  document.addEventListener('touchcancel', handleGlobalMouseUp as any)

  // 针对触摸设备减少延迟（触摸设备通常需要更快的响应）
  // PC 端保留 100ms 延迟以区分快速点击，触摸设备只延迟 30ms
  const delay = isTouchDevice() ? 30 : 100
  await new Promise(resolve => setTimeout(resolve, delay))

  // 如果已经松开，不开始录制
  if (!isPressingVoiceButton.value) return

  try {
    // 确保 WebSocket 已连接（复用预连接的连接）
    await connectVoiceStreamWebSocket()

    // 获取音频流（权限已预获取，应该很快）
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        sampleRate: 16000,
        echoCancellation: true,
        noiseSuppression: true
      }
    })

    // 再次检查是否还在按住
    if (!isPressingVoiceButton.value) {
      stream.getTracks().forEach(track => track.stop())
      return
    }

    voiceMediaStream = stream
    
    // 立即设置录制状态，确保后续的音频数据不会被丢弃
    isVoiceRecording.value = true
    voiceRecordStartTime.value = Date.now()

    // 使用AudioContext + AudioWorklet 处理音频
    audioContext = new (window.AudioContext || (window as any).webkitAudioContext)({ sampleRate: 16000 })

    // 准备模块代码（如果还没有）
    if (!audioWorkletModuleUrl) {
      const workletCode = `
        class PCMProcessor extends AudioWorkletProcessor {
          process(inputs, outputs, parameters) {
            const input = inputs[0];
            if (input && input.length > 0) {
              const channelData = input[0];
              // 将当前音频帧数据发送到主线程
              this.port.postMessage(channelData);
            }
            return true;
          }
        }
        registerProcessor('pcm-processor', PCMProcessor);
      `
      const blob = new Blob([workletCode], { type: 'application/javascript' })
      audioWorkletModuleUrl = URL.createObjectURL(blob)
    }

    // 加载模块（如果已预加载，这里会很快；否则需要加载）
    await audioContext.audioWorklet.addModule(audioWorkletModuleUrl)
    
    const source = audioContext.createMediaStreamSource(stream)
    const workletNode = new AudioWorkletNode(audioContext, 'pcm-processor')

    workletNode.port.onmessage = (event: MessageEvent) => {
      if (!isVoiceRecording.value || !voiceStreamWebSocket || voiceStreamWebSocket.readyState !== WebSocket.OPEN) return

      const inputData = event.data as Float32Array
      const pcmData = new Int16Array(inputData.length)
      for (let i = 0; i < inputData.length; i++) {
        pcmData[i] = Math.max(-32768, Math.min(32767, inputData[i] * 32768))
      }

      // 实时发送音频块到后端
      try {
        const audioBase64 = arrayBufferToBase64(pcmData.buffer)
        voiceStreamWebSocket.send(`VOICE_AUDIO_STREAM:${audioBase64}:16000`)
        // console.log('发送音频流VOICE_AUDIO_STREAM:${audioBase64}:16000')
      } catch (error) {
        console.error('发送音频流失败:', error)
      }
    }

    source.connect(workletNode)
    workletNode.connect(audioContext.destination)
    audioProcessor = workletNode
  } catch (error) {
    console.error('无法访问麦克风:', error)
    alert('无法访问麦克风，请检查权限设置')
    isVoiceRecording.value = false
    isPressingVoiceButton.value = false
    disconnectVoiceStreamWebSocket()
  }
}

// 远程语音控制 - 停止录音并发送
const handleVoiceControlStop = async (event?: MouseEvent | TouchEvent) => {
  if (event) {
    event.preventDefault()
    event.stopPropagation()
  }

  // 如果不在按住状态，直接返回
  if (!isPressingVoiceButton.value) return

  isPressingVoiceButton.value = false

  // 如果还没开始录制（快速点击），直接返回
  if (!isVoiceRecording.value) {
    disconnectVoiceStreamWebSocket()
    return
  }

  isVoiceRecording.value = false
  const duration = voiceRecordStartTime.value
    ? Math.round((Date.now() - voiceRecordStartTime.value) / 1000)
    : 0

  // 发送结束标记
  if (voiceStreamWebSocket && voiceStreamWebSocket.readyState === WebSocket.OPEN) {
    try {
      voiceStreamWebSocket.send('VOICE_AUDIO_STREAM_END')
    } catch (error) {
      console.error('发送结束标记失败:', error)
    }
  }

  // 清理音频资源
  if (audioProcessor) {
    try {
      audioProcessor.port.onmessage = null
    } catch (e) {
      // ignore
    }
    audioProcessor.disconnect()
    audioProcessor = null
  }
  if (audioContext) {
    audioContext.close().catch(() => {})
    audioContext = null
  }
  if (voiceMediaStream) {
    voiceMediaStream.getTracks().forEach(track => track.stop())
    voiceMediaStream = null
  }

  // 断开 WebSocket
  disconnectVoiceStreamWebSocket()

  console.log(`远程语音指令已发送，时长 ${duration} 秒`)
}

// 工具函数：ArrayBuffer 转 base64
const arrayBufferToBase64 = (buffer: ArrayBuffer) => {
  let binary = ''
  const bytes = new Uint8Array(buffer)
  const len = bytes.byteLength
  for (let i = 0; i < len; i++) {
    binary += String.fromCharCode(bytes[i])
  }
  return window.btoa(binary)
}

// 模板引用
const cameraImage = ref<HTMLImageElement | null>(null)

// 屏幕Bbox
const screenBbox = ref<{
  x_960: number
  y_720: number
  width_960: number
  height_720: number
  x_4000: number
  y_3000: number
  width_4000: number
  height_3000: number
} | null>(null)
const logListRef = ref<HTMLElement | null>(null)

// 注意：测试设置现在由后台从数据库读取，前端不再需要读取设置

// HTTP请求工具函数
const sendHttpRequest = async (endpoint: string, data: any, method: string = 'POST'): Promise<any> => {
  try {
    // console.log(`发送HTTP请求到 ${API_BASE_URL}${endpoint}:`, data)
    
    const requestOptions: RequestInit = {
      method: method,
      headers: {
        'Content-Type': 'application/json',
      }
    }
    
    // 只有POST请求才需要body
    if (method === 'POST' && data) {
      requestOptions.body = JSON.stringify(data)
    }
    
    const response = await fetch(`${API_BASE_URL}${endpoint}`, requestOptions)
    
    if (!response.ok) {
      // 尝试获取详细的错误信息
      let errorDetail = response.statusText
      try {
        const errorBody = await response.text()
        console.error(`HTTP错误响应体:`, errorBody)
        errorDetail = errorBody || response.statusText
      } catch (e) {
        // 忽略解析错误
      }
      throw new Error(`HTTP ${response.status}: ${errorDetail}`)
    }
    
    const result = await response.json()
    // console.log(`HTTP请求成功响应:`, result)
    return result
  } catch (error: any) {
    console.error(`HTTP请求失败 ${endpoint}:`, error)
    throw error
  }
}

// 日志相关方法
// 使用防抖优化滚动性能，避免频繁DOM操作
let scrollTimer: ReturnType<typeof requestAnimationFrame> | null = null

const addLog = (message: string, type: 'info' | 'success' | 'warning' | 'error' = 'info') => {
  const now = new Date()
  const time = `${now.getHours().toString().padStart(2, '0')}:${now.getMinutes().toString().padStart(2, '0')}:${now.getSeconds().toString().padStart(2, '0')}.${now.getMilliseconds().toString().padStart(3, '0')}`
  logs.value.push({
    time,
    message,
    type
  })

  // 使用requestAnimationFrame优化滚动性能，减少DOM操作频率
  if (scrollTimer !== null) {
    cancelAnimationFrame(scrollTimer)
  }

  scrollTimer = requestAnimationFrame(() => {
    if (logListRef.value) {
      logListRef.value.scrollTop = logListRef.value.scrollHeight
    }
  })

  // 限制日志数量，最多保留500条
  if (logs.value.length > 500) {
    logs.value.shift()
  }
}

const toggleLogDrawer = () => {
  logDrawerVisible.value = !logDrawerVisible.value
}

const clearLogs = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.PRESSURE_TEST_CLEAR_LOGS), {
      method: 'DELETE'
    })
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    
    const data = await response.json()
    if (data.success) {
      logs.value = []
      addLog('日志已清空（数据库中的日志已删除）', 'info')
      ElMessage({
        message: '所有日志已清空',
        type: 'success',
        duration: 2000
      })
    } else {
      throw new Error(data.error || '清空日志失败')
    }
  } catch (error: any) {
    console.error('清空日志失败:', error)
    ElMessage({
      message: `清空日志失败: ${error.message || '未知错误'}`,
      type: 'error',
      duration: 3000
    })
  }
}

// 获取操作文本
const getOperationText = () => {
  const baseText = (() => {
    switch (currentOperationType.value) {
      case 'click':
        return '正在执行点击操作'
      case 'double_click':
        return '正在执行双击操作'
      case 'swipe':
        return '正在执行滑动操作'
      default:
        return '正在执行操作'
    }
  })()

  return baseText
}

// 处理ConnectionStatus组件的事件
// 用于释放旧的Blob URL
const currentBlobUrl = ref<string | null>(null)

const handleFrame = (base64Data: string) => {
  try {
    // 将base64转换为二进制数据
    const byteCharacters = atob(base64Data)
    const byteNumbers = new Array(byteCharacters.length)
    for (let i = 0; i < byteCharacters.length; i++) {
      byteNumbers[i] = byteCharacters.charCodeAt(i)
    }
    const byteArray = new Uint8Array(byteNumbers)
    const blob = new Blob([byteArray], { type: 'image/jpeg' })

    // 释放旧的Blob URL以避免内存泄漏
    if (currentBlobUrl.value) {
      URL.revokeObjectURL(currentBlobUrl.value)
    }

    // 创建新的Blob URL
    const blobUrl = URL.createObjectURL(blob)
    currentBlobUrl.value = blobUrl
    frameSrc.value = blobUrl
  } catch (error) {
    console.error('处理摄像头帧失败:', error)
  }
}

const handleMessage = (_message: string) => {
  // 可以在这里处理其他消息类型
  // 机器人状态已经在组件内部处理了
}

// 座舱宽度管理 - 根据屏幕尺寸动态设置初始宽度
const getInitialCockpitWidth = () => {
  const screenWidth = window.innerWidth
  // iPad 横屏通常 1024px - 1366px，竖屏 768px - 1024px
  // 小屏幕：320px，中等屏幕：380px，大屏幕：450px
  if (screenWidth < 768) {
    return 320  // 手机竖屏
  } else if (screenWidth < 1024) {
    return 350  // 手机横屏/小平板
  } else if (screenWidth < 1280) {
    return 380  // iPad 竖屏
  } else if (screenWidth < 1440) {
    return 400  // iPad 横屏
  } else {
    return 450  // 桌面大屏
  }
}

const cockpitWidth = ref(getInitialCockpitWidth())
const isResizing = ref(false)
const resizeStartX = ref(0)
const resizeStartWidth = ref(getInitialCockpitWidth())

const startResize = (event: MouseEvent | TouchEvent) => {
  isResizing.value = true
  if (event instanceof MouseEvent) {
    resizeStartX.value = event.clientX
  } else {
    resizeStartX.value = event.touches[0].clientX
  }
  resizeStartWidth.value = cockpitWidth.value
  event.preventDefault()
}

const handleResize = (event: MouseEvent | TouchEvent) => {
  if (!isResizing.value) return
  
  event.preventDefault()
  
  let clientX = 0
  if (event instanceof MouseEvent) {
    clientX = event.clientX
  } else {
    clientX = event.touches[0].clientX
  }
  
  const deltaX = clientX - resizeStartX.value
  const newWidth = Math.max(300, Math.min(800, resizeStartWidth.value + deltaX))
  cockpitWidth.value = newWidth
}

const stopResize = () => {
  isResizing.value = false
}

// 监听窗口事件
onMounted(() => {
  window.addEventListener('mousemove', handleResize)
  window.addEventListener('mouseup', stopResize)
  window.addEventListener('touchmove', handleResize)
  window.addEventListener('touchend', stopResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', handleResize)
  window.removeEventListener('mouseup', stopResize)
  window.removeEventListener('touchmove', handleResize)
  window.removeEventListener('touchend', stopResize)
})

// 处理串口命令
const connectionStatusRef = ref<InstanceType<typeof ConnectionStatus> | null>(null)
const handleSerialCommand = async (command: string) => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.SERIAL_COMMAND), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ command }),
    })
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    
    const result = await response.json()
    
    if (result.success) {
      addLog(`串口命令执行成功: ${command}`, 'success')
    } else {
      addLog(`串口命令执行失败: ${result.message || command}`, 'error')
    }
  } catch (error) {
    console.error('发送串口命令失败:', error)
    addLog(`发送串口命令失败: ${error instanceof Error ? error.message : String(error)}`, 'error')
  }
}

// 屏幕状态验证函数
const verifyScreenState = async (expectedState: any): Promise<boolean> => {
  if (!frameSrc.value) {
    addLog('无法获取当前屏幕图像进行验证', 'warning')
    return false
  }
  addLog('开始执行屏幕状态验证...', 'info')
  addLog(`预期屏幕状态类型: ${typeof expectedState}`, 'info')
  addLog(`预期屏幕状态内容: ${JSON.stringify(expectedState)}`, 'info')
  
  try {
    const base64Data = frameSrc.value.includes(',') 
      ? frameSrc.value.split(',')[1] 
      : frameSrc.value.replace(/^data:image\/\w+;base64,/, '')
    
    // 确保 expectedState 是一个对象
    let processedExpectedState = expectedState
    if (typeof expectedState === 'string') {
      try {
        processedExpectedState = JSON.parse(expectedState)
      } catch (e) {
        addLog(`解析预期屏幕状态失败: ${e}`, 'error')
        return false
      }
    }
    
    const response = await sendHttpRequest(API_ENDPOINTS.VERIFY_SCREEN_STATE, {
      image_base64: base64Data,
      expected_screen_state: processedExpectedState
    })
    addLog(`屏幕状态验证结果: ${response.success}`, 'info')
    if (response.success) {
      addLog(`屏幕状态验证结果: ${response.is_consistent}`, 'info')
      if (response.is_consistent) {
        addLog('屏幕状态验证通过', 'success')
        return true
      } else {
        addLog(`屏幕状态验证失败: ${response.message}`, 'error')
        return false
      }
    } else {
      addLog(`屏幕状态验证失败: ${response.error}`, 'error')
      return false
    }
  } catch (error: any) {
    addLog(`屏幕状态验证异常: ${error.message || '未知错误'}`, 'error')
    return false
  }
}

// 黑屏检测函数
async function checkBlackScreen(): Promise<boolean> {
  if (!frameSrc.value) {
    addLog('没有可用的摄像头画面，跳过黑屏检测', 'warning')
    return false
  }

  // 从当前显示的图片中获取base64数据
  const base64Data = frameSrc.value.split('data:image/jpeg;base64,')[1]
  if (!base64Data) {
    addLog('无法获取图片数据，跳过黑屏检测', 'warning')
    return false
  }

  try {
    addLog('开始黑屏检测...', 'info')
    const response = await sendHttpRequest(API_ENDPOINTS.CHECK_BLACKSCREEN, {
      image_base64: base64Data
    })
    
    if (response.success) {
      addLog(`黑屏检测结果: ${response.result}`, 'info')
      return false
    } else {
      addLog(`检测到屏幕异常或发现其他异常: ${response.error}`, 'error')
      return true
    }
  } catch (error: any) {
    addLog(`黑屏检测请求失败: ${error.message || '未知错误'}`, 'error')
    return true
  }
}


// 打开总线验证配置对话框
const openBusVerificationDialog = async () => {
  // 重置表单
  busVerificationForm.value = {
    messageId: null,
    signalId: null,
    operator: '',
    value: null
  }
  signalsList.value = []
  
  // 加载消息列表
  await loadMessagesList()
  
  // 显示对话框
  busVerificationDialogVisible.value = true
}

// 加载消息列表
const loadMessagesList = async () => {
  try {
    isLoadingMessages.value = true
    // 使用较大的page_size获取所有消息
    const response = await sendHttpRequest(`${API_ENDPOINTS.BUS_PROTOCOL_MESSAGES}?page=1&page_size=1000`, null, 'GET')
    
    if (response && response.items) {
      messagesList.value = response.items
      addLog(`加载消息列表成功，共 ${response.items.length} 条消息`, 'info')
    } else {
      messagesList.value = []
      addLog('加载消息列表失败: 响应格式错误', 'error')
    }
  } catch (error: any) {
    console.error('加载消息列表失败:', error)
    addLog(`加载消息列表失败: ${error.message || '未知错误'}`, 'error')
    messagesList.value = []
  } finally {
    isLoadingMessages.value = false
  }
}

// 处理消息选择变化
const handleMessageChange = async (messageId: number | null) => {
  // 重置信号选择
  busVerificationForm.value.signalId = null
  signalsList.value = []
  
  if (!messageId) {
    return
  }
  
  // 加载该消息下的信号列表
  try {
    isLoadingSignals.value = true
    // 使用较大的page_size获取该消息下的所有信号
    const response = await sendHttpRequest(
      `${API_ENDPOINTS.BUS_PROTOCOL_SIGNALS}?message_id=${messageId}&page=1&page_size=1000`,
      null,
      'GET'
    )
    
    if (response && response.items) {
      signalsList.value = response.items
      addLog(`加载信号列表成功，共 ${response.items.length} 个信号`, 'info')
    } else {
      signalsList.value = []
      addLog('加载信号列表失败: 响应格式错误', 'error')
    }
  } catch (error: any) {
    console.error('加载信号列表失败:', error)
    addLog(`加载信号列表失败: ${error.message || '未知错误'}`, 'error')
    signalsList.value = []
  } finally {
    isLoadingSignals.value = false
  }
}

const handleMouseMove = (event: MouseEvent) => {
  if (!cameraImage.value) {
    return
  }
  
  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  
  // 计算鼠标相对于图片的位置
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top
  
  // 检查是否在图片范围内
  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    // 先将实际显示坐标转换为960×720标准坐标
    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    // 转换为 1280×960 坐标
    const x1280 = Math.floor(x_960 * (1280 / 960))
    const y960 = Math.floor(y_720 * (960 / 720))

    // 转换为 4000×3000 坐标
    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    pixelCoords.value = {
      x: x_960,
      y: y_720,
      x1280: x1280,
      y960: y960,
      x4000: x4000,
      y3000: y3000
    }
    tooltipX.value = event.clientX + 10
    tooltipY.value = event.clientY - 30
    showTooltip.value = true
  } else {
    showTooltip.value = false
  }
}

const handleMouseLeave = () => {
  showTooltip.value = false
  pixelCoords.value = null
  // 如果正在拖拽，取消拖拽
  if (isDragging.value) {
    isDragging.value = false
    dragStartCoords.value = null
  }
}

// 触摸滑动相关状态
const isTouchSwiping = ref(false)
const touchStartCoords = ref<{ x: number; y: number; x4000: number; y3000: number } | null>(null)

// 触摸开始（pad端滑动）
const handleTouchStart = (event: TouchEvent) => {
  if (!enableSwipe.value || isOperationInProgress.value) {
    return
  }

  // 单指触摸用于滑动
  if (event.touches.length === 1) {
    const touch = event.touches[0]
    const img = cameraImage.value
    if (!img) return

    const rect = img.getBoundingClientRect()
    const x = touch.clientX - rect.left
    const y = touch.clientY - rect.top

    if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
      const displayWidth = rect.width
      const displayHeight = rect.height

      // 先将实际显示坐标转换为960×720标准坐标
      const x_960 = Math.floor((x / displayWidth) * 960)
      const y_720 = Math.floor((y / displayHeight) * 720)

      // 转换为 4000×3000 坐标
      const x4000 = Math.floor(x_960 * (4000 / 960))
      const y3000 = Math.floor(y_720 * (3000 / 720))

      isTouchSwiping.value = true
      touchStartCoords.value = { x: x_960, y: y_720, x4000, y3000 }
    }
  }
}

// 触摸移动
const handleTouchMove = (event: TouchEvent) => {
  if (!isTouchSwiping.value || !touchStartCoords.value) return
  // 阻止页面滚动
  event.preventDefault()
}

// 触摸结束（pad端）
let touchEndTimer: ReturnType<typeof setTimeout> | null = null
const handleTouchEnd = async (event: TouchEvent) => {
  // 处理滑动操作
  if (isTouchSwiping.value && touchStartCoords.value && enableSwipe.value) {
    const touch = event.changedTouches[0]
    const img = cameraImage.value
    
    if (img && touch) {
      const rect = img.getBoundingClientRect()
      const x = touch.clientX - rect.left
      const y = touch.clientY - rect.top

      const displayWidth = rect.width
      const displayHeight = rect.height

      // 先将实际显示坐标转换为960×720标准坐标
      const x_960 = Math.floor((x / displayWidth) * 960)
      const y_720 = Math.floor((y / displayHeight) * 720)

      // 转换为 4000×3000 坐标
      const x4000 = Math.floor(x_960 * (4000 / 960))
      const y3000 = Math.floor(y_720 * (3000 / 720))

      // 计算滑动距离
      const dx = x_960 - touchStartCoords.value.x
      const dy = y_720 - touchStartCoords.value.y
      const distance = Math.sqrt(dx * dx + dy * dy)
      const MIN_SWIPE_DISTANCE = 50

      if (distance >= MIN_SWIPE_DISTANCE && !isOperationInProgress.value) {
        // 检查坐标是否在屏幕区域内
        if (isCoordinateInScreenArea(touchStartCoords.value.x, touchStartCoords.value.y) &&
            isCoordinateInScreenArea(x_960, y_720)) {
          
          isOperationInProgress.value = true
          currentOperationType.value = 'swipe'
          
          try {
const response = await sendHttpRequest(API_ENDPOINTS.SWIPE, {
               x1: touchStartCoords.value.x4000,
               y1: touchStartCoords.value.y3000,
               x2: x4000,
               y2: y3000
             })
            
            if (response?.success) {
              addLog(`触摸滑动成功: (${touchStartCoords.value.x4000}, ${touchStartCoords.value.y3000}) -> (${x4000}, ${y3000})`, 'info')
            } else {
              addLog(`触摸滑动失败: ${response?.message || '未知错误'}`, 'error')
            }
          } catch (error: any) {
            addLog(`触摸滑动请求异常: ${error.message}`, 'error')
          } finally {
            isOperationInProgress.value = false
            currentOperationType.value = ''
          }
        } else {
          addLog('触摸滑动操作被取消：坐标不在屏幕区域内', 'warning')
        }
      }
    }
    
    isTouchSwiping.value = false
    touchStartCoords.value = null
  }
  
  // 隐藏tooltip（延迟执行）
  if (touchEndTimer) clearTimeout(touchEndTimer)
  touchEndTimer = setTimeout(() => {
    showTooltip.value = false
    setTimeout(() => {
      pixelCoords.value = null
    }, 300)
  }, 100)
}

const handleContextMenu = (event: MouseEvent) => {
  // 如果启用滑动功能，或者正在拖拽，阻止右键菜单
  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }
}

const handleMouseDown = (event: MouseEvent) => {
  // 只处理右键（button === 2）
  if (event.button !== 2) {
    return
  }
  
  // 如果滑动功能未启用，不处理
  if (!enableSwipe.value) {
    return
  }
  
  // 阻止右键菜单
  event.preventDefault()
  
  if (!cameraImage.value) {
    return
  }
  
  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top
  
  // 检查是否在图片范围内
  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    // 先将实际显示坐标转换为960×720标准坐标
    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    // 转换为 4000×3000 坐标
    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    // 记录拖拽起始坐标
    isDragging.value = true
    dragStartCoords.value = {
      x: x_960,
      y: y_720,
      x4000: x4000,
      y3000: y3000
    }

    console.log('开始右键拖拽，起始坐标:', dragStartCoords.value)
  }
}

const handleMouseUp = async (event: MouseEvent) => {
  // 只处理右键（button === 2）
  if (event.button !== 2) {
    return
  }
  
  // 如果滑动功能启用或正在拖拽，立即阻止右键菜单（必须在最开始就阻止）
  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }
  
  // 如果滑动功能未启用或未在拖拽，不处理
  if (!enableSwipe.value || !isDragging.value || !dragStartCoords.value) {
    isDragging.value = false
    dragStartCoords.value = null
    return
  }
  
  // 如果有操作正在进行，不允许新的操作
  if (isOperationInProgress.value) {
    addLog('有操作正在进行中，请等待完成', 'warning')
    isDragging.value = false
    dragStartCoords.value = null
    return
  }
  
  if (!cameraImage.value) {
    isDragging.value = false
    dragStartCoords.value = null
    return
  }
  
  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top
  
  // 检查是否在图片范围内
  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    // 先将实际显示坐标转换为960×720标准坐标
    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    // 转换为 4000×3000 坐标
    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    const endCoords = {
      x: x_960,
      y: y_720,
      x4000: x4000,
      y3000: y3000
    }

    // 检查滑动坐标是否在屏幕区域内
    if (!areSwipeCoordinatesInScreenArea(
      dragStartCoords.value.x,
      dragStartCoords.value.y,
      endCoords.x,
      endCoords.y
    )) {
      ElMessage({
        message: '请在屏幕区域之内进行操作',
        type: 'warning',
        duration: 2000
      })
      addLog('滑动操作被取消：坐标不在屏幕区域内', 'warning')
      isDragging.value = false
      dragStartCoords.value = null
      return
    }

    // 计算滑动距离（在960×720分辨率下）
    const deltaX = endCoords.x - dragStartCoords.value.x
    const deltaY = endCoords.y - dragStartCoords.value.y
    const distance = Math.sqrt(deltaX * deltaX + deltaY * deltaY)

    // 检查滑动距离是否达到最小阈值
    if (distance < MIN_SWIPE_DISTANCE) {
      console.log(`滑动距离过短 (${distance.toFixed(2)} < ${MIN_SWIPE_DISTANCE})，不发送滑动事件`)
      addLog(`滑动距离过短 (${distance.toFixed(2)} < ${MIN_SWIPE_DISTANCE})，取消滑动操作`, 'warning')
      isDragging.value = false
      dragStartCoords.value = null
      return
    }

    // 计算在4000×3000分辨率下的滑动距离
    const deltaX4000 = endCoords.x4000 - dragStartCoords.value.x4000
    const deltaY3000 = endCoords.y3000 - dragStartCoords.value.y3000

    // 使用深拷贝保存坐标快照
    const swipeData = {
      start: {
        x: dragStartCoords.value.x,
        y: dragStartCoords.value.y,
        x4000: dragStartCoords.value.x4000,
        y3000: dragStartCoords.value.y3000
      },
      end: {
        x: endCoords.x,
        y: endCoords.y,
        x4000: endCoords.x4000,
        y3000: endCoords.y3000
      },
      deltaX: deltaX4000,
      deltaY: deltaY3000,
      distance: distance
    }
    
    console.log('右键滑动坐标（深拷贝）:', JSON.parse(JSON.stringify(swipeData)))
    
    // 在发送请求前保存坐标值，避免异步操作期间 dragStartCoords 被重置
    if (!dragStartCoords.value) {
      console.warn('拖拽起始坐标已被重置，取消滑动操作')
      isDragging.value = false
      return
    }
    
    // 保存坐标值到局部变量，避免在异步操作期间访问可能为 null 的 dragStartCoords.value
    const startX4000 = dragStartCoords.value.x4000
    const startY3000 = dragStartCoords.value.y3000
    const endX4000 = endCoords.x4000
    const endY3000 = endCoords.y3000
    
    // 发送滑动事件 - 使用HTTP请求
    try {
      // 设置操作状态
      isOperationInProgress.value = true
      currentOperationType.value = 'swipe'
      
      const response = await sendHttpRequest(API_ENDPOINTS.SWIPE, {
        x1: startX4000,
        y1: startY3000,
        x2: endX4000,
        y2: endY3000
      })
      
      if (response.success) {
        addLog(`滑动操作完成: (${startX4000}, ${startY3000}) → (${endX4000}, ${endY3000}) - ${response.message} (${response.duration_ms}ms)`, 'success')
      } else {
        addLog(`滑动操作失败: ${response.message}`, 'error')
      }
    } catch (error: any) {
      console.warn('发送滑动请求失败:', error)
      addLog(`发送滑动请求失败: ${error.message || '未知错误'}`, 'error')
    } finally {
      // 重置操作状态
      isOperationInProgress.value = false
      currentOperationType.value = ''
    }
    
  }
  
  // 重置拖拽状态
  isDragging.value = false
  dragStartCoords.value = null
}
const handleClick = (event: MouseEvent) => {
  // 如果正在拖拽，不触发点击事件
  if (isDragging.value) {
    return
  }
  
  // 如果开关未打开，不发送点击坐标
  if (!enableClick.value) {
    return
  }
  
  // 如果有操作正在进行，不允许新的操作
  if (isOperationInProgress.value) {
    addLog('有操作正在进行中，请等待完成', 'warning')
    return
  }
  
  // 清除之前的单击定时器（如果存在）
  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }
  
  // 延迟执行单击事件，等待可能的双击事件
  clickTimer.value = setTimeout(async () => {
    clickTimer.value = null
    
    // 检查是否有有效的坐标
    if (!pixelCoords.value) {
      console.warn('点击时没有有效的坐标信息')
      return
    }
    
    // 如果鼠标在图片上，重新计算坐标（确保使用最新的鼠标位置）
    if (cameraImage.value) {
      const img = cameraImage.value
      const rect = img.getBoundingClientRect()
      const x = event.clientX - rect.left
      const y = event.clientY - rect.top
      
      // 检查是否在图片范围内
      if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
        const displayWidth = rect.width
        const displayHeight = rect.height

        // 先将实际显示坐标转换为960×720标准坐标
        const x_960 = Math.floor((x / displayWidth) * 960)
        const y_720 = Math.floor((y / displayHeight) * 720)

        // 转换为 4000×3000 坐标
        const x4000 = Math.floor(x_960 * (4000 / 960))
        const y3000 = Math.floor(y_720 * (3000 / 720))

        // 转换为 1280×960 坐标
        const x1280 = Math.floor(x_960 * (1280 / 960))
        const y960 = Math.floor(y_720 * (960 / 720))

        // 使用深拷贝保存坐标快照，避免 console.log 的延迟求值问题
        const clickCoords = {
          x: x_960,
          y: y_720,
          x1280: x1280,
          y960: y960,
          x4000: x4000,
          y3000: y3000
        }

        // 检查坐标是否在屏幕区域内
        if (!isCoordinateInScreenArea(clickCoords.x, clickCoords.y)) {
          ElMessage({
            message: '请在屏幕区域之内进行操作',
            type: 'warning',
            duration: 2000
          })
          addLog('点击操作被取消：坐标不在屏幕区域内', 'warning')
          return
        }
        
        console.log('点击坐标（深拷贝）:', JSON.parse(JSON.stringify(clickCoords)))
        console.log('x4000:', clickCoords.x4000, 'y3000:', clickCoords.y3000)
        
        // 发送点击事件 - 使用HTTP请求
        try {
          // 设置操作状态
          isOperationInProgress.value = true
          currentOperationType.value = 'click'
          
          const response = await sendHttpRequest(API_ENDPOINTS.CLICK, {
            x: clickCoords.x4000,
            y: clickCoords.y3000
          })
          
          if (response.success) {
            addLog(`点击操作完成: (${clickCoords.x4000}, ${clickCoords.y3000}) - ${response.message} (${response.duration_ms}ms)`, 'success')
          } else {
            addLog(`点击操作失败: ${response.message}`, 'error')
          }
        } catch (error: any) {
          console.warn('发送点击请求失败:', error)
          addLog(`发送点击请求失败: ${error.message || '未知错误'}`, 'error')
        } finally {
          // 重置操作状态
          isOperationInProgress.value = false
          currentOperationType.value = ''
        }
      } else {
        console.warn('点击位置不在图片范围内')
      }
    } else {
      // 如果图片不存在，使用之前保存的坐标
      const coords = pixelCoords.value
      
      // 检查坐标是否在屏幕区域内
      if (!isCoordinateInScreenArea(coords.x, coords.y)) {
        ElMessage({
          message: '请在屏幕区域之内进行操作',
          type: 'warning',
          duration: 2000
        })
        addLog('点击操作被取消：坐标不在屏幕区域内', 'warning')
        return
      }
      
      console.log('使用保存的坐标:', JSON.parse(JSON.stringify(coords)))
      console.log('x4000:', coords.x4000, 'y3000:', coords.y3000)
      
      // 发送点击事件 - 使用HTTP请求
      try {
        const response = await sendHttpRequest(API_ENDPOINTS.CLICK, {
          x: coords.x4000,
          y: coords.y3000
        })
        
        if (response.success) {
          addLog(`点击操作完成: (${coords.x4000}, ${coords.y3000}) - ${response.message} (${response.duration_ms}ms)`, 'success')
        } else {
          addLog(`点击操作失败: ${response.message}`, 'error')
        }
      } catch (error: any) {
        console.warn('发送点击请求失败:', error)
        addLog(`发送点击请求失败: ${error.message || '未知错误'}`, 'error')
      }
    }
  }, 300) // 延迟300ms，等待双击事件
}

const handleDoubleClick = async (event: MouseEvent) => {
  // 如果开关未打开，不发送双击坐标
  if (!enableDoubleClick.value) {
    return
  }
  
  // 如果有操作正在进行，不允许新的操作
  if (isOperationInProgress.value) {
    addLog('有操作正在进行中，请等待完成', 'warning')
    return
  }
  
  // 清除单击定时器，避免触发单击事件
  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }
  
  console.log('双击')
  if (!cameraImage.value) {
    return
  }
  
  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top
  
  // 检查是否在图片范围内
  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    // 先将实际显示坐标转换为960×720标准坐标
    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    // 转换为 4000×3000 坐标
    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    // 转换为 1280×960 坐标
    const x1280 = Math.floor(x_960 * (1280 / 960))
    const y960 = Math.floor(y_720 * (960 / 720))

    // 使用深拷贝保存坐标快照
    const doubleClickCoords = {
      x: x_960,
      y: y_720,
      x1280: x1280,
      y960: y960,
      x4000: x4000,
      y3000: y3000
    }

    // 检查坐标是否在屏幕区域内
    if (!isCoordinateInScreenArea(doubleClickCoords.x, doubleClickCoords.y)) {
      ElMessage({
        message: '请在屏幕区域之内进行操作',
        type: 'warning',
        duration: 2000
      })
      addLog('双击操作被取消：坐标不在屏幕区域内', 'warning')
      return
    }
    
    console.log('双击坐标（深拷贝）:', JSON.parse(JSON.stringify(doubleClickCoords)))
    console.log('x4000:', doubleClickCoords.x4000, 'y3000:', doubleClickCoords.y3000)
    
    // 发送双击事件 - 使用HTTP请求
    try {
      // 设置操作状态
      isOperationInProgress.value = true
      currentOperationType.value = 'double_click'
      
      const response = await sendHttpRequest(API_ENDPOINTS.DOUBLE_CLICK, {
        x: doubleClickCoords.x4000,
        y: doubleClickCoords.y3000
      })
      
      if (response.success) {
        addLog(`双击操作完成: (${doubleClickCoords.x4000}, ${doubleClickCoords.y3000}) - ${response.message} (${response.duration_ms}ms)`, 'success')
      } else {
        addLog(`双击操作失败: ${response.message}`, 'error')
      }
    } catch (error: any) {
      console.warn('发送双击请求失败:', error)
      addLog(`发送双击请求失败: ${error.message || '未知错误'}`, 'error')
    } finally {
      // 重置操作状态
      isOperationInProgress.value = false
      currentOperationType.value = ''
    }
  } else {
    console.warn('双击位置不在图片范围内')
  }
}

// 全局右键菜单处理函数
const globalContextMenuHandler = (event: MouseEvent) => {
  // 如果启用滑动功能或正在拖拽，阻止右键菜单
  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }
}

// 生命周期钩子
// 获取屏幕Bbox
const loadScreenBbox = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.GET_SCREEN_BBOX))
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    const result = await response.json()
    if (result.success && result.bbox) {
      screenBbox.value = result.bbox
    }
  } catch (error) {
    console.error('获取屏幕Bbox失败:', error)
  }
}

// 检查坐标是否在屏幕区域（bbox）内
// 参数：x, y 是960×720分辨率下的坐标
const isCoordinateInScreenArea = (x: number, y: number): boolean => {
  if (!screenBbox.value) {
    // 如果没有bbox，允许所有操作
    return true
  }
  
  const bbox = screenBbox.value
  const left = bbox.x_960
  const top = bbox.y_720
  const right = left + bbox.width_960
  const bottom = top + bbox.height_720
  
  return x >= left && x <= right && y >= top && y <= bottom
}

// 检查滑动操作的起始和结束坐标是否都在屏幕区域内
const areSwipeCoordinatesInScreenArea = (startX: number, startY: number, endX: number, endY: number): boolean => {
  return isCoordinateInScreenArea(startX, startY) && isCoordinateInScreenArea(endX, endY)
}

// 加载最近一次任务的日志
// 检查随机测试是否正在运行
onMounted(() => {
  // 加载屏幕Bbox
  loadScreenBbox()
  // 添加全局右键菜单监听器
  document.addEventListener('contextmenu', globalContextMenuHandler, true)
  // 预加载 AudioWorklet 模块，减少首次录音延迟（特别是 iPad 等移动设备）
  preloadAudioWorklet()
  // 预加载语音控制资源（WebSocket 和 getUserMedia 权限）
  // 延迟一小段时间，确保页面完全加载后再预加载
  setTimeout(() => {
    preloadVoiceResources()
  }, 1000)
})

onBeforeUnmount(() => {
  // 移除全局右键菜单监听器
  document.removeEventListener('contextmenu', globalContextMenuHandler, true)
  // 清除单击定时器
  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }
  // 清除异步验证检查定时器
  if (asyncVerificationCheckTimer.value) {
    clearInterval(asyncVerificationCheckTimer.value)
    asyncVerificationCheckTimer.value = null
  }
  // 关闭加载提示（如果还在显示）
  if (loadingInstance.value) {
    loadingInstance.value.close()
    loadingInstance.value = null
  }
  // 清理远程语音控制资源
  if (audioProcessor) {
    audioProcessor.disconnect()
    audioProcessor = null
  }
  if (audioContext) {
    audioContext.close().catch(() => {})
    audioContext = null
  }
  if (voiceMediaStream) {
    voiceMediaStream.getTracks().forEach(track => track.stop())
    voiceMediaStream = null
  }
  // 清理预加载的资源
  if (preloadAudioContext) {
    preloadAudioContext.close().catch(() => {})
    preloadAudioContext = null
  }
  if (preloadedMediaStream) {
    preloadedMediaStream.getTracks().forEach(track => track.stop())
    preloadedMediaStream = null
  }

  // 清理Blob URL，避免内存泄漏
  if (currentBlobUrl.value) {
    URL.revokeObjectURL(currentBlobUrl.value)
    currentBlobUrl.value = null
  }

  // 取消待处理的滚动动画帧
  if (scrollTimer !== null) {
    cancelAnimationFrame(scrollTimer)
    scrollTimer = null
  }
  disconnectVoiceStreamWebSocket()
})
</script>

<style scoped>
.camera-container {
  padding: var(--spacing-sm) var(--spacing-sm) 0 var(--spacing-sm);
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
  box-sizing: border-box;
  position: relative;
  overflow: hidden;
}

/* 竖排单选按钮组样式 */
.vertical-radio-group {
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: flex-start;
}

.vertical-radio-group .el-radio {
  margin-right: 0;
  margin-bottom: 0;
  display: flex;
  align-items: center;
  width: 100%;
}

.vertical-radio-group .el-radio__label {
  padding-left: 8px;
  line-height: 1.4;
}

/* 单选按钮与复选框组合样式 */
.radio-with-checkbox {
  display: flex;
  align-items: center;
  gap: 5px;
  width: 100%;
}

.radio-with-checkbox .el-radio {
  margin-right: 0;
  margin-bottom: 0;
}

.async-checkbox {
  margin-left: 0;
}

.async-checkbox.is-disabled {
  opacity: 0.5;
}

/* 主内容区域布局：座舱在左，摄像头在右 */
.main-content-wrapper {
  display: flex;
  gap: 10px;
  flex: 1 1 0;
  min-height: 0;
  overflow: hidden;
}

/* 左侧座舱区域 */
.cockpit-wrapper {
  flex-shrink: 0;
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-width: 300px;
  max-width: 800px;
}

/* 分割栏 */
.resize-handle {
  width: 8px;
  flex-shrink: 0;
  background: #e0e0e0;
  cursor: col-resize;
  position: relative;
  user-select: none;
  touch-action: none;
  transition: background 0.2s;
}

.resize-handle:hover {
  background: #409eff;
}

.resize-handle::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: 2px;
  height: 40px;
  background: #999;
  border-radius: 1px;
}

.resize-handle:hover::before {
  background: #fff;
}

.camera-content {
  flex: 1 1 0;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  min-height: 0;
  overflow: hidden;
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  padding: 5px;
  margin-bottom: 5px;
}

.camera-content.operation-disabled {
  pointer-events: none;
}

.camera-image-wrapper {
  position: relative;
  width: 100%;
  max-width: 960px;
  aspect-ratio: 4 / 3;
  flex-shrink: 0;
}

.camera-image {
  width: 100% !important;
  height: 100% !important;
  display: block;
  object-fit: contain;
  box-sizing: border-box;
}

.no-video {
  color: #64748b;
  font-size: 18px;
  text-align: center;
  padding: 40px;
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  border-radius: 12px;
  border: 2px dashed #cbd5e1;
}

/* Bbox相关样式 */
.bbox-overlay {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 1000;
  margin: 0;
  padding: 0;
}

.bbox-box {
  position: absolute;
  border: 2px solid #3498db;
  background-color: rgba(52, 152, 219, 0.1);
  pointer-events: none;
  z-index: 1001;
  box-sizing: border-box;
  min-width: 1px;
  min-height: 1px;
}

.bbox-label {
  position: absolute;
  top: -20px;
  left: 0;
  background-color: #3498db;
  color: white;
  padding: 2px 6px;
  font-size: 12px;
  font-weight: bold;
  border-radius: 2px;
  white-space: nowrap;
}

.bbox-info {
  position: absolute;
  bottom: -40px;
  left: 0;
  background-color: rgba(0, 0, 0, 0.8);
  color: white;
  padding: 4px 8px;
  font-size: 11px;
  font-family: monospace;
  border-radius: 2px;
  white-space: nowrap;
  line-height: 1.4;
}

/* 底部控制按钮 */
.camera-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 20px;
  border-radius: 12px;
  flex-wrap: wrap;
  flex-shrink: 0;
  flex-grow: 0;
  margin-top: auto;
  margin-bottom: 0;
  position: relative;
  z-index: 1000;
  background: #ffffff;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  pointer-events: auto;
}

/* Element Plus 按钮内部图标和文本样式 */
.camera-controls .el-button {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 12px 24px;
  font-size: 14px;
  font-weight: 500;
  border-radius: 8px;
  transition: all 0.3s ease;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.1);
}

.camera-controls .el-button:hover:not(:disabled) {
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(0, 0, 0, 0.15);
}

.camera-controls .el-button:active:not(:disabled) {
  transform: translateY(0);
}

/* Element Plus Select 组件样式 */
.camera-controls .el-select {
  flex-shrink: 0;
}

/* 开关容器样式 */
.switch-container {
  display: flex;
  align-items: center;
  margin-left: auto;
  gap: 12px;
  flex-wrap: wrap;
}

/* 远程语音控制按钮样式（与 AI 测试页面保持一致风格） */
.voice-control-input {
  display: flex;
  align-items: center;
}

.btn-voice-record {
  width: 100%;
  padding: 8px;
  border: none;
  border-radius: 12px;
  background: linear-gradient(135deg, #10b981 0%, #059669 100%);
  color: white;
  font-size: 16px;
  font-weight: 600;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  transition: all 0.3s ease;
  box-shadow: 0 4px 12px rgba(16, 185, 129, 0.3);
}

.btn-voice-record:hover:not(:disabled) {
  background: linear-gradient(135deg, #059669 0%, #047857 100%);
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(16, 185, 129, 0.4);
}

.btn-voice-record:active:not(:disabled) {
  transform: translateY(0);
}

.btn-voice-record.recording {
  background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
  box-shadow: 0 4px 12px rgba(239, 68, 68, 0.4);
}

.btn-icon {
  font-size: 16px;
  display: flex;
  align-items: center;
}

.btn-text {
  font-size: 14px;
}


/* 像素坐标 Tooltip */
.pixel-tooltip {
  position: fixed;
  background: linear-gradient(135deg, rgba(30, 41, 59, 0.95) 0%, rgba(15, 23, 42, 0.95) 100%);
  color: #ffffff;
  padding: 10px 16px;
  border-radius: 8px;
  font-size: 12px;
  font-family: 'Courier New', 'Consolas', monospace;
  pointer-events: none;
  z-index: 10000;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4);
  border: 1px solid rgba(255, 255, 255, 0.1);
  backdrop-filter: blur(8px);
  line-height: 1.5;
}

.tooltip-line {
  white-space: nowrap;
  margin: 2px 0;
}

.tooltip-line:first-child {
  margin-top: 0;
}

.tooltip-line:last-child {
  margin-bottom: 0;
}

/* 操作进行中的蒙层样式 */
.operation-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: linear-gradient(135deg, rgba(102, 126, 234, 0.3) 0%, rgba(118, 75, 162, 0.3) 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  backdrop-filter: blur(4px);
}

.operation-loading {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 20px;
  background: linear-gradient(135deg, rgba(255, 255, 255, 0.98) 0%, rgba(248, 250, 252, 0.98) 100%);
  padding: 32px 40px;
  border-radius: 16px;
  box-shadow: 0 10px 40px rgba(102, 126, 234, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.5);
}

.loading-spinner {
  width: 40px;
  height: 40px;
  border: 4px solid #e2e8f0;
  border-top: 4px solid #667eea;
  border-radius: 50%;
  animation: spin 1s linear infinite;
  box-shadow: 0 0 12px rgba(102, 126, 234, 0.3);
}

@keyframes spin {
  0% { transform: rotate(0deg); }
  100% { transform: rotate(360deg); }
}

.loading-text {
  font-size: 15px;
  color: #475569;
  font-weight: 600;
  text-align: center;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

/* Popover 内容样式 */
.popover-content {
  line-height: 1.6;
}

.popover-content p {
  margin: 0;
  padding: 4px 0;
}

.popover-content p:first-child {
  margin-bottom: 8px;
  font-size: 14px;
}

.popover-content p:last-child {
  font-size: 12px;
  color: #666;
}

/* 日志侧边栏按钮 */
.log-toggle {
  position: fixed;
  right: 0;
  top: 50%;
  transform: translateY(-50%);
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
  padding: 16px 10px;
  border-radius: 12px 0 0 12px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  z-index: 1000;
  transition: all 0.3s ease;
  box-shadow: -4px 0 12px rgba(102, 126, 234, 0.3);
}

.log-toggle:hover {
  background: linear-gradient(135deg, #764ba2 0%, #667eea 100%);
  right: -4px;
  box-shadow: -6px 0 16px rgba(102, 126, 234, 0.4);
  transform: translateY(-50%) scale(1.05);
}

.log-arrow {
  font-size: 12px;
  transition: transform 0.3s;
}

.log-arrow.open {
  transform: rotate(180deg);
}

.log-text {
  font-size: 14px;
  font-weight: 500;
}

/* 日志内容样式 */
.log-content {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.log-header {
  padding: 10px 0;
  border-bottom: 1px solid #e0e0e0;
  margin-bottom: 10px;
}

.log-list {
  flex: 1;
  overflow-y: auto;
  padding-right: 10px;
}

.log-item {
  padding: 12px 16px;
  margin-bottom: 10px;
  border-radius: 8px;
  border-left: 4px solid #409eff;
  background: linear-gradient(135deg, #ffffff 0%, #f8fafc 100%);
  transition: all 0.2s ease;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.05);
}

.log-item:hover {
  background-color: #ecf5ff;
}

.log-item.success {
  border-left-color: #10b981;
  background: linear-gradient(135deg, #ecfdf5 0%, #d1fae5 100%);
  box-shadow: 0 2px 6px rgba(16, 185, 129, 0.15);
}

.log-item.warning {
  border-left-color: #f59e0b;
  background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%);
  box-shadow: 0 2px 6px rgba(245, 158, 11, 0.15);
}

.log-item.error {
  border-left-color: #ef4444;
  background: linear-gradient(135deg, #fef2f2 0%, #fee2e2 100%);
  box-shadow: 0 2px 6px rgba(239, 68, 68, 0.15);
}

.log-item:hover {
  transform: translateX(4px);
  box-shadow: 0 4px 8px rgba(0, 0, 0, 0.1);
}

.log-time {
  font-size: 11px;
  color: #909399;
  margin-bottom: 4px;
  font-family: monospace;
}

.log-message {
  font-size: 13px;
  color: #303133;
  line-height: 1.5;
}

.log-empty {
  text-align: center;
  color: #909399;
  padding: 40px 0;
  font-size: 14px;
}

/* 录制指示器样式 */
.recording-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 18px;
  background: linear-gradient(135deg, #fee2e2 0%, #fecaca 100%);
  border-radius: 24px;
  margin-left: 12px;
  box-shadow: 0 2px 8px rgba(239, 68, 68, 0.2);
  border: 1px solid #fca5a5;
}

.recording-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background-color: #ef4444;
  animation: recording-pulse 1.5s infinite;
  box-shadow: 0 0 8px rgba(239, 68, 68, 0.6);
}

.recording-text {
  color: #dc2626;
  font-size: 14px;
  font-weight: 500;
  font-weight: 500;
}

@keyframes recording-pulse {
  0%, 100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.5;
    transform: scale(1.2);
  }
}

/* 对话框头部样式 */
.dialog-header {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 20px;
  font-weight: 600;
  color: #1e293b;
}

.dialog-icon {
  font-size: 24px;
  display: flex;
  align-items: center;
}

.dialog-title {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  background-clip: text;
}

/* 日志Drawer美化 */
.log-content .el-button {
  border-radius: 8px;
  font-weight: 500;
  transition: all 0.3s ease;
}

.log-content .el-button:hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 8px rgba(0, 0, 0, 0.1);
}

.log-header {
  padding: 12px 0;
  border-bottom: 2px solid #e2e8f0;
  margin-bottom: 16px;
}

.log-empty {
  text-align: center;
  color: #94a3b8;
  padding: 60px 0;
  font-size: 15px;
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  border-radius: 12px;
  border: 2px dashed #cbd5e1;
}

/* 响应式设计 - iPad 和移动设备优化 */
@media (max-width: 1024px) {
  /* 减小座舱最小宽度 */
  .cockpit-wrapper {
    min-width: 280px;
  }

  /* 优化底部按钮布局 */
  .camera-controls {
    padding: 10px 14px;
    gap: 8px;
  }

  .camera-controls .el-button {
    padding: 10px 16px;
    font-size: 13px;
  }

  .btn-icon {
    font-size: 14px;
  }

  .btn-text {
    font-size: 13px;
  }

  /* 开关容器更紧凑 */
  .switch-container {
    margin-left: 8px;
    gap: 8px;
  }

  /* 录制指示器文字缩小 */
  .recording-text {
    font-size: 13px;
  }

  /* 语音按钮更紧凑 */
  .btn-voice-record {
    padding: 10px 14px;
    font-size: 14px;
  }

  .btn-voice-record svg {
    width: 18px;
    height: 18px;
  }
}

@media (max-width: 768px) {
  /* 手机竖屏优化 */
  .cockpit-wrapper {
    min-width: 250px;
    max-width: 350px;
  }

  .camera-controls {
    padding: 8px 12px;
    gap: 6px;
  }

  .camera-controls .el-button {
    padding: 8px 12px;
    font-size: 12px;
  }

  .btn-icon {
    font-size: 12px;
  }

  .btn-text {
    font-size: 12px;
  }

  .switch-container {
    margin-left: 4px;
  }

  .switch-container .el-switch {
    margin-left: 8px !important;
  }

  /* 语音按钮进一步缩小 */
  .btn-voice-record {
    padding: 8px 12px;
    font-size: 12px;
    gap: 6px;
  }

  .btn-voice-record svg {
    width: 16px;
    height: 16px;
  }

  .recording-indicator {
    padding: 6px 12px;
  }

  .recording-text {
    font-size: 12px;
  }
}

/* iPad 横屏优化 (1024px - 1366px) */
@media (min-width: 1024px) and (max-width: 1366px) {
  .cockpit-wrapper {
    min-width: 300px;
  }

  .camera-controls .el-button {
    padding: 11px 18px;
    font-size: 13px;
  }

  .switch-container {
    margin-left: 12px;
  }
}
</style>
