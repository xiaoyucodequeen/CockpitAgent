/**
 * 全局任务执行状态管理
 * 用于管理示教测试和随机压力测试的互斥执行
 */
import { ref, computed } from 'vue'
import { API_BASE_URL, getApiUrl, API_ENDPOINTS } from '../config/api'

// 全局执行状态
const globalTaskStatus = ref({
  type: null,  // 'teaching' | 'random' | null
  taskId: null,
  status: null  // 'running' | 'paused' | null
})

// 轮询定时器
const pollingTimer = ref(null)

// WebSocket 连接
let ws = null
const reconnectAttempts = ref(0)
const MAX_RECONNECT_ATTEMPTS = 5
const RECONNECT_DELAY = 3000

/**
 * 全局任务执行状态管理 Composable
 */
export function useTaskExecution() {
  const hasRunningTask = computed(() => {
    return globalTaskStatus.value.type !== null
  })

  /**
   * 更新任务状态
   */
  const updateTaskStatus = (type, taskId, status) => {
    globalTaskStatus.value = { type, taskId, status }
    console.log('[TaskExecution] 状态更新:', globalTaskStatus.value)
  }

  /**
   * 清除任务状态
   */
  const clearTaskStatus = () => {
    globalTaskStatus.value = { type: null, taskId: null, status: null }
    console.log('[TaskExecution] 状态已清除')
  }

  /**
   * 通过 API 获取运行任务状态
   */
  const pollRunningTask = async () => {
    try {
      // 同时检查示教和随机测试的运行状态
      const [teachingRes, randomRes] = await Promise.allSettled([
        fetch(getApiUrl('/teaching/running_task')),
        fetch(getApiUrl(API_ENDPOINTS.RANDOM_TEST_RUNNING_TASK))
      ])

      // 检查示教测试
      if (teachingRes.status === 'fulfilled' && teachingRes.value.ok) {
        const teachingData = await teachingRes.value.json()
        if (teachingData.success && teachingData.is_running) {
          updateTaskStatus('teaching', teachingData.task_id, 'running')
          return
        }
      }

      // 检查随机测试
      if (randomRes.status === 'fulfilled' && randomRes.value.ok) {
        const randomData = await randomRes.value.json()
        if (randomData.success && randomData.is_running) {
          updateTaskStatus('random', randomData.task_id, 'running')
          return
        }
      }

      // 如果没有运行的任务，清除状态
      if (hasRunningTask.value) {
        clearTaskStatus()
      }
    } catch (error) {
      console.error('[TaskExecution] 获取运行任务状态失败:', error)
    }
  }

  /**
   * 启动 WebSocket 连接监听任务状态变化
   */
  const startWebSocketListener = () => {
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) {
      console.log('[TaskExecution] WebSocket 已连接')
      return
    }

    const wsUrl = getApiUrl('/ws').replace('https://', 'wss://').replace('http://', 'ws://')

    ws = new WebSocket(wsUrl)

    ws.onopen = () => {
      console.log('[TaskExecution] WebSocket 已连接')
      reconnectAttempts.value = 0
    }

    ws.onclose = () => {
      console.log('[TaskExecution] WebSocket 连接关闭')
      // 延迟重连
      setTimeout(() => {
        if (reconnectAttempts.value < MAX_RECONNECT_ATTEMPTS) {
          reconnectAttempts.value++
          console.log(`[TaskExecution] 尝试重连 (${reconnectAttempts.value}/${MAX_RECONNECT_ATTEMPTS})`)
          startWebSocketListener()
        }
      }, RECONNECT_DELAY)
    }

    ws.onerror = (error) => {
      console.error('[TaskExecution] WebSocket 错误:', error)
    }

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)

        // 处理任务状态更新
        if (data.type === 'task_started') {
          updateTaskStatus(data.task_type || data.type, data.task_id, 'running')
        } else if (data.type === 'task_completed' || data.type === 'task_cancelled') {
          // 检查是否是当前任务
          if (globalTaskStatus.value.taskId === data.task_id) {
            clearTaskStatus()
          }
        } else if (data.type === 'task_progress') {
          // 更新进度信息（如果需要）
          if (globalTaskStatus.value.taskId === data.task_id) {
            globalTaskStatus.value.progress = data.progress
          }
        }
      } catch (error) {
        console.error('[TaskExecution] 解析 WebSocket 消息失败:', error)
      }
    }
  }

  /**
   * 停止 WebSocket 监听
   */
  const stopWebSocketListener = () => {
    if (ws) {
      ws.close()
      ws = null
    }
    if (pollingTimer.value) {
      clearInterval(pollingTimer.value)
      pollingTimer.value = null
    }
  }

  /**
   * 初始化任务状态监听
   */
  const init = () => {
    // 先轮询一次获取初始状态
    pollRunningTask()

    // 启动 WebSocket 监听
    startWebSocketListener()

    // 作为备用，每 10 秒轮询一次
    pollingTimer.value = setInterval(pollRunningTask, 10000)
  }

  return {
    globalTaskStatus,
    hasRunningTask,
    updateTaskStatus,
    clearTaskStatus,
    pollRunningTask,
    startWebSocketListener,
    stopWebSocketListener,
    init
  }
}

// 导出单例
let taskExecutionInstance = null

export function useTaskExecutionSingleton() {
  if (!taskExecutionInstance) {
    taskExecutionInstance = useTaskExecution()
  }
  return taskExecutionInstance
}
