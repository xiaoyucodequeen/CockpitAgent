<template>
  <div class="self-learning-container">
    <PageHeader title="UOG 自动探索" :icon="ReadingIcon">
      <ConnectionStatus :emitFrame="false" />
    </PageHeader>

    <div class="content-layout" ref="contentLayout">
      <!-- 左侧：摄像头画面 -->
      <div class="left-panel" :style="{ width: leftPanelWidth + 'px' }" ref="leftPanel">
        <CameraView />
      </div>

      <!-- 可拖动分隔条 -->
      <div class="resizer" @mousedown="handleResizeStart" @touchstart="handleResizeStart"></div>

      <!-- 右侧：控制面板 + 日志 -->
      <div class="right-panel" :style="{ width: rightPanelWidth + 'px' }" ref="rightPanel">
        <!-- 控制区 -->
        <div class="control-card">
          <div class="control-header">
            <h3>探索控制</h3>
            <div class="clip-status" :class="serviceHealthy ? 'healthy' : 'unhealthy'">
              <span class="dot"></span>
              <span>{{ serviceHealthy ? '探索服务在线' : '探索服务离线' }}</span>
            </div>
          </div>
          <div class="control-body">
            <div class="form-row">
              <label>探索名称</label>
              <el-input v-model="explorationName" placeholder="例如：探索设置页" :disabled="running" style="flex:1" />
            </div>
            <div class="form-row">
              <label>最大步数</label>
              <el-input-number v-model="maxSteps" :min="10" :max="200" :disabled="running" />
            </div>
            <div class="exploration-state">
              <div class="state-item">
                <span class="state-label">当前页面</span>
                <span class="state-value" :title="currentPage">{{ currentPage || '--' }}</span>
              </div>
              <div class="state-item">
                <span class="state-label">待执行元素</span>
                <span class="state-value" :title="pendingElement">{{ pendingElement || '--' }}</span>
              </div>
            </div>
            <div class="btn-row">
              <el-button type="primary" :loading="starting" :disabled="running" @click="handleStart">
                <el-icon><VideoPlay /></el-icon>
                开始探索
              </el-button>
              <el-button type="danger" :disabled="!running" @click="handleStop">
                <el-icon><VideoPause /></el-icon>
                停止探索
              </el-button>
            </div>
          </div>
        </div>

        <!-- 统计卡片 -->
        <div class="stats-row">
          <div class="stat-card">
            <div class="stat-value">{{ stats.observations }}</div>
            <div class="stat-label">观察次数</div>
          </div>
          <div class="stat-card highlight">
            <div class="stat-value">{{ stats.newPages }}</div>
            <div class="stat-label">新页面</div>
          </div>
          <div class="stat-card">
            <div class="stat-value">{{ stats.transitions }}</div>
            <div class="stat-label">确认跳转</div>
          </div>
        </div>

        <!-- 日志时间线 -->
        <div class="log-card">
          <div class="log-header">
            <h3>实时日志</h3>
            <el-button link size="small" @click="clearLogs">清空</el-button>
          </div>
          <div class="log-timeline" ref="logTimeline">
            <div
              v-for="(log, idx) in logs"
              :key="idx"
              class="timeline-item"
              :class="`stage-${log.stage}`"
            >
              <div class="timeline-marker"></div>
              <div class="timeline-content">
                <div class="timeline-meta">
                  <span class="timeline-step" v-if="log.step">步骤 {{ log.step }}</span>
                  <span class="timeline-stage">{{ getStageLabel(log.stage) }}</span>
                  <span class="timeline-time">{{ formatTime(log.timestamp) }}</span>
                </div>
                <div class="timeline-text">
                  <template v-if="log.stage === 'new_page'">
                    CV-PSE 发现新页面，累计 <b>{{ log.count }}</b> 个
                  </template>
                  <template v-else-if="log.stage === 'transition_confirmed'">
                    UOG 已确认跳转关系，累计 <b>{{ log.count }}</b> 条
                  </template>
                  <template v-else-if="log.stage === 'thinking'">
                    {{ log.message || 'UOG 正在根据当前页面选择下一步元素' }}
                  </template>
                  <template v-else-if="log.stage === 'parsed'">
                    <div class="decision-thought">UOG 目标：{{ log.subtask || log.thought || '继续探索当前页面' }}</div>
                    <div class="decision-action">2B 动作：{{ log.action || '等待定位' }}<span v-if="log.action_type">（{{ log.action_type }}）</span></div>
                  </template>
                  <template v-else-if="log.stage === 'safety_blocked'">
                    <span class="error-text">安全拦截：{{ log.reason || log.message || '动作未执行' }}</span>
                  </template>
                  <template v-else-if="log.stage === 'executed'">
                    <span :class="log.success ? 'success-text' : 'error-text'">
                      {{ log.message || (log.success ? '动作执行成功' : `动作执行失败：${log.error_message || '未知错误'}`) }}
                    </span>
                  </template>
                  <template v-else-if="log.stage === 'error'">
                    <span class="error-text">{{ log.message || log.error_message }}</span>
                  </template>
                  <template v-else-if="log.stage === 'completed'">
                    <span :class="log.status === 'failure' ? 'error-text' : 'success-text'">
                      {{ log.message }}
                    </span>
                  </template>
                  <template v-else>
                    {{ log.message }}
                  </template>
                </div>
              </div>
            </div>
            <div v-if="logs.length === 0" class="empty-logs">
              暂无日志，点击“开始探索”启动 UOG 自动探索
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, nextTick, markRaw } from 'vue'
import CameraView from './CameraView.vue'
import ConnectionStatus from '@/components/ConnectionStatus.vue'
import PageHeader from '@/components/PageHeader.vue'
import { API_ENDPOINTS, getApiUrl, getWsUrl } from '@/config/api'
import { Reading, VideoPlay, VideoPause } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'

const ReadingIcon = markRaw(Reading)

// 面板宽度
const contentLayout = ref(null)
const leftPanel = ref(null)
const rightPanel = ref(null)
const leftPanelWidth = ref(0)
const rightPanelWidth = ref(0)
const isResizing = ref(false)
let resizeStartX = 0
let resizeStartLeftWidth = 0
let resizeStartRightWidth = 0

const initPanelWidths = () => {
  const savedLeft = localStorage.getItem('sl_left_panel_width')
  const savedRight = localStorage.getItem('sl_right_panel_width')
  if (savedLeft && savedRight) {
    leftPanelWidth.value = parseInt(savedLeft, 10)
    rightPanelWidth.value = parseInt(savedRight, 10)
  } else {
    const containerWidth = contentLayout.value?.offsetWidth || window.innerWidth - 32
    const resizerWidth = 8
    const gap = 16
    const total = containerWidth - resizerWidth - gap * 2
    leftPanelWidth.value = Math.floor(total * 0.55)
    rightPanelWidth.value = Math.floor(total * 0.45)
    savePanelWidths()
  }
}
const savePanelWidths = () => {
  localStorage.setItem('sl_left_panel_width', leftPanelWidth.value.toString())
  localStorage.setItem('sl_right_panel_width', rightPanelWidth.value.toString())
}
const handleResizeStart = (e) => {
  e.preventDefault()
  isResizing.value = true
  resizeStartX = e.touches ? e.touches[0].clientX : e.clientX
  resizeStartLeftWidth = leftPanelWidth.value
  resizeStartRightWidth = rightPanelWidth.value
  document.addEventListener('mousemove', handleResizeMove)
  document.addEventListener('mouseup', handleResizeEnd)
  document.addEventListener('touchmove', handleResizeMove)
  document.addEventListener('touchend', handleResizeEnd)
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
}
const handleResizeMove = (e) => {
  if (!isResizing.value) return
  const currentX = e.touches ? e.touches[0].clientX : e.clientX
  const deltaX = currentX - resizeStartX
  const containerWidth = contentLayout.value?.offsetWidth || window.innerWidth - 32
  const resizerWidth = 8
  const gap = 16
  const minPanelWidth = 300
  const maxPanelWidth = containerWidth - resizerWidth - gap * 2 - minPanelWidth
  let newLeft = resizeStartLeftWidth + deltaX
  let newRight = resizeStartRightWidth - deltaX
  if (newLeft < minPanelWidth) {
    newLeft = minPanelWidth
    newRight = containerWidth - resizerWidth - gap * 2 - minPanelWidth
  } else if (newRight < minPanelWidth) {
    newRight = minPanelWidth
    newLeft = containerWidth - resizerWidth - gap * 2 - minPanelWidth
  } else if (newLeft > maxPanelWidth) {
    newLeft = maxPanelWidth
    newRight = minPanelWidth
  } else if (newRight > maxPanelWidth) {
    newRight = maxPanelWidth
    newLeft = minPanelWidth
  }
  leftPanelWidth.value = newLeft
  rightPanelWidth.value = newRight
}
const handleResizeEnd = () => {
  if (isResizing.value) {
    isResizing.value = false
    savePanelWidths()
    document.removeEventListener('mousemove', handleResizeMove)
    document.removeEventListener('mouseup', handleResizeEnd)
    document.removeEventListener('touchmove', handleResizeMove)
    document.removeEventListener('touchend', handleResizeEnd)
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
  }
}

// 状态
const explorationName = ref('')
const maxSteps = ref(15)
const running = ref(false)
const starting = ref(false)
const currentSessionId = ref(null)
const serviceHealthy = ref(false)
const currentPage = ref('')
const pendingElement = ref('')
const stats = ref({ observations: 0, newPages: 0, transitions: 0 })
const logs = ref([])
const logTimeline = ref(null)
let ws = null
let reconnectTimer = null
let healthInterval = null
let statusPollTimer = null
let statusErrorShown = false

const addLog = (stage, data = {}) => {
  const previous = logs.value.at(-1)
  if (
    previous
    && previous.stage === stage
    && previous.step === data.step
    && previous.message === data.message
  ) {
    return
  }
  logs.value.push({
    stage,
    timestamp: new Date().toISOString(),
    ...data,
  })
  nextTick(() => {
    const el = logTimeline.value
    if (el) el.scrollTop = el.scrollHeight
  })
}
const clearLogs = () => {
  logs.value = []
}
const formatTime = (iso) => {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}:${d.getSeconds().toString().padStart(2, '0')}`
}
const getStageLabel = (stage) => {
  const map = {
    started: '启动',
    step_start: '开始观察',
    thinking: 'UOG 选择元素',
    parsed: '2B 定位点击',
    executing: '机械臂执行',
    executed: '执行结果',
    safety_blocked: '安全拦截',
    new_page: 'CV-PSE 新页面',
    transition_confirmed: '跳转确认',
    error: '错误',
    completed: '完成',
    cancelled: '已取消',
  }
  return map[stage] || stage
}

const readResponseJson = async (response) => {
  try {
    return await response.json()
  } catch {
    return {}
  }
}

const checkServiceHealth = async () => {
  try {
    const res = await fetch(getApiUrl(API_ENDPOINTS.SELF_LEARNING_CLIP_HEALTH))
    if (res.ok) {
      const data = await res.json()
      serviceHealthy.value = Boolean(data.healthy)
    } else {
      serviceHealthy.value = false
    }
  } catch {
    serviceHealthy.value = false
  }
}

const countItems = (value) => {
  if (Array.isArray(value)) return value.length
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

const applyExplorationState = (state, emitDiscoveries = true) => {
  if (!state) return

  const previousNewPages = stats.value.newPages
  const previousTransitions = stats.value.transitions
  const nextNewPages = countItems(state.new_pages)
  const nextTransitions = countItems(state.confirmed_transitions)

  stats.value.observations = Number(state.observation_count ?? stats.value.observations) || 0
  stats.value.newPages = nextNewPages
  stats.value.transitions = nextTransitions
  currentPage.value = state.current_page_id || ''
  pendingElement.value = state.pending_trigger_element_id || ''

  if (emitDiscoveries && running.value) {
    if (nextNewPages > previousNewPages) {
      addLog('new_page', { count: nextNewPages })
    }
    if (nextTransitions > previousTransitions) {
      addLog('transition_confirmed', { count: nextTransitions })
    }
  }
}

const stopStatusPolling = () => {
  if (statusPollTimer) {
    clearInterval(statusPollTimer)
    statusPollTimer = null
  }
}

const pollStatus = async () => {
  const sessionId = currentSessionId.value
  if (!sessionId) return

  try {
    const response = await fetch(
      getApiUrl(`${API_ENDPOINTS.SELF_LEARNING_STATUS}/${sessionId}`),
    )
    const payload = await readResponseJson(response)
    if (!response.ok || !payload.success) {
      throw new Error(payload.detail || payload.message || `状态查询失败 (${response.status})`)
    }
    if (sessionId !== currentSessionId.value) return

    const state = payload.data || {}
    statusErrorShown = false
    if (state.exploration_state) {
      applyExplorationState(state.exploration_state)
    } else {
      stats.value.observations = Number(state.current_step ?? stats.value.observations) || 0
      stats.value.newPages = Number(state.new_pages ?? stats.value.newPages) || 0
      stats.value.transitions = Number(state.transitions ?? stats.value.transitions) || 0
    }

    if (['completed', 'cancelled', 'error', 'failed', 'stopped'].includes(state.status)) {
      const wasRunning = running.value
      running.value = false
      starting.value = false
      stopStatusPolling()
      if (wasRunning) {
        const terminalStage = ['error', 'failed'].includes(state.status)
          ? 'error'
          : state.status === 'completed'
            ? 'completed'
            : 'cancelled'
        const terminalMessage = terminalStage === 'error'
          ? '自动探索异常结束，请查看后端终端日志'
          : terminalStage === 'completed'
            ? 'UOG 自动探索已完成'
            : 'UOG 自动探索已停止'
        addLog(terminalStage, { message: terminalMessage })
      }
    }
  } catch (error) {
    if (!statusErrorShown && running.value) {
      statusErrorShown = true
      addLog('error', { message: `状态同步失败：${error.message}` })
    }
  }
}

const startStatusPolling = () => {
  stopStatusPolling()
  pollStatus()
  statusPollTimer = setInterval(pollStatus, 2000)
}

const finishRunningState = () => {
  running.value = false
  starting.value = false
  pollStatus().finally(stopStatusPolling)
}

// WebSocket
const connectWebSocket = () => {
  try {
    const wsUrl = getWsUrl()
    const socket = new WebSocket(wsUrl)
    socket.onopen = () => {
      ws = socket
    }
    socket.onmessage = (event) => {
      const data = event.data
      if (!data || data.startsWith('FRAME:') || data.startsWith('ROBOT_STAT') || data === 'PING' || data === 'PONG') {
        return
      }
      try {
        const msg = JSON.parse(data)
        if (!['self_learning_progress', 'llm_test_progress'].includes(msg.type) || !msg.data) {
          return
        }

        const progress = msg.data
        if (!currentSessionId.value || progress.session_id !== currentSessionId.value) {
          return
        }

        const normalized = {
          ...progress,
          step: progress.step ?? progress.step_number,
        }
        if (progress.stats && !statusPollTimer) {
          stats.value.observations = Number(progress.stats.steps ?? stats.value.observations) || 0
          stats.value.newPages = Number(progress.stats.new_pages ?? stats.value.newPages) || 0
          stats.value.transitions = Number(progress.stats.transitions ?? stats.value.transitions) || 0
        }
        if (progress.step_number) {
          stats.value.observations = Math.max(stats.value.observations, progress.step_number)
        }
        addLog(progress.stage, normalized)

        if (
          msg.type === 'self_learning_progress'
          && ['completed', 'cancelled', 'error'].includes(progress.stage)
        ) {
          finishRunningState()
        }
      } catch (e) {
        // ignore
      }
    }
    socket.onerror = () => {}
    socket.onclose = () => {
      ws = null
      reconnectTimer = setTimeout(() => {
        if (!ws) connectWebSocket()
      }, 5000)
    }
  } catch (e) {
    console.error('WebSocket连接失败:', e)
  }
}

// 控制
const handleStart = async () => {
  if (running.value) return
  try {
    await ElMessageBox.confirm(
      '确认后机械臂将立即开始动作。请确保车辆处于驻车状态，车机已返回主页，周围无人靠近机械臂。',
      '启动 UOG 自动探索',
      {
        confirmButtonText: '确认并开始',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }

  starting.value = true
  try {
    const res = await fetch(getApiUrl(API_ENDPOINTS.SELF_LEARNING_START), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        max_steps: maxSteps.value,
        name: explorationName.value,
        device_id: 'default',
      }),
    })
    const data = await readResponseJson(res)
    if (!res.ok || !data.success) {
      throw new Error(data.detail || data.message || `启动失败 (${res.status})`)
    }
    currentSessionId.value = data.session_id
    running.value = true
    statusErrorShown = false
    stats.value = { observations: 0, newPages: 0, transitions: 0 }
    currentPage.value = ''
    pendingElement.value = ''
    logs.value = []
    addLog('started', {
      message: explorationName.value
        ? `探索已启动：${explorationName.value}`
        : '探索已启动',
      max_steps: maxSteps.value,
      name: explorationName.value,
    })
    startStatusPolling()
  } catch (e) {
    running.value = false
    addLog('error', { message: `启动失败：${e.message}` })
  } finally {
    starting.value = false
  }
}

const handleStop = async () => {
  if (!currentSessionId.value) return
  try {
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.SELF_LEARNING_STOP}/${currentSessionId.value}`), {
      method: 'POST',
    })
    const payload = await readResponseJson(response)
    if (!response.ok || !payload.success) {
      throw new Error(payload.detail || payload.message || `停止失败 (${response.status})`)
    }
    finishRunningState()
    addLog('cancelled', { message: payload.message || '已停止探索' })
  } catch (e) {
    addLog('error', { message: `停止失败：${e.message}` })
  }
}

const handleWindowResize = () => {
  if (!isResizing.value) {
    const containerWidth = contentLayout.value?.offsetWidth || window.innerWidth - 32
    const resizerWidth = 8
    const gap = 16
    const total = containerWidth - resizerWidth - gap * 2
    const ratio = leftPanelWidth.value / (leftPanelWidth.value + rightPanelWidth.value)
    leftPanelWidth.value = Math.floor(total * ratio)
    rightPanelWidth.value = Math.floor(total * (1 - ratio))
    savePanelWidths()
  }
}

onMounted(() => {
  nextTick(initPanelWidths)
  window.addEventListener('resize', handleWindowResize)
  checkServiceHealth()
  healthInterval = setInterval(checkServiceHealth, 10000)
  connectWebSocket()
})

onBeforeUnmount(() => {
  if (healthInterval) clearInterval(healthInterval)
  stopStatusPolling()
  if (reconnectTimer) clearTimeout(reconnectTimer)
  window.removeEventListener('resize', handleWindowResize)
  handleResizeEnd()
  if (ws) {
    ws.onclose = null
    ws.close()
    ws = null
  }
})
</script>

<style scoped>
.self-learning-container {
  padding: var(--spacing-sm);
  height: 100%;
  display: flex;
  flex-direction: column;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
  box-sizing: border-box;
  overflow: hidden;
}

.content-layout {
  flex: 1;
  display: flex;
  gap: var(--spacing-lg);
  min-height: 0;
  align-items: stretch;
  position: relative;
}

.left-panel {
  flex-shrink: 0;
  min-width: 300px;
  display: flex;
  flex-direction: column;
  background: var(--bg-primary);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  padding: var(--spacing-lg);
  overflow: hidden;
}

.right-panel {
  flex-shrink: 0;
  min-width: 300px;
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
  overflow: hidden;
}

.resizer {
  width: 8px;
  flex-shrink: 0;
  cursor: col-resize;
  background: linear-gradient(135deg, #e2e8f0 0%, #cbd5e1 100%);
  border-radius: var(--radius-sm);
  position: relative;
  transition: background var(--transition-base);
  user-select: none;
  touch-action: none;
}
.resizer:hover {
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
}
.resizer::before {
  content: '';
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  width: 2px;
  height: 40px;
  background: rgba(255,255,255,0.6);
  border-radius: 1px;
}

/* 控制卡片 */
.control-card,
.log-card {
  background: var(--bg-primary);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  padding: var(--spacing-lg);
}

.control-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.control-header h3 {
  margin: 0;
  font-size: var(--font-size-lg);
}

.clip-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 12px;
  font-weight: 500;
}
.clip-status.healthy {
  background: #dcfce7;
  color: #166534;
}
.clip-status.unhealthy {
  background: #fee2e2;
  color: #991b1b;
}
.clip-status .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.form-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.form-row label {
  font-size: 14px;
  color: #475569;
}

.exploration-state {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin: 2px 0 14px;
}
.state-item {
  min-width: 0;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
.state-label {
  display: block;
  margin-bottom: 4px;
  color: #64748b;
  font-size: 11px;
}
.state-value {
  display: block;
  overflow: hidden;
  color: #1e293b;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.btn-row {
  display: flex;
  gap: 12px;
}

/* 统计 */
.stats-row {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}
.stat-card {
  background: var(--bg-primary);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  padding: 14px;
  text-align: center;
}
.stat-card.highlight {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: #fff;
}
.stat-value {
  font-size: 24px;
  font-weight: 700;
  line-height: 1.2;
}
.stat-label {
  font-size: 12px;
  opacity: 0.9;
  margin-top: 4px;
}

/* 日志 */
.log-card {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 0;
  overflow: hidden;
}
.log-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 14px 16px;
  border-bottom: 1px solid #e2e8f0;
}
.log-header h3 {
  margin: 0;
  font-size: var(--font-size-base);
}
.log-timeline {
  flex: 1;
  overflow-y: auto;
  padding: 12px 16px;
}

.empty-logs {
  text-align: center;
  color: #94a3b8;
  padding: 40px 0;
  font-size: 14px;
}

.timeline-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  margin-bottom: 10px;
}
.timeline-marker {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #cbd5e1;
  border: 2px solid #fff;
  box-shadow: 0 0 0 2px #cbd5e1;
  flex-shrink: 0;
  margin-top: 4px;
}
.timeline-item.stage-started .timeline-marker,
.timeline-item.stage-step_start .timeline-marker,
.timeline-item.stage-thinking .timeline-marker,
.timeline-item.stage-parsed .timeline-marker,
.timeline-item.stage-executing .timeline-marker {
  background: #3b82f6;
  box-shadow: 0 0 0 2px #3b82f6;
}
.timeline-item.stage-new_page .timeline-marker,
.timeline-item.stage-transition_confirmed .timeline-marker {
  background: #22c55e;
  box-shadow: 0 0 0 2px #22c55e;
}
.timeline-item.stage-executed .timeline-marker {
  background: #22c55e;
  box-shadow: 0 0 0 2px #22c55e;
}
.timeline-item.stage-safety_blocked .timeline-marker,
.timeline-item.stage-error .timeline-marker {
  background: #ef4444;
  box-shadow: 0 0 0 2px #ef4444;
}
.timeline-item.stage-completed .timeline-marker {
  background: #22c55e;
  box-shadow: 0 0 0 2px #22c55e;
}

.timeline-content {
  flex: 1;
  min-width: 0;
}
.timeline-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}
.timeline-step {
  font-size: 11px;
  font-weight: 600;
  color: #64748b;
}
.timeline-stage {
  font-size: 11px;
  color: #475569;
  background: #f1f5f9;
  padding: 2px 8px;
  border-radius: 4px;
}
.timeline-time {
  font-size: 11px;
  color: #94a3b8;
  margin-left: auto;
}
.timeline-text {
  font-size: 13px;
  color: #334155;
  line-height: 1.5;
  word-break: break-word;
}

.decision-thought {
  color: #475569;
  font-style: italic;
  margin-bottom: 2px;
}
.decision-action {
  color: #3b82f6;
  font-weight: 500;
}

.success-text {
  color: #166534;
  font-weight: 500;
}
.error-text {
  color: #991b1b;
  font-weight: 500;
}
.action-tag {
  display: inline-block;
  font-size: 11px;
  background: #f1f5f9;
  color: #475569;
  padding: 2px 6px;
  border-radius: 4px;
  margin-left: 8px;
}
</style>
