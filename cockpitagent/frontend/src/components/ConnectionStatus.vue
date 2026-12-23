<template>
  <div class="status-group">
    <div class="status-indicator" :class="connectionStatus">
      <span class="status-dot"></span>
      <span class="status-text">WebSocket: {{ statusText }}</span>
    </div>
    <div
      class="status-indicator robot-status"
      :class="robotStatusClass"
      @click="handleRobotStatusClick"
    >
      <span class="status-dot"></span>
      <span class="status-text">机械臂: {{ robotStatusText }}</span>
    </div>
  </div>

  <!-- 清除机械臂错误对话框 - 有运行任务时 -->
  <el-dialog
    v-model="showRunningTasksDialog"
    title="检测到运行中的任务"
    width="500px"
  >
    <p>机械臂当前处于错误状态，但检测到以下任务正在运行：</p>
    <el-table :data="runningTasks" style="margin: 15px 0;" max-height="300px">
      <el-table-column prop="type" label="任务类型" width="100" />
      <el-table-column prop="name" label="任务名称" />
      <el-table-column prop="status" label="状态" width="80">
        <template #default="scope">
          <el-tag :type="getStatusTagType(scope.row.status)" size="small">
            {{ scope.row.status === 'running' ? '运行中' : '等待中' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>
    <p style="margin-top: 15px; color: #E6A23C; font-weight: 500;">
      建议先停止所有运行中的任务，然后再尝试清除机械臂错误。
    </p>
    <template #footer>
      <el-button @click="showRunningTasksDialog = false">取消</el-button>
      <el-button type="warning" @click="handleStopAllTasks" :loading="stoppingTasks">
        停止所有任务
      </el-button>
    </template>
  </el-dialog>

  <!-- 清除机械臂错误对话框 - 无运行任务时 -->
  <el-dialog
    v-model="showClearErrorDialog"
    title="清除机械臂错误"
    width="400px"
  >
    <p>机械臂当前处于错误状态，是否尝试清除错误并返回初始位置？</p>
    <template #footer>
      <el-button @click="showClearErrorDialog = false">取消</el-button>
      <el-button type="primary" @click="handleClearError" :loading="clearingError">
        确认清除
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getApiUrl, WS_URL } from '@/config/api'
import { useRobotLockStore } from '@/stores/robotLock'

// Props
interface Props {
  autoConnect?: boolean
  wsUrl?: string
  emitFrame?: boolean // 是否emit frame事件（默认true，AITest页面可以设为false）
}

const props = withDefaults(defineProps<Props>(), {
  autoConnect: true,
  wsUrl: WS_URL,
  emitFrame: true
})

// Emits
const emit = defineEmits<{
  (e: 'connected'): void
  (e: 'disconnected'): void
  (e: 'error', error: Event): void
  (e: 'frame', frameData: string): void
  (e: 'message', message: string): void
  (e: 'robot-status', status: RobotStatus): void
}>()

// 暴露给父组件的方法和属性
export interface RobotStatus {
  mode: number | null
  mode_name: string
  timestamp?: string
  error?: string
}

// WebSocket状态
const ws = ref<WebSocket | null>(null)
const connectionStatus = ref<'connected' | 'disconnected' | 'error'>('disconnected')
const statusText = ref('连接中...')
const isManualDisconnect = ref(false)
const reconnectTimer = ref<ReturnType<typeof setTimeout> | null>(null)

// 机器人状态
const robotStatus = ref<RobotStatus | null>(null)
const robotStatusText = ref('未知')
const robotStatusClass = ref<'connected' | 'disconnected' | 'error' | 'warning'>('disconnected')

// 清除错误对话框状态
const showClearErrorDialog = ref(false)
const clearingError = ref(false)
const showRunningTasksDialog = ref(false)
const stoppingTasks = ref(false)
const runningTasks = ref([])

// Robot lock store
const robotLockStore = useRobotLockStore()

// 处理机械臂状态点击
const handleRobotStatusClick = async () => {
  if (robotStatusClass.value === 'error') {
    // 首先检查是否有运行中的任务
    await checkRunningTasks()
  }
}

// 检查运行中的任务
const checkRunningTasks = async () => {
  try {
    const url = getApiUrl('/running_tasks')
    const response = await fetch(url)
    const data = await response.json()

    if (data.has_running_tasks && data.tasks && data.tasks.length > 0) {
      // 有运行中的任务，显示警告对话框
      runningTasks.value = data.tasks
      showRunningTasksDialog.value = true
    } else {
      // 没有运行中的任务，直接显示清除错误确认对话框
      showClearErrorDialog.value = true
    }
  } catch (error: any) {
    console.error('检查运行中的任务失败:', error)
    // 出错时也显示清除错误确认对话框
    showClearErrorDialog.value = true
  }
}

// 停止所有运行中的任务
const handleStopAllTasks = async () => {
  stoppingTasks.value = true
  try {
    const url = getApiUrl('/stop_all_tasks')
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' }
    })
    const data = await response.json()

    if (data.success) {
      ElMessage.success(data.message || '任务已停止')
      // 关闭运行任务对话框，显示清除错误对话框
      showRunningTasksDialog.value = false
      // 等待一小段时间让任务状态更新
      setTimeout(() => {
        showClearErrorDialog.value = true
      }, 500)
    } else {
      ElMessage.error(data.message || '停止任务失败')
    }
  } catch (error: any) {
    ElMessage.error('停止任务失败: ' + error.message)
  } finally {
    stoppingTasks.value = false
  }
}

// 获取状态标签类型
const getStatusTagType = (status: string) => {
  if (status === 'running') return 'danger'
  if (status === 'pending') return 'warning'
  return 'info'
}

// 清除机械臂错误
const handleClearError = async () => {
  clearingError.value = true
  try {
    const url = getApiUrl('/clear_robot_error')
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' }
    })
    const data = await response.json()

    if (data.success) {
      ElMessage.success(data.message || '错误已清除')
    } else {
      ElMessage.error(data.message || '清除错误失败')
    }
  } catch (error: any) {
    ElMessage.error('请求失败: ' + error.message)
  } finally {
    clearingError.value = false
    showClearErrorDialog.value = false
  }
}

// WebSocket连接方法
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
    ws.value = new WebSocket(props.wsUrl)
    
    ws.value.onopen = () => {
      connectionStatus.value = 'connected'
      statusText.value = '已连接'
      console.log('WebSocket 连接已建立')
      emit('connected')
    }
    
    ws.value.onmessage = (event: MessageEvent) => {
      const message = event.data

      // Handle JSON messages (including robot lock notifications)
      if (!message.startsWith('FRAME:') && !message.startsWith('ROBOT_STATUS:') && message !== 'PING') {
        try {
          const data = JSON.parse(message)
          if (data.type === 'robot_lock_acquired') {
            robotLockStore.updateLockStatus(data.data)
          } else if (data.type === 'robot_lock_released') {
            robotLockStore.resetLock()
          }
        } catch (e) {
          // Not JSON, continue processing
        }
      }

      if (message.startsWith('FRAME:')) {
        // 如果emitFrame为false，跳过frame处理以节省性能
        if (!props.emitFrame) {
          return
        }
        const base64Data = message.split('FRAME:')[1]
        emit('frame', base64Data)
      } else if (message === 'PING') {
        console.log('收到服务器心跳')
        // 响应服务器心跳
        ws.value?.send('PONG')
      } else if (message.startsWith('ROBOT_STATUS:')) {
        // 接收机器人状态
        try {
          const statusJson = message.split('ROBOT_STATUS:')[1]
          const status: RobotStatus = JSON.parse(statusJson)
          robotStatus.value = status

          // 更新状态文本和样式
          if (status.error) {
            robotStatusText.value = status.error
            robotStatusClass.value = 'error'
          } else if (status.mode === null) {
            robotStatusText.value = '连接失败'
            robotStatusClass.value = 'error'
          } else {
            robotStatusText.value = status.mode_name || `模式${status.mode}`

            // 根据模式设置状态样式
            if (status.mode === 9) {
              // 错误状态
              robotStatusClass.value = 'error'
            } else if (status.mode === 11) {
              // 碰撞检测
              robotStatusClass.value = 'error'
            } else if (status.mode === 5) {
              // 使能且空闲
              robotStatusClass.value = 'connected'
            } else if (status.mode === 7 || status.mode === 8) {
              // 运行中或单次运动
              robotStatusClass.value = 'warning'
            } else {
              // 其他状态
              robotStatusClass.value = 'disconnected'
            }
          }

          emit('robot-status', status)
        } catch (error) {
          console.error('解析机器人状态失败:', error)
        }
      }

      // 发送所有消息给父组件
      emit('message', message)
    }
    
    ws.value.onerror = (error: Event) => {
      connectionStatus.value = 'error'
      statusText.value = '连接错误'
      console.error('WebSocket error:', error)
      emit('error', error)
    }
    
    ws.value.onclose = () => {
      connectionStatus.value = 'disconnected'
      statusText.value = '连接已断开'
      console.log('WebSocket 连接已关闭')
      emit('disconnected')
      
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
    emit('error', error as Event)
  }
}

// 断开连接方法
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

// 发送消息方法
const sendMessage = (message: string) => {
  if (ws.value && ws.value.readyState === WebSocket.OPEN) {
    ws.value.send(message)
    return true
  }
  console.warn('WebSocket 未连接，无法发送消息')
  return false
}

// 获取WebSocket实例
const getWebSocket = () => ws.value

// 检查连接状态
const isConnected = () => {
  return ws.value !== null && ws.value.readyState === WebSocket.OPEN
}

// 暴露给父组件
defineExpose({
  connect,
  disconnect,
  sendMessage,
  getWebSocket,
  isConnected,
  ws,
  connectionStatus,
  robotStatus
})

// 生命周期
onMounted(() => {
  if (props.autoConnect) {
    connect()
  }
})

onBeforeUnmount(() => {
  disconnect()
})
</script>

<style scoped>
.status-group {
  display: flex;
  gap: var(--spacing-md);
  align-items: center;
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  padding: var(--spacing-sm) var(--spacing-lg);
  background: var(--bg-secondary);
  border-radius: var(--radius-md);
  transition: all var(--transition-base);
}

.status-indicator:hover {
  background: var(--bg-tertiary);
}

.status-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  animation: pulse 2s infinite;
  flex-shrink: 0;
}

.status-indicator.connected .status-dot {
  background-color: var(--success-color);
  box-shadow: 0 0 8px rgba(16, 185, 129, 0.4);
}

.status-indicator.disconnected .status-dot {
  background-color: var(--warning-color);
  box-shadow: 0 0 8px rgba(245, 158, 11, 0.4);
}

.status-indicator.error .status-dot {
  background-color: var(--danger-color);
  box-shadow: 0 0 8px rgba(239, 68, 68, 0.4);
}

.status-indicator.warning .status-dot {
  background-color: var(--warning-color);
  box-shadow: 0 0 8px rgba(245, 158, 11, 0.4);
}

.status-text {
  color: var(--text-primary);
  font-size: var(--font-size-sm);
  font-weight: var(--font-weight-medium);
}

.robot-status {
  margin-left: 0;
}

.robot-status.error {
  cursor: pointer;
  transition: all 0.2s;
}

.robot-status.error:hover {
  transform: scale(1.02);
  background-color: var(--bg-tertiary);
}

.robot-status.error .status-dot {
  animation: error-pulse 1.5s infinite;
}

@keyframes error-pulse {
  0%, 100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.6;
    transform: scale(1.1);
  }
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.5;
  }
}
</style>
