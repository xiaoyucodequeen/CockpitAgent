import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import router from './router'

// 导入全局样式
import './styles/variables.css'
import './styles/common.css'

// 注册 Element Plus 图标
import { registerIcons } from './utils/icons'

// 导入 robot lock store 和 API 配置
import { useRobotLockStore } from './stores/robotLock'
import { BACKEND_BASE_URL, WS_URL } from './config/api'

const app = createApp(App)
const pinia = createPinia()

registerIcons(app)
app.use(pinia).use(router).use(ElementPlus).mount('#app')

const robotLockStore = useRobotLockStore()

// Fetch initial robot lock status after app mount
fetch(`${BACKEND_BASE_URL}/api/robot-lock/status`)
  .then(r => r.json())
  .then(data => {
    if (data.success) {
      robotLockStore.updateLockStatus(data)
    }
  })
  .catch(e => console.error('Failed to fetch lock status:', e))

// 建立 WebSocket 连接监听锁状态变化
function connectWebSocket() {
  const ws = new WebSocket(WS_URL)

  ws.onopen = () => {
    console.log('[RobotLock] WebSocket 已连接')
  }

  ws.onclose = () => {
    console.log('[RobotLock] WebSocket 连接关闭，尝试重连...')
    setTimeout(connectWebSocket, 3000)
  }

  ws.onerror = (error) => {
    console.error('[RobotLock] WebSocket 错误:', error)
  }

  ws.onmessage = (event) => {
    const message = event.data.trim()

    // 只处理 JSON 格式的消息（以 { 开头）
    // 忽略其他格式的消息，如 FRAME:...（相机帧）、ROBOT_STAT...（机器人状态）等
    if (!message.startsWith('{')) {
      return
    }

    try {
      const data = JSON.parse(message)

      // 监听锁状态变化消息
      if (data.type === 'robot_lock_acquired') {
        console.log('[RobotLock] 锁已获取:', data.data)
        robotLockStore.updateLockStatus({
          locked: true,
          lock_holder: data.data.lock_holder,
          lock_type: data.data.lock_type,
          lock_acquired_at: data.data.lock_acquired_at,
          task_info: data.data.task_info
        })
      } else if (data.type === 'robot_lock_released') {
        console.log('[RobotLock] 锁已释放')
        robotLockStore.resetLock()
      }
    } catch (error) {
      console.error('[RobotLock] 解析 JSON 消息失败:', error)
    }
  }
}

// 启动 WebSocket 连接
connectWebSocket()
