<template>
  <div class="camera-container">
    <div 
      class="camera-content"
      :class="{ 'bbox-mode': isBboxMode }"
    >
        <div 
        v-if="frameSrc" 
        class="camera-image-wrapper"
        ref="cameraImageWrapper"
        @mousedown="handleBboxMouseDown"
        @mousemove="handleBboxMouseMove"
        @mouseup="handleBboxMouseUp"
        @mouseleave="handleBboxMouseLeave"
      >
        <img
          :src="frameSrc"
          alt="Camera Feed"
          class="camera-image"
          ref="cameraImage"
          draggable="false"
          @dragstart.prevent
          @mousedown.prevent
          @load="updateImageDisplaySize"
        />
        <!-- Bbox overlay with operation visualization -->
        <div class="bbox-overlay" ref="bboxOverlay">
          <!-- 操作可视化：点击点 -->
          <div
            v-if="operationClick"
            class="operation-click"
          >
            <div
              class="click-point"
              :style="{
                left: operationClick.displayX + 'px',
                top: operationClick.displayY + 'px'
              }"
            ></div>
            <div
              class="click-label"
              :style="{
                left: (operationClick.displayX + 15) + 'px',
                top: (operationClick.displayY - 10) + 'px'
              }"
            >
              <span class="click-component">{{ operationClick.component }}</span>
              <span class="click-coord">({{ operationClick.x960 }}, {{ operationClick.y720 }})</span>
            </div>
          </div>

          <!-- 操作可视化：滑动轨迹 -->
          <div
            v-if="operationSwipe"
            class="operation-swipe"
          >
            <svg class="swipe-svg" :width="imageDisplaySize.width" :height="imageDisplaySize.height">
              <defs>
                <marker
                  id="arrowhead"
                  markerWidth="10"
                  markerHeight="7"
                  refX="9"
                  refY="3.5"
                  orient="auto"
                >
                  <polygon points="0 0, 10 3.5, 0 7" fill="#ff9500" />
                </marker>
              </defs>
              <line
                :x1="operationSwipe.startDisplayX"
                :y1="operationSwipe.startDisplayY"
                :x2="operationSwipe.endDisplayX"
                :y2="operationSwipe.endDisplayY"
                stroke="#ff9500"
                stroke-width="4"
                stroke-linecap="round"
                marker-end="url(#arrowhead)"
                class="swipe-line"
              />
              <circle
                :cx="operationSwipe.startDisplayX"
                :cy="operationSwipe.startDisplayY"
                r="8"
                fill="#ff9500"
                class="swipe-start-point"
              />
            </svg>
            <div
              class="swipe-label"
              :style="{
                left: operationSwipe.labelX + 'px',
                top: operationSwipe.labelY + 'px'
              }"
            >
              <span class="swipe-direction">{{ operationSwipe.directionText }}</span>
            </div>
          </div>

          <!-- 临时bbox（AI测试点击时显示） -->
          <div
            v-if="tempBbox"
            class="bbox-box bbox-temp"
            :style="{
              left: tempBbox.x + 'px',
              top: tempBbox.y + 'px',
              width: tempBbox.width + 'px',
              height: tempBbox.height + 'px'
            }"
          >
            <div class="bbox-label bbox-temp-label">
              {{ tempBbox.label }}
              <span class="bbox-source">[{{ tempBbox.source === 'database' ? '数据库' : 'AI识别' }}]</span>
            </div>
          </div>

          <!-- 已完成的bbox -->
          <div
            v-if="selectedBbox && displayBbox"
            class="bbox-box"
            :style="{
              left: displayBbox.x + 'px',
              top: displayBbox.y + 'px',
              width: displayBbox.width + 'px',
              height: displayBbox.height + 'px'
            }"
          >
            <div class="bbox-label">屏幕区域</div>
            <div class="bbox-info">
              <div>960×720: ({{ selectedBbox.x960 }}, {{ selectedBbox.y720 }})</div>
              <div>尺寸: {{ selectedBbox.width960 }}×{{ selectedBbox.height720 }}</div>
            </div>
          </div>
          <!-- 正在绘制的bbox -->
          <div
            v-if="isDrawing && currentBbox"
            class="bbox-box bbox-drawing"
            :style="{
              left: currentBbox.x + 'px',
              top: currentBbox.y + 'px',
              width: currentBbox.width + 'px',
              height: currentBbox.height + 'px'
            }"
          ></div>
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
    </div>
    
    <!-- 底部控制按钮 -->
    <div class="camera-controls" v-if="debugMode">
      <el-button type="primary" @click="identifyScreen">
        <span class="btn-icon">🔍</span>
        <span class="btn-text">识别屏幕</span>
      </el-button>
      <el-select
        v-model="selectedComponent"
        placeholder="请选择组件..."
        clearable
        style="width: 200px"
      >
        <el-option
          v-for="component in components"
          :key="component"
          :label="component"
          :value="component"
        />
      </el-select>
      <el-button type="danger" @click="clickTest">
        <span class="btn-icon">🖱️</span>
        <span class="btn-text">点击测试</span>
      </el-button>
      <el-button 
        :type="isBboxMode ? 'success' : 'default'" 
        @click="toggleBboxMode"
      >
        <span class="btn-icon">📦</span>
        <span class="btn-text">{{ isBboxMode ? '退出框选' : '设定屏幕区域' }}</span>
      </el-button>
      <el-button
        type="warning"
        :disabled="!frameSrc || isDetectingRoi"
        @click="detectScreenRoi"
        :loading="isDetectingRoi"
      >
        <span class="btn-icon">🔍</span>
        <span class="btn-text">{{ isDetectingRoi ? '识别中...' : '自动识别' }}</span>
      </el-button>
      <el-button 
        type="primary" 
        :disabled="!frameSrc"
        @click="downloadScreenshot"
        plain
      >
        <span class="btn-icon">📥</span>
        <span class="btn-text">下载截图</span>
      </el-button>
      <!-- <el-button 
        v-if="selectedBbox"
        type="warning" 
        @click="clearBbox"
      >
        <span class="btn-icon">🗑️</span>
        <span class="btn-text">清除Bbox</span>
      </el-button> -->
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed, watch, nextTick } from 'vue'
import { ElNotification, ElButton, ElLoading, ElMessage, ElSelect, ElOption, ElMessageBox } from 'element-plus'
import type { LoadingInstance } from 'element-plus/es/components/loading/src/loading'
import { WS_URL, API_ENDPOINTS, getApiUrl } from '@/config/api'

// 生产环境性能优化：禁用console.log以减少性能开销
if (import.meta.env.PROD) {
  const noop = () => {}
  console.log = noop
  console.debug = noop
  console.info = noop
  // 保留 console.warn 和 console.error 以便排查问题
}

// 响应式数据
const ws = ref<WebSocket | null>(null)
const frameSrc = ref('')
const connectionStatus = ref<'connected' | 'disconnected' | 'error'>('disconnected')
const statusText = ref('连接中...')
const wsUrl = WS_URL
const selectedComponent = ref('')
const components = ref<string[]>([])
const showTooltip = ref(false)
const debugMode = ref(false)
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
const isManualDisconnect = ref(false)
const reconnectTimer = ref<ReturnType<typeof setTimeout> | null>(null)
const loadingInstance = ref<LoadingInstance | null>(null)
// 用于释放旧的Blob URL
const currentBlobUrl = ref<string | null>(null)
// 保存最新的base64数据，用于API调用
const latestBase64Data = ref<string | null>(null)

// 模板引用
const cameraImage = ref<HTMLImageElement | null>(null)
const bboxOverlay = ref<HTMLDivElement | null>(null)
const cameraImageWrapper = ref<HTMLDivElement | null>(null)

// 图片显示尺寸和偏移量（用于计算缩放比例和位置）
const imageDisplaySize = ref<{ width: number; height: number; offsetX: number; offsetY: number }>({ 
  width: 960, 
  height: 720, 
  offsetX: 0, 
  offsetY: 0 
})

// Bbox相关状态
const isBboxMode = ref(false)
const isDrawing = ref(false)
const isDetectingRoi = ref(false)
const selectedBbox = ref<{
  x: number
  y: number
  width: number
  height: number
  x960: number
  y720: number
  width960: number
  height720: number
} | null>(null)
const currentBbox = ref<{
  x: number
  y: number
  width: number
  height: number
} | null>(null)
const startX = ref(0)
const startY = ref(0)

// 临时bbox显示（用于点击操作时显示）
const tempBbox = ref<{
  x: number
  y: number
  width: number
  height: number
  label: string
  source: string
} | null>(null)

// 操作可视化状态
const operationClick = ref<{
  x960: number
  y720: number
  displayX: number
  displayY: number
  component: string
} | null>(null)

const operationSwipe = ref<{
  startDisplayX: number
  startDisplayY: number
  endDisplayX: number
  endDisplayY: number
  labelX: number
  labelY: number
  directionText: string
} | null>(null)

// 操作可视化定时器
const operationTimer = ref<ReturnType<typeof setTimeout> | null>(null)

// 将960×720坐标转换为当前显示尺寸的坐标
const convert960x720ToDisplay = (x960: number, y720: number, width960: number, height720: number) => {
  const scaleX = imageDisplaySize.value.width / 960
  const scaleY = imageDisplaySize.value.height / 720
  return {
    x: x960 * scaleX + (imageDisplaySize.value.offsetX || 0),
    y: y720 * scaleY + (imageDisplaySize.value.offsetY || 0),
    width: width960 * scaleX,
    height: height720 * scaleY
  }
}

// 方法
const connect = () => {
  // 如果已有连接，先关闭旧连接
  if (ws.value) {
    isManualDisconnect.value = true
    ws.value.close()
    ws.value = null
  }
  
  // 清除之前的重连定时器
  if (reconnectTimer.value) {
    clearTimeout(reconnectTimer.value)
    reconnectTimer.value = null
  }
  
  try {
    isManualDisconnect.value = false // 重置标志
    ws.value = new WebSocket(wsUrl)
    
    ws.value.onopen = () => {
      connectionStatus.value = 'connected'
      statusText.value = '已连接'
      console.log('WebSocket 连接已建立')
    }
    
    ws.value.onmessage = (event) => {
      if (event.data.startsWith('FRAME:')) {
        try {
          const base64Data = event.data.split('FRAME:')[1]

          // 保存原始base64数据用于API调用
          latestBase64Data.value = base64Data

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
      } else if (event.data === 'PING') {
        // 收到服务器心跳
        // 响应服务器心跳
        ws.value?.send('PONG')
      } else {
        // 尝试解析JSON消息
        try {
          const message = JSON.parse(event.data)

          // 处理显示bbox消息
          if (message.type === 'show_bbox' && message.data) {
            const { component_name, bbox } = message.data

            // 后端发送的是4000×3000坐标，需要转换为960×720
            const scaleX = 960 / 4000
            const scaleY = 720 / 3000

            const x1_960 = bbox.x1 * scaleX
            const y1_720 = bbox.y1 * scaleY
            const x2_960 = bbox.x2 * scaleX
            const y2_720 = bbox.y2 * scaleY

            // 转换为显示坐标
            const displayCoords = convert960x720ToDisplay(
              Math.min(x1_960, x2_960),
              Math.min(y1_720, y2_720),
              Math.abs(x2_960 - x1_960),
              Math.abs(y2_720 - y1_720)
            )

            tempBbox.value = {
              x: displayCoords.x,
              y: displayCoords.y,
              width: displayCoords.width,
              height: displayCoords.height,
              label: component_name,
              source: bbox.source || 'unknown'
            }

            console.log('显示临时bbox:', tempBbox.value)
          }

          // 处理隐藏bbox消息
          if (message.type === 'hide_bbox') {
            console.log('隐藏临时bbox')
            tempBbox.value = null
          }

          // 处理操作可视化消息
          if (message.type === 'operation_click' && message.data) {
            try {
              const { x_960, y_720, component } = message.data
              const displayPos = convert960x720ToDisplay(x_960, y_720, 0, 0)

              // 调试：输出详细信息（可以通过 window.debugOperationClick 查看）
              ;(window as any).debugOperationClick = {
                input: { x_960, y_720, component },
                imageDisplaySize: imageDisplaySize.value,
                displayPos,
                final: {
                  x960: x_960,
                  y720: y_720,
                  displayX: displayPos.x,
                  displayY: displayPos.y,
                  component
                }
              }

              operationClick.value = {
                x960: x_960,
                y720: y_720,
                displayX: displayPos.x,
                displayY: displayPos.y,
                component
              }
            } catch (error) {
              console.error('处理点击可视化消息时出错:', error)
            }
          }

          if (message.type === 'operation_swipe' && message.data) {
            const { start_x_960, start_y_720, end_x_960, end_y_720, direction } = message.data

            const startDisplay = convert960x720ToDisplay(start_x_960, start_y_720, 0, 0)
            const endDisplay = convert960x720ToDisplay(end_x_960, end_y_720, 0, 0)

            const directionTextMap: Record<string, string> = {
              'up': '上滑',
              'down': '下滑',
              'left': '左滑',
              'right': '右滑'
            }

            operationSwipe.value = {
              startDisplayX: startDisplay.x,
              startDisplayY: startDisplay.y,
              endDisplayX: endDisplay.x,
              endDisplayY: endDisplay.y,
              labelX: (startDisplay.x + endDisplay.x) / 2,
              labelY: Math.min(startDisplay.y, endDisplay.y) - 30,
              directionText: directionTextMap[direction] || direction
            }
          }

          if (message.type === 'operation_clear') {
            operationClick.value = null
            operationSwipe.value = null

            // 清除定时器
            if (operationTimer.value) {
              clearTimeout(operationTimer.value)
              operationTimer.value = null
            }
          }

          // 设置操作可视化自动清除定时器（2秒后清除）
          if ((message.type === 'operation_click' || message.type === 'operation_swipe') && !message.data?.persistent) {
            if (operationTimer.value) {
              clearTimeout(operationTimer.value)
            }
            operationTimer.value = setTimeout(() => {
              operationClick.value = null
              operationSwipe.value = null
              operationTimer.value = null
            }, 2000)
          }
        } catch (e) {
          // 不是JSON消息，忽略
          // console.log('收到非JSON消息:', event.data.substring(0, 100))
        }
      }
    }

    ws.value.onerror = (error) => {
      connectionStatus.value = 'error'
      statusText.value = '连接错误'
      console.error('WebSocket error:', error)
    }
    
    ws.value.onclose = () => {
      connectionStatus.value = 'disconnected'
      statusText.value = '连接已断开'
      console.log('WebSocket 连接已关闭')
      
      // 只有在非主动断开的情况下才自动重连
      if (!isManualDisconnect.value) {
        statusText.value = '连接已断开，3秒后重连...'
        reconnectTimer.value = setTimeout(() => {
          connect()
        }, 3000)
      } else {
        statusText.value = '连接已断开'
      }
    }
  } catch (error) {
    console.error('连接失败:', error)
    connectionStatus.value = 'error'
    statusText.value = '连接失败'
  }
}
const disconnect = () => {
  // 标记为主动断开，阻止自动重连
  isManualDisconnect.value = true
  
  // 清除重连定时器
  if (reconnectTimer.value) {
    clearTimeout(reconnectTimer.value)
    reconnectTimer.value = null
  }
  
  // 关闭 WebSocket 连接
  if (ws.value) {
    // 移除事件监听器，避免触发 onclose 中的重连逻辑
    ws.value.onclose = null
    ws.value.onerror = null
    ws.value.onmessage = null
    ws.value.onopen = null
    
    try {
      ws.value.close()
    } catch (error) {
      console.error('关闭 WebSocket 连接时出错:', error)
    }
    ws.value = null
  }
  
  connectionStatus.value = 'disconnected'
  statusText.value = '连接已断开'
}
const identifyScreen = async () => {
  if (!frameSrc.value) {
    ElMessage({
      message: '没有可用的图片数据',
      type: 'warning',
      duration: 2000
    })
    return
  }

  // 使用保存的base64数据，而不是从blob URL提取
  if (!latestBase64Data.value) {
    ElMessage({
      message: '没有可用的base64数据',
      type: 'warning',
      duration: 2000
    })
    return
  }

  // 显示加载提示
  loadingInstance.value = ElLoading.service({
    lock: true,
    text: '正在识别屏幕...',
    background: 'rgba(0, 0, 0, 0.7)'
  })

  try {
    // 直接使用保存的base64数据
    const base64Data = latestBase64Data.value

    console.log('发送识别屏幕请求，base64 数据长度:', base64Data.length)
    
    // 使用 HTTP 请求调用 /api/identify_screen 接口
    const response = await fetch(getApiUrl(API_ENDPOINTS.IDENTIFY_SCREEN), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        image_base64: base64Data
      })
    })
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    
    const result = await response.json()
    
    // 关闭加载提示
    if (loadingInstance.value) {
      loadingInstance.value.close()
      loadingInstance.value = null
    }
    
    if (result.success) {
      const content = result.content
      console.log('收到识别屏幕响应:', content)
      
      // 更新 select 组件的选项：只保留最后一次识别的元素
      // 辅助函数：从元素中提取名称（支持新格式数组 ["name", "type", "state"] 和旧格式对象 {name, type, state}）
      const extractElementName = (element: any): string => {
        if (Array.isArray(element)) {
          // 新格式：["name", "type", "state"] 或 ["name", "type"]
          return element[0] || ''
        } else if (element && typeof element === 'object') {
          // 旧格式：{name: "...", type: "...", state: "..."}
          return element.name || ''
        }
        return ''
      }
      
      if (content && typeof content === 'string') {
        try {
          const parsedContent = JSON.parse(content)
          if (parsedContent && Array.isArray(parsedContent.elements)) {
            // 提取所有元素的名称
            components.value = parsedContent.elements.map(extractElementName).filter((name: string) => name)
            // 清空当前选择
            selectedComponent.value = ''
            console.log('已更新组件列表:', components.value)
          } else {
            components.value = []
            selectedComponent.value = ''
          }
        } catch (parseError) {
          console.error('解析识别屏幕响应失败:', parseError)
          components.value = []
          selectedComponent.value = ''
        }
      } else if (content && Array.isArray(content.elements)) {
        // 如果 content 已经是对象格式
        components.value = content.elements.map(extractElementName).filter((name: string) => name)
        selectedComponent.value = ''
        console.log('已更新组件列表:', components.value)
      } else {
        components.value = []
        selectedComponent.value = ''
      }
      
      // 显示成功消息
      ElNotification({
        title: '识别成功',
        message: typeof content === 'string' ? content : JSON.stringify(content, null, 2),
        type: 'success',
        showClose: true,
        duration: 3000
      })
    } else {
      ElMessage({
        message: `识别屏幕失败: ${result.error || '未知错误'}`,
        type: 'error',
        duration: 3000
      })
    }
    
  } catch (error) {
    // 如果发送失败，关闭加载提示
    if (loadingInstance.value) {
      loadingInstance.value.close()
      loadingInstance.value = null
    }
    const errorMessage = error instanceof Error ? error.message : '未知错误'
    ElMessage({
      message: `识别屏幕请求失败: ${errorMessage}`,
      type: 'error',
      duration: 3000
    })
    console.error('发送识别屏幕请求失败:', error)
  }
}

// Bbox相关方法
const toggleBboxMode = async () => {
  if (isBboxMode.value && selectedBbox.value) {
    // 退出框选模式时，如果有bbox，询问是否保存
    try {
      await ElMessageBox.confirm(
        '是否保存当前屏幕的Bbox？',
        '确认保存',
        {
          confirmButtonText: '保存',
          cancelButtonText: '不保存',
          type: 'info'
        }
      )
      
      // 用户确认保存
      await saveBboxToServer()
    } catch {
      // 用户取消保存，直接退出
    }
  }
  
  isBboxMode.value = !isBboxMode.value
  if (!isBboxMode.value) {
    // 退出框选模式时，取消正在绘制的bbox
    isDrawing.value = false
    currentBbox.value = null
  }
}

const detectScreenRoi = async () => {
  if (!latestBase64Data.value) {
    ElMessage({
      message: '请先获取摄像头画面',
      type: 'warning',
      duration: 2000
    })
    return
  }

  isDetectingRoi.value = true

  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.DETECT_SCREEN_ROI), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        image_base64: latestBase64Data.value
      })
    })

    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }

    const result = await response.json()

    if (result.success) {
      const { bbox_960, bbox_4000 } = result

      selectedBbox.value = {
        x: bbox_960.x,
        y: bbox_960.y,
        width: bbox_960.width,
        height: bbox_960.height,
        x960: bbox_960.x,
        y720: bbox_960.y,
        width960: bbox_960.width,
        height720: bbox_960.height,
      }

      try {
        await ElMessageBox.confirm(
          `识别到屏幕区域：
960×720: (${bbox_960.x}, ${bbox_960.y}) 尺寸 ${bbox_960.width}×${bbox_960.height}

是否保存此区域？`,
          'ROI 自动识别结果',
          {
            confirmButtonText: '保存',
            cancelButtonText: '取消',
            type: 'info',
          }
        )
        await saveBboxToServer()
      } catch {
        selectedBbox.value = null
        ElMessage({
          message: '已取消，请手动框选屏幕区域',
          type: 'info',
          duration: 2000
        })
      }
    } else {
      ElMessage({
        message: `识别失败: ${result.error || '未知错误'}`,
        type: 'warning',
        duration: 3000
      })
    }
  } catch (error) {
    const errorMessage = error instanceof Error ? error.message : '未知错误'
    ElMessage({
      message: `ROI 识别请求失败: ${errorMessage}`,
      type: 'error',
      duration: 3000
    })
  } finally {
    isDetectingRoi.value = false
  }
}

const saveBboxToServer = async () => {
  if (!selectedBbox.value) {
    ElMessage({
      message: '没有可保存的Bbox',
      type: 'warning',
      duration: 2000
    })
    return
  }
  
  try {
    // 计算4000×3000的坐标（从960×720转换）
    // 960×720 -> 4000×3000 的缩放比例
    const scaleX = 4000 / 960
    const scaleY = 3000 / 720
    
    const bbox4000 = {
      x: Math.round(selectedBbox.value.x960 * scaleX),
      y: Math.round(selectedBbox.value.y720 * scaleY),
      width: Math.round(selectedBbox.value.width960 * scaleX),
      height: Math.round(selectedBbox.value.height720 * scaleY)
    }
    
    const response = await fetch(getApiUrl(API_ENDPOINTS.SAVE_SCREEN_BBOX), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        x_960: selectedBbox.value.x960,
        y_720: selectedBbox.value.y720,
        width_960: selectedBbox.value.width960,
        height_720: selectedBbox.value.height720,
        x_4000: bbox4000.x,
        y_3000: bbox4000.y,
        width_4000: bbox4000.width,
        height_3000: bbox4000.height
      })
    })
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    
    const result = await response.json()
    
    if (result.success) {
      ElMessage({
        message: 'Bbox保存成功',
        type: 'success',
        duration: 2000
      })
    } else {
      throw new Error(result.error || '保存失败')
    }
  } catch (error) {
    const errorMessage = error instanceof Error ? error.message : '未知错误'
    ElMessage({
      message: `保存Bbox失败: ${errorMessage}`,
      type: 'error',
      duration: 3000
    })
    console.error('保存Bbox失败:', error)
  }
}

const getImageRect = () => {
  if (!cameraImage.value) return null
  const rect = cameraImage.value.getBoundingClientRect()
  return {
    left: rect.left,
    top: rect.top,
    width: rect.width,
    height: rect.height
  }
}

// 更新图片显示尺寸和位置
const updateImageDisplaySize = () => {
  if (cameraImage.value && cameraImageWrapper.value) {
    const imageRect = cameraImage.value.getBoundingClientRect()
    const wrapperRect = cameraImageWrapper.value.getBoundingClientRect()
    
    // 计算图片在wrapper中的偏移量（因为object-fit: contain可能不会完全填充）
    const offsetX = imageRect.left - wrapperRect.left
    const offsetY = imageRect.top - wrapperRect.top
    
    imageDisplaySize.value = {
      width: imageRect.width,
      height: imageRect.height,
      offsetX: offsetX,
      offsetY: offsetY
    }
  } else if (cameraImage.value) {
    const rect = cameraImage.value.getBoundingClientRect()
    imageDisplaySize.value = {
      width: rect.width,
      height: rect.height,
      offsetX: 0,
      offsetY: 0
    }
  }
}

// 计算bbox的显示位置（响应式）
const displayBbox = computed(() => {
  if (!selectedBbox.value) return null
  return convert960x720ToDisplay(
    selectedBbox.value.x960,
    selectedBbox.value.y720,
    selectedBbox.value.width960,
    selectedBbox.value.height720
  )
})

const handleBboxMouseDown = (e: MouseEvent) => {
  if (!isBboxMode.value || !cameraImage.value) return

  // 阻止默认行为（图片拖拽）
  e.preventDefault()
  e.stopPropagation()

  const imageRect = getImageRect()
  if (!imageRect) return

  // 检查点击是否在图片范围内
  const x = e.clientX - imageRect.left
  const y = e.clientY - imageRect.top

  if (x < 0 || x > imageRect.width || y < 0 || y > imageRect.height) {
    return
  }

  console.log('开始绘制Bbox，起始坐标:', x, y)
  isDrawing.value = true
  startX.value = x
  startY.value = y

  // 在bbox-overlay中显示时，需要加上图像在wrapper中的偏移量
  const offsetX = imageDisplaySize.value.offsetX || 0
  const offsetY = imageDisplaySize.value.offsetY || 0

  currentBbox.value = {
    x: x + offsetX,
    y: y + offsetY,
    width: 0,
    height: 0
  }
}

const handleBboxMouseMove = (e: MouseEvent) => {
  if (!isBboxMode.value || !isDrawing.value || !currentBbox.value || !cameraImage.value) return

  // 阻止默认行为
  e.preventDefault()

  const imageRect = getImageRect()
  if (!imageRect) return

  const currentX = e.clientX - imageRect.left
  const currentY = e.clientY - imageRect.top

  // 计算bbox的左上角和宽高
  const x = Math.min(startX.value, currentX)
  const y = Math.min(startY.value, currentY)
  const width = Math.abs(currentX - startX.value)
  const height = Math.abs(currentY - startY.value)

  // 限制在图片范围内
  const clampedX = Math.max(0, Math.min(x, imageRect.width))
  const clampedY = Math.max(0, Math.min(y, imageRect.height))
  const clampedWidth = Math.min(width, imageRect.width - clampedX)
  const clampedHeight = Math.min(height, imageRect.height - clampedY)

  // 在bbox-overlay中显示时，需要加上图像在wrapper中的偏移量
  const offsetX = imageDisplaySize.value.offsetX || 0
  const offsetY = imageDisplaySize.value.offsetY || 0

  currentBbox.value = {
    x: clampedX + offsetX,
    y: clampedY + offsetY,
    width: clampedWidth,
    height: clampedHeight
  }
}

const handleBboxMouseUp = (e: MouseEvent) => {
  if (!isBboxMode.value) return
  
  // 阻止默认行为
  e.preventDefault()
  e.stopPropagation()
  
  if (!isDrawing.value || !currentBbox.value || !cameraImage.value) {
    isDrawing.value = false
    currentBbox.value = null
    return
  }
  
  const imageRect = getImageRect()
  if (!imageRect) {
    isDrawing.value = false
    currentBbox.value = null
    return
  }
  
  console.log('鼠标释放，当前Bbox:', currentBbox.value)
  
  // 只有当bbox有足够大的尺寸时才保存（避免误触）
  if (currentBbox.value.width > 5 && currentBbox.value.height > 5) {
    // 计算在不同分辨率下的坐标
    // 图片显示尺寸是960×720，但实际可能是其他分辨率
    const scaleX = 960 / imageRect.width
    const scaleY = 720 / imageRect.height

    // currentBbox 包含了 offsetX 和 offsetY（用于在 overlay 中显示）
    // 转换为 960x720 坐标时，需要先减去 offsetX 和 offsetY
    const offsetX = imageDisplaySize.value.offsetX || 0
    const offsetY = imageDisplaySize.value.offsetY || 0

    const bbox960 = {
      x: Math.round((currentBbox.value.x - offsetX) * scaleX),
      y: Math.round((currentBbox.value.y - offsetY) * scaleY),
      width: Math.round(currentBbox.value.width * scaleX),
      height: Math.round(currentBbox.value.height * scaleY)
    }

    // 保存960×720坐标，显示坐标由计算属性计算
    selectedBbox.value = {
      x: 0, // 显示坐标由计算属性计算
      y: 0,
      width: 0,
      height: 0,
      x960: bbox960.x,
      y720: bbox960.y,
      width960: bbox960.width,
      height720: bbox960.height
    }
    // 更新显示尺寸
    updateImageDisplaySize()

    console.log('Bbox已保存:', selectedBbox.value)
    ElMessage({
      message: `已添加Bbox: (${bbox960.x}, ${bbox960.y}) 尺寸: ${bbox960.width}×${bbox960.height}`,
      type: 'success',
      duration: 2000
    })
  } else {
    console.log('Bbox尺寸太小，未保存:', currentBbox.value.width, currentBbox.value.height)
  }
  
  isDrawing.value = false
  currentBbox.value = null
}

const handleBboxMouseLeave = () => {
  if (isDrawing.value) {
    // 如果鼠标离开时正在绘制，取消绘制
    isDrawing.value = false
    currentBbox.value = null
  }
}

const clearBbox = () => {
  selectedBbox.value = null
  ElMessage({
    message: '已清除Bbox',
    type: 'info',
    duration: 2000
  })
}

// 从数据库加载屏幕Bbox
const loadScreenBbox = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.GET_SCREEN_BBOX))
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    const result = await response.json()
    if (result.success && result.bbox) {
      // 将数据库中的bbox转换为显示格式
      // 数据库存储的是960×720的坐标，保存为960×720格式，显示时通过计算属性转换
      selectedBbox.value = {
        x: 0, // 显示坐标由计算属性计算
        y: 0,
        width: 0,
        height: 0,
        x960: result.bbox.x_960,
        y720: result.bbox.y_720,
        width960: result.bbox.width_960,
        height720: result.bbox.height_720
      }
      console.log('已加载屏幕Bbox:', selectedBbox.value)
      // 更新显示尺寸
      await nextTick()
      updateImageDisplaySize()
    }
  } catch (error) {
    console.error('获取屏幕Bbox失败:', error)
  }
}

const clickTest = async () => {
  console.log('点击测试')
  const component = selectedComponent.value
  if (!component) {
    ElMessage({
      message: '请选择组件',
      type: 'warning',
      duration: 2000
    })
    return
  }

  // 使用保存的base64数据，而不是从blob URL提取
  if (!latestBase64Data.value) {
    ElMessage({
      message: '没有可用的base64数据',
      type: 'warning',
      duration: 2000
    })
    return
  }

  // 显示加载提示
  loadingInstance.value = ElLoading.service({
    lock: true,
    text: '正在点击组件...',
    background: 'rgba(0, 0, 0, 0.7)'
  })

  try {
    // 直接使用保存的base64数据
    const base64Data = latestBase64Data.value

    console.log('发送点击组件请求，base64 数据长度:', base64Data.length)
    
    // 使用 HTTP 请求调用 /api/click_component 接口
    const response = await fetch(getApiUrl(API_ENDPOINTS.CLICK_COMPONENT), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        component_name: component,
        image_base64: base64Data
      })
    })
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    
    const result = await response.json()
    console.log('收到点击组件响应:', result)
    // 关闭加载提示
    if (loadingInstance.value) {
      loadingInstance.value.close()
      loadingInstance.value = null
    }
    
    if (result.success) {
      ElNotification({
        title: '点击组件成功',
        message: `${result.message} (耗时: ${result.duration_ms}ms)`,
        type: 'success',
        showClose: true,
        duration: 3000
      })
    } else {
      ElMessage({
        message: `点击组件失败: ${result.message}`,
        type: 'error',
        duration: 3000
      })
    }
    
  } catch (error) {
    // 如果发送失败，关闭加载提示
    if (loadingInstance.value) {
      loadingInstance.value.close()
      loadingInstance.value = null
    }
    const errorMessage = error instanceof Error ? error.message : '未知错误'
    ElMessage({
      message: `点击组件请求失败: ${errorMessage}`,
      type: 'error',
      duration: 3000
    })
    console.error('发送点击组件请求失败:', error)
  }
}

// 下载截图
const downloadScreenshot = () => {
  if (!frameSrc.value) {
    ElMessage({
      message: '没有可用的图片数据',
      type: 'warning',
      duration: 2000
    })
    return
  }

  // 使用保存的base64数据
  if (!latestBase64Data.value) {
    ElMessage({
      message: '没有可用的base64数据',
      type: 'warning',
      duration: 2000
    })
    return
  }

  try {
    // 直接使用保存的base64数据
    const base64Data = latestBase64Data.value

    // 将 base64 转换为 Blob
    const byteCharacters = atob(base64Data)
    const byteNumbers = new Array(byteCharacters.length)
    for (let i = 0; i < byteCharacters.length; i++) {
      byteNumbers[i] = byteCharacters.charCodeAt(i)
    }
    const byteArray = new Uint8Array(byteNumbers)
    const blob = new Blob([byteArray], { type: 'image/jpeg' })
    
    // 创建下载链接
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    
    // 生成文件名（使用当前时间戳）
    const timestamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, -5)
    link.download = `screenshot-${timestamp}.jpg`
    
    // 触发下载
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    
    // 释放 URL 对象
    URL.revokeObjectURL(url)
    
    ElMessage({
      message: '截图已下载',
      type: 'success',
      duration: 2000
    })
  } catch (error) {
    const errorMessage = error instanceof Error ? error.message : '未知错误'
    ElMessage({
      message: `下载截图失败: ${errorMessage}`,
      type: 'error',
      duration: 3000
    })
    console.error('下载截图失败:', error)
  }
}

// 读取调试模式设置
const loadDebugMode = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.SETTINGS_GET_TEST))
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    const data = await response.json()
    if (data.success) {
      debugMode.value = data.debug_mode ?? false
    }
  } catch (error) {
    console.error('加载调试模式设置失败:', error)
    // 失败时使用默认值false
    debugMode.value = false
  }
}

// 事件处理函数（需要在onBeforeUnmount中移除）
let debugModeChangeHandler: ((e: Event) => void) | null = null

// 生命周期钩子
onMounted(() => {
  // 清空组件选择
  selectedComponent.value = ''
  components.value = []
  // 加载调试模式设置
  loadDebugMode()
  // 监听调试模式变化事件
  debugModeChangeHandler = (e: Event) => {
    const customEvent = e as CustomEvent
    debugMode.value = customEvent.detail
  }
  window.addEventListener('debugModeChanged', debugModeChangeHandler)
  
  // 监听窗口大小变化，更新图片显示尺寸
  resizeHandler = () => {
    updateImageDisplaySize()
  }
  window.addEventListener('resize', resizeHandler)
  
  // 监听图片加载，更新显示尺寸
  watch(() => cameraImage.value, (newImage) => {
    if (newImage) {
      newImage.addEventListener('load', updateImageDisplaySize)
      // 如果图片已经加载完成，立即更新
      if (newImage.complete) {
        updateImageDisplaySize()
      }
    }
  }, { immediate: true })
  
  // 监听frameSrc变化，更新显示尺寸
  watch(() => frameSrc.value, () => {
    nextTick(() => {
      updateImageDisplaySize()
    })
  })
  
  connect()
  // 加载屏幕Bbox
  loadScreenBbox()
  
  // 初始更新显示尺寸和设置ResizeObserver（在nextTick中确保DOM已渲染）
  nextTick(() => {
    updateImageDisplaySize()
    
    // 使用ResizeObserver监听容器大小变化（包括分割栏拖动）
    if (cameraImageWrapper.value) {
      resizeObserver = new ResizeObserver(() => {
        updateImageDisplaySize()
      })
      resizeObserver.observe(cameraImageWrapper.value)
    }
    
    // 也监听图片元素的大小变化
    if (cameraImage.value) {
      if (!resizeObserver) {
        resizeObserver = new ResizeObserver(() => {
          updateImageDisplaySize()
        })
      }
      resizeObserver.observe(cameraImage.value)
    }
  })
})

// 保存resize处理函数引用以便清理
let resizeHandler: (() => void) | null = null
let resizeObserver: ResizeObserver | null = null

onBeforeUnmount(() => {
  console.log('[CameraView] onBeforeUnmount called - disconnecting WebSocket')

  // 移除事件监听器
  if (debugModeChangeHandler) {
    window.removeEventListener('debugModeChanged', debugModeChangeHandler)
    debugModeChangeHandler = null
  }
  // 移除resize监听器
  if (resizeHandler) {
    window.removeEventListener('resize', resizeHandler)
    resizeHandler = null
  }
  // 断开ResizeObserver
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  // 移除图片load监听器
  if (cameraImage.value) {
    cameraImage.value.removeEventListener('load', updateImageDisplaySize)
  }
  // 清除重连定时器
  if (reconnectTimer.value) {
    clearTimeout(reconnectTimer.value)
    reconnectTimer.value = null
  }
  // 关闭加载提示（如果还在显示）
  if (loadingInstance.value) {
    loadingInstance.value.close()
    loadingInstance.value = null
  }

  // 清理Blob URL，避免内存泄漏
  if (currentBlobUrl.value) {
    URL.revokeObjectURL(currentBlobUrl.value)
    currentBlobUrl.value = null
  }

  // 断开WebSocket连接
  disconnect()
})
</script>

<style scoped>
.camera-container {
  height: 100%;
  display: flex;
  flex-direction: column;
  background-color: #ffffff;
}

.camera-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
  padding-bottom: 15px;
  border-bottom: 1px solid #e0e0e0;
}

.camera-header h2 {
  color: #2c3e50;
  font-size: 24px;
  font-weight: 600;
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 15px;
  background: rgba(0, 0, 0, 0.05);
  border-radius: 20px;
}

.status-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  animation: pulse 2s infinite;
}

.status-indicator.connected .status-dot {
  background-color: #27ae60;
}

.status-indicator.disconnected .status-dot {
  background-color: #f39c12;
}

.status-indicator.error .status-dot {
  background-color: #e74c3c;
}

.status-text {
  color: #2c3e50;
  font-size: 14px;
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.5;
  }
}

.camera-content {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  overflow: hidden;
}

.camera-content.bbox-mode {
  cursor: crosshair;
}

.camera-image-wrapper {
  position: relative;
  width: 100%;
  height: 100%;
  max-width: 100%;
  max-height: 100%;
  flex-shrink: 1;
  user-select: none;
  -webkit-user-select: none;
  -moz-user-select: none;
  -ms-user-select: none;
  display: flex;
  align-items: center;
  justify-content: center;
}

.camera-image {
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
  display: block;
  object-fit: contain;
  box-sizing: border-box;
  aspect-ratio: 960 / 720;
}

.no-video {
  color: #999;
  font-size: 18px;
  text-align: center;
}

/* 底部控制按钮 */
.camera-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 15px 0;
  border-top: 1px solid #e0e0e0;
  flex-wrap: wrap;
}

/* Element Plus 按钮内部图标和文本样式 */
.camera-controls .el-button {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

/* Element Plus Select 组件样式 */
.camera-controls .el-select {
  flex-shrink: 0;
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
  background-color: rgba(0, 0, 0, 0.8);
  color: #ffffff;
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 12px;
  font-family: monospace;
  pointer-events: none;
  z-index: 10000;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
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

.bbox-box.bbox-drawing {
  border: 2px dashed #e74c3c;
  background-color: rgba(231, 76, 60, 0.1);
}

.bbox-box.bbox-temp {
  border: 3px solid #ff6b6b;
  background-color: rgba(255, 107, 107, 0.2);
  animation: pulse 1s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.6;
  }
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

.bbox-temp-label {
  background-color: #ff6b6b;
  padding: 4px 8px;
  font-size: 13px;
}

.bbox-source {
  margin-left: 6px;
  font-size: 11px;
  opacity: 0.9;
  font-weight: normal;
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

.bbox-count {
  margin-left: 12px;
  padding: 8px 12px;
  background-color: #f0f0f0;
  border-radius: 4px;
  font-size: 14px;
  color: #2c3e50;
}

/* 操作可视化样式 */
.operation-click {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  z-index: 1002;
  pointer-events: none;
}

.click-point {
  position: absolute;
  width: 20px;
  height: 20px;
  background-color: rgba(255, 149, 0, 0.8);
  border: 3px solid #fff;
  border-radius: 50%;
  transform: translate(-50%, -50%);
  box-shadow: 0 2px 8px rgba(255, 149, 0, 0.5);
  animation: clickPulse 0.6s ease-out;
}

.click-label {
  position: absolute;
  background-color: rgba(255, 149, 0, 0.95);
  color: white;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.click-component {
  font-weight: 600;
  font-size: 14px;
}

.click-coord {
  font-size: 11px;
  opacity: 0.9;
  font-family: monospace;
}

@keyframes clickPulse {
  0% {
    transform: scale(0);
    opacity: 0;
  }
  50% {
    transform: scale(1.2);
    opacity: 1;
  }
  100% {
    transform: scale(1);
    opacity: 1;
  }
}

.operation-swipe {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  z-index: 1002;
  pointer-events: none;
}

.swipe-svg {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
}

.swipe-line {
  animation: swipeDraw 0.4s ease-out forwards;
  stroke-dasharray: 1000;
  stroke-dashoffset: 1000;
}

@keyframes swipeDraw {
  to {
    stroke-dashoffset: 0;
  }
}

.swipe-start-point {
  animation: pointPulse 1s ease-in-out infinite;
}

@keyframes pointPulse {
  0%, 100% {
    r: 8;
    opacity: 1;
  }
  50% {
    r: 12;
    opacity: 0.7;
  }
}

.swipe-label {
  position: absolute;
  background-color: rgba(255, 149, 0, 0.95);
  color: white;
  padding: 6px 12px;
  border-radius: 6px;
  font-size: 14px;
  font-weight: 600;
  white-space: nowrap;
  transform: translateX(-50%);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
  animation: labelFadeIn 0.3s ease-out;
}

.swipe-direction {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

@keyframes labelFadeIn {
  from {
    opacity: 0;
    transform: translateX(-50%) translateY(-10px);
  }
  to {
    opacity: 1;
    transform: translateX(-50%) translateY(0);
  }
}
</style>
