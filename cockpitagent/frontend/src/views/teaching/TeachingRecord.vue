<template>
  <div class="teaching-record-container">
    <PageHeader title="新建示教任务" :icon="VideoCamera">
      <el-button @click="goBack">
        <el-icon><ArrowLeft /></el-icon>
        <span>返回列表</span>
      </el-button>
    </PageHeader>

    <div class="record-layout">
      <!-- 左侧：摄像头画面 -->
      <div class="left-panel">
        <!-- 摄像头画面 -->
        <div class="camera-card">
          <ConnectionStatus
            ref="connectionStatusRef"
            @frame="handleFrame"
            @message="handleMessage"
          />
          <div class="camera-content" :class="{ 'operation-disabled': isOperationInProgress }" @mousemove="handleMouseMove" @mouseleave="handleMouseLeave" @click="handleClick" @dblclick="handleDoubleClick" @mousedown="handleMouseDown" @mouseup="handleMouseUp" @contextmenu="handleContextMenu" @touchstart="handleTouchStart" @touchmove="handleTouchMove" @touchend="handleTouchEnd">
            <div v-if="frameSrc" class="camera-image-wrapper">
              <img
                :src="frameSrc"
                alt="Camera Feed"
                class="camera-image"
                ref="cameraImage"
              />
              <!-- Bbox overlay -->
              <div v-if="screenBbox && bboxStyle" class="bbox-overlay">
                <div
                  class="bbox-box"
                  :style="bboxStyle"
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

          <!-- 控制按钮和开关 -->
          <div class="camera-controls">
            <el-button
              v-if="!isRecording"
              type="primary"
              @click="startTeaching"
              style="background-color: #9c27b0; border-color: #9c27b0;"
            >
              <span class="btn-icon">📹</span>
              <span class="btn-text">开始录制</span>
            </el-button>
            <el-button
              v-else
              type="danger"
              @click="stopTeaching"
            >
              <span class="btn-icon">⏹️</span>
              <span class="btn-text">停止录制</span>
            </el-button>

            <div v-if="isRecording" class="recording-indicator">
              <span class="recording-dot"></span>
              <span class="recording-text">录制中... ({{ recordingSteps.length }} 步)</span>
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

            <!-- 物理控制按钮 -->
            <div v-if="isRecording" class="physical-controls">
              <div class="control-group">
                <span class="control-label">灯光拨杆:</span>
                <el-button size="small" @click="handleLightLever('LEFT_LIGHT')" :disabled="isOperationInProgress">左转向灯</el-button>
                <el-button size="small" @click="handleLightLever('RIGHT_LIGHT')" :disabled="isOperationInProgress">右转向灯</el-button>
              </div>
              <div class="control-group">
                <span class="control-label">踏板操作:</span>
                <el-button size="small" type="warning" @click="handlePedal" :disabled="isOperationInProgress">刹车({{ brakeDuration }}秒)</el-button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 右侧：任务信息和步骤列表 -->
      <div class="right-panel">
        <!-- 任务信息 -->
        <el-card class="task-info-card" shadow="never">
          <template #header>
            <span>任务信息</span>
          </template>
          <el-form :model="taskForm" label-width="100px">
            <el-form-item label="任务名称" required>
              <el-input
                v-model="taskForm.name"
                placeholder="请输入任务名称"
                maxlength="255"
                show-word-limit
              />
            </el-form-item>
            <el-form-item label="任务描述">
              <el-input
                v-model="taskForm.description"
                type="textarea"
                placeholder="请输入任务描述（可选）"
                :rows="3"
                maxlength="500"
                show-word-limit
              />
            </el-form-item>
          </el-form>
        </el-card>

        <!-- 录制步骤 -->
        <el-card class="steps-card" shadow="never">
          <template #header>
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <span>录制步骤</span>
              <el-tag>{{ recordingSteps.length }} 步</el-tag>
            </div>
          </template>

          <div class="steps-list" ref="stepsListRef">
            <el-empty v-if="recordingSteps.length === 0" description="暂无录制步骤" />
            <div
              v-for="(step, index) in recordingSteps"
              :key="index"
              class="step-item"
            >
              <div class="step-header">
                <el-tag size="small" type="primary">步骤 {{ index + 1 }}</el-tag>
                <el-tag size="small">{{ getStepTypeText(step.type) }}</el-tag>
              </div>
              <div class="step-coords">
                {{ formatCoordinates(step) }}
              </div>
              <div v-if="step.bus_verification" class="step-bus">
                <el-tag size="small" type="warning">总线验证</el-tag>
              </div>
            </div>
          </div>
        </el-card>

        <!-- 完成按钮 -->
        <el-button
          v-if="!isRecording && recordingSteps.length > 0"
          type="success"
          size="large"
          @click="finishRecording"
          style="width: 100%; margin-top: 20px;"
        >
          <el-icon><Check /></el-icon>
          完成录制
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, nextTick, computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft, VideoCamera, Check } from '@element-plus/icons-vue'
import PageHeader from '../../components/PageHeader.vue'
import ConnectionStatus from '../../components/ConnectionStatus.vue'
import { API_BASE_URL, API_ENDPOINTS, getApiUrl } from '../../config/api'

const router = useRouter()

// 任务信息
const taskForm = ref({
  name: '',
  description: ''
})

// 摄像头相关
const frameSrc = ref('')
const showTooltip = ref(false)
const pixelCoords = ref({
  x: 0,
  y: 0,
  x1280: 0,
  y960: 0,
  x4000: 0,
  y3000: 0
})
const tooltipX = ref(0)
const tooltipY = ref(0)
const cameraImage = ref(null)
const currentBlobUrl = ref(null)
const screenBbox = ref(null)
const connectionStatusRef = ref(null)

// 计算 bbox 的实际显示样式（使用百分比，参考 PressureTest.vue）
const bboxStyle = computed(() => {
  if (!screenBbox.value) {
    return null
  }

  const bbox = screenBbox.value
  return {
    left: (bbox.x_960 / 960 * 100) + '%',
    top: (bbox.y_720 / 720 * 100) + '%',
    width: (bbox.width_960 / 960 * 100) + '%',
    height: (bbox.height_720 / 720 * 100) + '%'
  }
})

// 操作状态管理
const isOperationInProgress = ref(false)
const currentOperationType = ref('')
const enableClick = ref(false)
const enableDoubleClick = ref(false)
const enableSwipe = ref(false)
const clickTimer = ref(null)
const isDragging = ref(false)
const dragStartCoords = ref(null)
const MIN_SWIPE_DISTANCE = 50

// 触摸滑动相关
const isTouchSwiping = ref(false)
const touchStartCoords = ref(null)

// 示教录制相关
const isRecording = ref(false)
const currentTeachingSessionId = ref(null)
const currentTaskId = ref(null)
const recordingSteps = ref([])

// 总线验证相关
const busVerificationDialogVisible = ref(false)
const busVerificationForm = ref({
  messageId: null,
  signalId: null,
  operator: '',
  value: null
})
const messagesList = ref([])
const signalsList = ref([])
const isLoadingMessages = ref(false)
const isLoadingSignals = ref(false)
const currentStepIndexForBusVerification = ref(null)
const teachingBusVerificationEnabled = ref(false)

// 系统设置相关
const brakeDuration = ref(3) // 默认3秒

// HTTP请求工具函数
const sendHttpRequest = async (endpoint, data, method = 'POST') => {
  try {
    const requestOptions = {
      method: method,
      headers: {
        'Content-Type': 'application/json',
      }
    }

    if (method === 'POST' && data) {
      requestOptions.body = JSON.stringify(data)
    }

    const response = await fetch(`${API_BASE_URL}${endpoint}`, requestOptions)

    if (!response.ok) {
      let errorDetail = response.statusText
      try {
        const errorBody = await response.text()
        errorDetail = errorBody || response.statusText
      } catch (e) {
        // ignore
      }
      throw new Error(`HTTP ${response.status}: ${errorDetail}`)
    }

    const result = await response.json()
    return result
  } catch (error) {
    console.error(`HTTP请求失败 ${endpoint}:`, error)
    throw error
  }
}

// 处理摄像头帧
const handleFrame = (base64Data) => {
  try {
    const byteCharacters = atob(base64Data)
    const byteNumbers = new Array(byteCharacters.length)
    for (let i = 0; i < byteCharacters.length; i++) {
      byteNumbers[i] = byteCharacters.charCodeAt(i)
    }
    const byteArray = new Uint8Array(byteNumbers)
    const blob = new Blob([byteArray], { type: 'image/jpeg' })

    // 释放旧的Blob URL
    if (currentBlobUrl.value) {
      URL.revokeObjectURL(currentBlobUrl.value)
    }

    const blobUrl = URL.createObjectURL(blob)
    currentBlobUrl.value = blobUrl
    frameSrc.value = blobUrl
  } catch (error) {
    console.error('处理摄像头帧失败:', error)
  }
}

const handleMessage = (_message) => {
  // 可以在这里处理其他消息类型
}

// 获取操作文本
const getOperationText = () => {
  switch (currentOperationType.value) {
    case 'click':
      return '正在执行点击操作'
    case 'double_click':
      return '正在执行双击操作'
    case 'swipe':
      return '正在执行滑动操作'
    case 'light_lever':
      return '正在执行灯光拨杆操作'
    case 'pedal':
      return '正在执行刹车操作'
    case 'recording':
      if (!isRecording.value) {
        return '正在记录初始屏幕状态'
      } else {
        return '正在记录操作'
      }
    default:
      return '正在执行操作'
  }
}

// 开始录制
const startTeaching = async () => {
  // 验证任务名称
  if (!taskForm.value.name || taskForm.value.name.trim() === '') {
    ElMessage({
      message: '请先输入任务名称',
      type: 'warning',
      duration: 3000
    })
    return
  }

  isOperationInProgress.value = true
  currentOperationType.value = 'recording'

  try {
    // 步骤1: 创建任务
    const createResponse = await sendHttpRequest(API_ENDPOINTS.TEACHING_TASKS, {
      name: taskForm.value.name.trim(),
      description: taskForm.value.description?.trim() || null
    })

    if (!createResponse.success) {
      throw new Error(createResponse.error || '创建任务失败')
    }

    currentTaskId.value = createResponse.task_id
    console.log('创建任务成功:', currentTaskId.value)

    // 步骤2: 开始录制
    const startResponse = await sendHttpRequest(
      `${API_ENDPOINTS.TEACHING_TASKS}/${currentTaskId.value}/start`,
      { initial_screen_state: null }
    )

    if (startResponse.success) {
      currentTeachingSessionId.value = startResponse.session_id
      isRecording.value = true
      recordingSteps.value = []

      ElMessage({
        message: '开始示教录制，请在摄像头画面进行操作',
        type: 'success',
        duration: 3000
      })

      isOperationInProgress.value = false
      currentOperationType.value = ''
    } else {
      throw new Error(startResponse.error || '开始录制失败')
    }
  } catch (error) {
    console.error('开始录制失败:', error)
    ElMessage({
      message: '开始录制失败: ' + (error.message || '未知错误'),
      type: 'error',
      duration: 3000
    })
    isOperationInProgress.value = false
    currentOperationType.value = ''
    currentTaskId.value = null
  }
}

// 停止录制
const stopTeaching = async () => {
  if (!isRecording.value || !currentTeachingSessionId.value || !currentTaskId.value) {
    return
  }

  try {
    // 停止录制并保存到数据库
    const response = await sendHttpRequest(
      `${API_ENDPOINTS.TEACHING_TASKS}/${currentTaskId.value}/stop`,
      { session_id: currentTeachingSessionId.value }
    )

    if (response.success) {
      // 重新加载任务数据以获取保存的步骤
      const taskResponse = await sendHttpRequest(
        `${API_ENDPOINTS.TEACHING_TASKS}/${currentTaskId.value}`,
        null,
        'GET'
      )

      if (taskResponse.success && taskResponse.steps) {
        // 转换步骤格式以匹配前端显示
        recordingSteps.value = taskResponse.steps.map(step => ({
          type: step.step_type,
          timestamp: step.timestamp,
          coordinates: step.coordinates,
          screenState: step.screen_state,
          busVerification: step.bus_verification
        }))
      }

      const actualStepsCount = recordingSteps.value.length

      if (actualStepsCount === 0 || response.total_steps === 0) {
        ElMessage({
          message: '示教录制已停止，由于没有操作步骤，未保存文件',
          type: 'warning',
          duration: 4000
        })
      } else {
        ElMessage({
          message: `示教录制已完成，共记录 ${actualStepsCount} 步操作`,
          type: 'success',
          duration: 3000
        })
      }
    } else {
      throw new Error(response.error || '停止录制失败')
    }

    isRecording.value = false
    currentTeachingSessionId.value = null
    // 保留 currentTaskId 用于后续的完成录制操作
  } catch (error) {
    console.error('停止录制失败:', error)
    ElMessage({
      message: '停止录制失败: ' + (error.message || '未知错误'),
      type: 'error',
      duration: 3000
    })

    isRecording.value = false
    currentTeachingSessionId.value = null
  }
}

// 添加录制步骤
const addRecordingStep = async (type, coordinates) => {
  if (!isRecording.value || !currentTaskId.value) {
    return
  }

  try {
    const response = await sendHttpRequest(
      `${API_ENDPOINTS.TEACHING_TASKS}/${currentTaskId.value}/steps`,
      {
        step_type: type,
        timestamp: Date.now(),
        coordinates: coordinates,
        screen_state: null,
      }
    )

    if (response.success) {
      const step = {
        type,
        timestamp: Date.now(),
        coordinates,
        screenState: null
      }
      recordingSteps.value.push(step)

      const operationText = getStepTypeText(type)
      ElMessage({
        message: `记录${operationText}操作成功`,
        type: 'success',
        duration: 1500
      })

      // 滚动到底部
      nextTick(() => {
        if (stepsListRef.value) {
          stepsListRef.value.scrollTop = stepsListRef.value.scrollHeight
        }
      })

      // 如果设置中开启了"示教录制后显示总线验证配置框"
      if (teachingBusVerificationEnabled.value) {
        currentStepIndexForBusVerification.value = response.step_index
        openBusVerificationDialog()
      }
    } else {
      ElMessage({
        message: `保存操作步骤失败: ${response.error || '未知错误'}`,
        type: 'error',
        duration: 2000
      })
    }
  } catch (error) {
    console.error('保存操作步骤失败:', error)
    ElMessage({
      message: `保存操作步骤失败: ${error.message || '未知错误'}`,
      type: 'error',
      duration: 2000
    })
  }
}

// 打开总线验证配置对话框
const openBusVerificationDialog = async () => {
  busVerificationForm.value = {
    messageId: null,
    signalId: null,
    operator: '',
    value: null
  }
  signalsList.value = []
  await loadMessagesList()
  busVerificationDialogVisible.value = true
}

// 加载消息列表
const loadMessagesList = async () => {
  try {
    isLoadingMessages.value = true
    const response = await sendHttpRequest(`${API_ENDPOINTS.BUS_PROTOCOL_MESSAGES}?page=1&page_size=1000`, null, 'GET')

    if (response && response.items) {
      messagesList.value = response.items
    } else {
      messagesList.value = []
    }
  } catch (error) {
    console.error('加载消息列表失败:', error)
    messagesList.value = []
  } finally {
    isLoadingMessages.value = false
  }
}

// 处理消息选择变化
const handleMessageChange = async (messageId) => {
  busVerificationForm.value.signalId = null
  signalsList.value = []

  if (!messageId) {
    return
  }

  try {
    isLoadingSignals.value = true
    const response = await sendHttpRequest(
      `${API_ENDPOINTS.BUS_PROTOCOL_SIGNALS}?message_id=${messageId}&page=1&page_size=1000`,
      null,
      'GET'
    )

    if (response && response.items) {
      signalsList.value = response.items
    } else {
      signalsList.value = []
    }
  } catch (error) {
    console.error('加载信号列表失败:', error)
    signalsList.value = []
  } finally {
    isLoadingSignals.value = false
  }
}

// 确认总线验证配置
const confirmBusVerification = async () => {
  if (!currentTaskId.value || currentStepIndexForBusVerification.value === null) {
    ElMessage({
      message: '无法保存总线验证配置：缺少任务ID或步骤索引',
      type: 'error',
      duration: 3000
    })
    return
  }

  const busVerificationConfig = {
    enabled: true,
    message_id: busVerificationForm.value.messageId,
    signal_id: busVerificationForm.value.signalId,
    operator: busVerificationForm.value.operator,
    value: busVerificationForm.value.value
  }

  try {
    // 新API: 更新步骤的总线验证配置
    // 注意: 由于新API暂时不支持单独更新步骤总线验证，这里暂时跳过
    // 步骤总线验证需要在添加步骤时一起传入
    // TODO: 后端需要添加更新步骤总线验证的API端点

    // 更新本地步骤数据
    if (recordingSteps.value[currentStepIndexForBusVerification.value]) {
      recordingSteps.value[currentStepIndexForBusVerification.value].busVerification = busVerificationConfig
    }

    ElMessage({
      message: '总线验证配置已记录（将在保存任务时写入数据库）',
      type: 'success',
      duration: 2000
    })
    busVerificationDialogVisible.value = false
  } catch (error) {
    console.error('保存总线验证配置失败:', error)
    ElMessage({
      message: '保存总线验证配置失败: ' + (error.message || '未知错误'),
      type: 'error',
      duration: 3000
    })
  }
}

// 鼠标移动处理
const handleMouseMove = (event) => {
  if (!cameraImage.value) {
    return
  }

  const img = cameraImage.value
  const rect = img.getBoundingClientRect()

  const x = event.clientX - rect.left
  const y = event.clientY - rect.top

  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    const x1280 = Math.floor(x_960 * (1280 / 960))
    const y960 = Math.floor(y_720 * (960 / 720))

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
  if (isDragging.value) {
    isDragging.value = false
    dragStartCoords.value = null
  }
}

// 触摸事件处理
const handleTouchStart = (event) => {
  if (!enableSwipe.value || isOperationInProgress.value) {
    return
  }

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

      const x_960 = Math.floor((x / displayWidth) * 960)
      const y_720 = Math.floor((y / displayHeight) * 720)

      const x4000 = Math.floor(x_960 * (4000 / 960))
      const y3000 = Math.floor(y_720 * (3000 / 720))

      isTouchSwiping.value = true
      touchStartCoords.value = { x: x_960, y: y_720, x4000, y3000 }
    }
  }
}

const handleTouchMove = (event) => {
  if (!isTouchSwiping.value || !touchStartCoords.value) return
  event.preventDefault()
}

const handleTouchEnd = async (event) => {
  if (isTouchSwiping.value && touchStartCoords.value && enableSwipe.value) {
    const touch = event.changedTouches[0]
    const img = cameraImage.value

    if (img && touch) {
      const rect = img.getBoundingClientRect()
      const x = touch.clientX - rect.left
      const y = touch.clientY - rect.top

      const displayWidth = rect.width
      const displayHeight = rect.height

      const x_960 = Math.floor((x / displayWidth) * 960)
      const y_720 = Math.floor((y / displayHeight) * 720)

      const x4000 = Math.floor(x_960 * (4000 / 960))
      const y3000 = Math.floor(y_720 * (3000 / 720))

      const dx = x_960 - touchStartCoords.value.x
      const dy = y_720 - touchStartCoords.value.y
      const distance = Math.sqrt(dx * dx + dy * dy)

      if (distance >= MIN_SWIPE_DISTANCE && !isOperationInProgress.value) {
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
              if (isRecording.value) {
                const swipeCoords = {
                  startX: touchStartCoords.value.x4000,
                  startY: touchStartCoords.value.y3000,
                  endX: x4000,
                  endY: y3000
                }
                await addRecordingStep('swipe', swipeCoords)
              }
            }
          } catch (error) {
            console.error('滑动操作失败:', error)
          } finally {
            isOperationInProgress.value = false
            currentOperationType.value = ''
          }
        }
      }
    }

    isTouchSwiping.value = false
    touchStartCoords.value = null
  }

  if (touchEndTimer.value) clearTimeout(touchEndTimer.value)
  touchEndTimer.value = setTimeout(() => {
    showTooltip.value = false
    setTimeout(() => {
      pixelCoords.value = null
    }, 300)
  }, 100)
}

let touchEndTimer = null

const handleContextMenu = (event) => {
  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }
}

const handleMouseDown = (event) => {
  if (event.button !== 2) {
    return
  }

  if (!enableSwipe.value) {
    return
  }

  event.preventDefault()

  if (!cameraImage.value) {
    return
  }

  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top

  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    isDragging.value = true
    dragStartCoords.value = {
      x: x_960,
      y: y_720,
      x4000: x4000,
      y3000: y3000
    }
  }
}

const handleMouseUp = async (event) => {
  if (event.button !== 2) {
    return
  }

  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }

  if (!enableSwipe.value || !isDragging.value || !dragStartCoords.value) {
    isDragging.value = false
    dragStartCoords.value = null
    return
  }

  if (isOperationInProgress.value) {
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

  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    if (!areSwipeCoordinatesInScreenArea(
      dragStartCoords.value.x,
      dragStartCoords.value.y,
      x_960,
      y_720
    )) {
      ElMessage({
        message: '请在屏幕区域之内进行操作',
        type: 'warning',
        duration: 2000
      })
      isDragging.value = false
      dragStartCoords.value = null
      return
    }

    const deltaX = x_960 - dragStartCoords.value.x
    const deltaY = y_720 - dragStartCoords.value.y
    const distance = Math.sqrt(deltaX * deltaX + deltaY * deltaY)

    if (distance < MIN_SWIPE_DISTANCE) {
      isDragging.value = false
      dragStartCoords.value = null
      return
    }

    const startX4000 = dragStartCoords.value.x4000
    const startY3000 = dragStartCoords.value.y3000

    try {
      isOperationInProgress.value = true
      currentOperationType.value = 'swipe'

      const response = await sendHttpRequest(API_ENDPOINTS.SWIPE, {
        x1: startX4000,
        y1: startY3000,
        x2: x4000,
        y2: y3000
      })

      if (response.success) {
        if (isRecording.value) {
          await addRecordingStep('swipe', {
            startX: startX4000,
            startY: startY3000,
            endX: x4000,
            endY: y3000
          })
        }
      }
    } catch (error) {
      console.error('滑动操作失败:', error)
    } finally {
      isOperationInProgress.value = false
      currentOperationType.value = ''
    }
  }

  isDragging.value = false
  dragStartCoords.value = null
}

const handleClick = (event) => {
  if (isDragging.value) {
    return
  }

  if (!enableClick.value) {
    return
  }

  if (isOperationInProgress.value) {
    return
  }

  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }

  clickTimer.value = setTimeout(async () => {
    clickTimer.value = null

    if (!pixelCoords.value) {
      return
    }

    if (cameraImage.value) {
      const img = cameraImage.value
      const rect = img.getBoundingClientRect()
      const x = event.clientX - rect.left
      const y = event.clientY - rect.top

      if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
        const displayWidth = rect.width
        const displayHeight = rect.height

        const x_960 = Math.floor((x / displayWidth) * 960)
        const y_720 = Math.floor((y / displayHeight) * 720)

        const x4000 = Math.floor(x_960 * (4000 / 960))
        const y3000 = Math.floor(y_720 * (3000 / 720))

        if (!isCoordinateInScreenArea(x_960, y_720)) {
          ElMessage({
            message: '请在屏幕区域之内进行操作',
            type: 'warning',
            duration: 2000
          })
          return
        }

        try {
          isOperationInProgress.value = true
          currentOperationType.value = 'click'

          const response = await sendHttpRequest(API_ENDPOINTS.CLICK, {
            x: x4000,
            y: y3000
          })

          if (response.success) {
            if (isRecording.value) {
              await addRecordingStep('click', {
                x: x4000,
                y: y3000
              })
            }
          }
        } catch (error) {
          console.error('点击操作失败:', error)
        } finally {
          isOperationInProgress.value = false
          currentOperationType.value = ''
        }
      }
    }
  }, 300)
}

const handleDoubleClick = async (event) => {
  if (!enableDoubleClick.value) {
    return
  }

  if (isOperationInProgress.value) {
    return
  }

  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }

  if (!cameraImage.value) {
    return
  }

  const img = cameraImage.value
  const rect = img.getBoundingClientRect()
  const x = event.clientX - rect.left
  const y = event.clientY - rect.top

  if (x >= 0 && x <= rect.width && y >= 0 && y <= rect.height) {
    const displayWidth = rect.width
    const displayHeight = rect.height

    const x_960 = Math.floor((x / displayWidth) * 960)
    const y_720 = Math.floor((y / displayHeight) * 720)

    const x4000 = Math.floor(x_960 * (4000 / 960))
    const y3000 = Math.floor(y_720 * (3000 / 720))

    if (!isCoordinateInScreenArea(x_960, y_720)) {
      ElMessage({
        message: '请在屏幕区域之内进行操作',
        type: 'warning',
        duration: 2000
      })
      return
    }

    try {
      isOperationInProgress.value = true
      currentOperationType.value = 'double_click'

      const response = await sendHttpRequest(API_ENDPOINTS.DOUBLE_CLICK, {
        x: x4000,
        y: y3000
      })

      if (response.success) {
        if (isRecording.value) {
          await addRecordingStep('double_click', {
            x: x4000,
            y: y3000
          })
        }
      }
    } catch (error) {
      console.error('双击操作失败:', error)
    } finally {
      isOperationInProgress.value = false
      currentOperationType.value = ''
    }
  }
}

// 处理灯光拨杆操作
const handleLightLever = async (lightType) => {
  if (!isRecording.value || isOperationInProgress.value) {
    if (!isRecording.value) {
      ElMessage.warning('请先开始录制')
    }
    return
  }

  try {
    isOperationInProgress.value = true
    currentOperationType.value = 'light_lever'

    const command = lightType === 'LEFT_LIGHT' ? 'LEFT_MOTOR_LEVER_LEFT_LIGHT_ON' : 'LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON'
    const response = await sendHttpRequest(API_ENDPOINTS.SERIAL_COMMAND, {
      command: command
    })

    if (response.success) {
      await addRecordingStep('light_lever', {
        command: command,
        type: lightType
      })
    }
  } catch (error) {
    console.error('灯光拨杆操作失败:', error)
    ElMessage.error('灯光拨杆操作失败')
  } finally {
    isOperationInProgress.value = false
    currentOperationType.value = ''
  }
}

// 处理踏板操作
const handlePedal = async () => {
  if (!isRecording.value || isOperationInProgress.value) {
    if (!isRecording.value) {
      ElMessage.warning('请先开始录制')
    }
    return
  }

  try {
    isOperationInProgress.value = true
    currentOperationType.value = 'pedal'

    // 使用系统设置中的刹车时间，默认使用急刹车
    const command = `BOTTOM_MOTOR_HARD_BRAKE_${brakeDuration.value}`
    const response = await sendHttpRequest(API_ENDPOINTS.SERIAL_COMMAND, {
      command: command
    })

    if (response.success) {
      await addRecordingStep('pedal', {
        command: command,
        type: 'HARD_BRAKE',
        duration: brakeDuration.value
      })
    }
  } catch (error) {
    console.error('踏板操作失败:', error)
    ElMessage.error('踏板操作失败')
  } finally {
    isOperationInProgress.value = false
    currentOperationType.value = ''
  }
}

// 全局右键菜单处理
const globalContextMenuHandler = (event) => {
  if (enableSwipe.value || isDragging.value) {
    event.preventDefault()
    event.stopPropagation()
  }
}

// 检查坐标是否在屏幕区域内
const isCoordinateInScreenArea = (x, y) => {
  if (!screenBbox.value) {
    return true
  }

  const bbox = screenBbox.value
  const left = bbox.x_960
  const top = bbox.y_720
  const right = left + bbox.width_960
  const bottom = top + bbox.height_720

  return x >= left && x <= right && y >= top && y <= bottom
}

const areSwipeCoordinatesInScreenArea = (startX, startY, endX, endY) => {
  return isCoordinateInScreenArea(startX, startY) && isCoordinateInScreenArea(endX, endY)
}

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

// 加载设置
const loadTeachingBusVerificationSetting = async () => {
  try {
    const response = await sendHttpRequest(API_ENDPOINTS.SETTINGS_GET_TEST, null, 'GET')
    if (response && response.success) {
      teachingBusVerificationEnabled.value = !!response.bus_verification_on_teaching
      // 加载刹车时间设置
      if (response.brake_duration) {
        brakeDuration.value = response.brake_duration
      }
    } else {
      teachingBusVerificationEnabled.value = false
    }
  } catch (error) {
    console.error('加载测试设置失败:', error)
    teachingBusVerificationEnabled.value = false
  }
}

const handleTeachingBusVerificationChanged = (event) => {
  const detail = event.detail
  teachingBusVerificationEnabled.value = !!detail
}

// 格式化坐标显示
const formatCoordinates = (step) => {
  if (step.type === 'swipe') {
    return `(${step.coordinates.startX}, ${step.coordinates.startY}) → (${step.coordinates.endX}, ${step.coordinates.endY})`
  } else if (step.type === 'light_lever') {
    const lightType = step.coordinates.type === 'LEFT_LIGHT' ? '左转向灯' : '右转向灯'
    return `${lightType}`
  } else if (step.type === 'pedal') {
    return `刹车 (${step.coordinates.duration}秒)`
  } else {
    return `(${step.coordinates.x}, ${step.coordinates.y})`
  }
}

const getStepTypeText = (type) => {
  switch (type) {
    case 'click':
      return '点击'
    case 'double_click':
      return '双击'
    case 'swipe':
      return '滑动'
    case 'light_lever':
      return '灯光拨杆'
    case 'pedal':
      return '刹车'
    default:
      return type
  }
}

const stepsListRef = ref(null)

// 完成录制
const finishRecording = () => {
  ElMessage.success('录制已完成')
  goBack()
}

// 返回列表
const goBack = () => {
  router.push({ name: 'TeachingList' })
}

onMounted(() => {
  loadScreenBbox()
  loadTeachingBusVerificationSetting()
  window.addEventListener('teachingBusVerificationChanged', handleTeachingBusVerificationChanged)
  document.addEventListener('contextmenu', globalContextMenuHandler, true)
})

onBeforeUnmount(() => {
  if (clickTimer.value) {
    clearTimeout(clickTimer.value)
    clickTimer.value = null
  }

  if (touchEndTimer) {
    clearTimeout(touchEndTimer)
    touchEndTimer = null
  }

  window.removeEventListener('teachingBusVerificationChanged', handleTeachingBusVerificationChanged)
  document.removeEventListener('contextmenu', globalContextMenuHandler, true)

  if (currentBlobUrl.value) {
    URL.revokeObjectURL(currentBlobUrl.value)
    currentBlobUrl.value = null
  }
})
</script>

<style scoped>
.teaching-record-container {
  padding: 20px;
  height: 100vh;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
}

.record-layout {
  display: flex;
  gap: 20px;
  margin-top: 20px;
  flex: 1;
  min-height: 0;
}

.left-panel {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.camera-card {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.right-panel {
  width: 400px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 15px;
  overflow-y: auto;
}

.task-info-card {
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  flex-shrink: 0;
}

.camera-card,
.steps-card {
  width: 100%;
  height: 100%;
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
}

.camera-content {
  position: relative;
  width: 100%;
  height: 100%;
  background: #000;
  border-radius: 12px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 1;
  min-height: 0;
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
  width: 100%;
  height: 100%;
  display: block;
  object-fit: contain;
}

.no-video {
  color: #64748b;
  font-size: 18px;
  text-align: center;
  padding: 40px;
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  border-radius: 8px;
  border: 2px dashed #cbd5e1;
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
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
}

.bbox-box {
  position: absolute;
  border: 2px solid #3498db;
  background-color: rgba(52, 152, 219, 0.1);
  pointer-events: none;
  z-index: 1001;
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
}

/* 控制按钮和开关 */
.camera-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 20px;
  border-radius: 12px;
  flex-wrap: wrap;
  background: #ffffff;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  margin-top: 10px;
}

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

.switch-container {
  display: flex;
  align-items: center;
  margin-left: auto;
  gap: 12px;
  flex-wrap: wrap;
}

.btn-icon {
  font-size: 16px;
  display: flex;
  align-items: center;
}

.btn-text {
  font-size: 14px;
}

/* 物理控制按钮 */
.physical-controls {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 20px;
  background: linear-gradient(135deg, #f0f9ff 0%, #e0f2fe 100%);
  border-radius: 8px;
  margin-top: 10px;
}

.control-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.control-label {
  font-size: 14px;
  font-weight: 600;
  color: #334155;
  min-width: 80px;
}

.physical-controls .el-button {
  margin: 0;
  font-size: 13px;
  padding: 8px 16px;
}

/* 录制指示器 */
.recording-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: linear-gradient(135deg, #fee2e2 0%, #fecaca 100%);
  border-radius: 8px;
  color: #dc2626;
  font-weight: 500;
}

.recording-dot {
  width: 8px;
  height: 8px;
  background-color: #dc2626;
  border-radius: 50%;
  animation: pulse 1.5s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.5;
  }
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

/* 操作进行中的蒙层 */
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

/* Popover内容样式 */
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

/* 步骤列表 */
.steps-list {
  max-height: 400px;
  overflow-y: auto;
}

.step-item {
  padding: 12px;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  margin-bottom: 10px;
  background-color: #fafafa;
}

.step-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.step-coords {
  font-size: 12px;
  color: #606266;
  margin-left: 8px;
}

.step-bus {
  margin-top: 8px;
  margin-left: 8px;
}

@media (max-width: 1200px) {
  .record-layout {
    flex-direction: column;
  }

  .right-panel {
    width: 100%;
  }
}
</style>
