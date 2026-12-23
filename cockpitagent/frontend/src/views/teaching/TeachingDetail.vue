<template>
  <div class="teaching-detail-container">
    <PageHeader title="任务详情">
      <template #icon>
        <el-icon :size="24" color="#ffffff">
          <VideoPlay />
        </el-icon>
      </template>
      <el-button @click="goBack">
        <el-icon><ArrowLeft /></el-icon>
        <span>返回列表</span>
      </el-button>
    </PageHeader>

    <div v-if="loading" v-loading="loading" style="min-height: 400px;"></div>

    <div v-else-if="task" class="detail-layout">
      <!-- 左侧：摄像头画面 -->
      <div class="left-column">
        <!-- 连接状态指示器 -->
        <div class="status-bar">
          <ConnectionStatus
            ref="connectionStatusRef"
            @frame="handleFrame"
            @message="handleMessage"
          />
        </div>
        <!-- 摄像头画面 -->
        <div class="camera-preview-card">
          <div class="camera-preview-wrapper">
            <div v-if="frameSrc" class="camera-preview-image">
              <img :src="frameSrc" alt="Camera Feed" />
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
            <div v-else class="no-video-preview">
              <p>等待视频流...</p>
            </div>
          </div>
        </div>
      </div>

      <!-- 右侧：任务信息 + 执行进度 + 步骤详情 -->
      <div class="right-column">
        <!-- 任务信息卡片 -->
        <el-card class="task-info-card" shadow="never">
          <template #header>
            <div class="card-header">
              <span>任务信息</span>
              <div class="header-actions">
                <el-button v-if="!isEditing" type="primary" @click="startEdit" size="small">
                  <el-icon><Edit /></el-icon>
                  编辑
                </el-button>
                <template v-else>
                  <el-button type="success" @click="saveEdit" size="small">
                    <el-icon><Check /></el-icon>
                    保存
                  </el-button>
                  <el-button @click="cancelEdit" size="small">
                    <el-icon><Close /></el-icon>
                    取消
                  </el-button>
                </template>
                <el-button type="success" @click="handleExecute" :disabled="task.total_steps === 0" size="small">
                  <el-icon><VideoPlay /></el-icon>
                  执行任务
                </el-button>
                <el-button type="danger" @click="handleDeleteTask" size="small">
                  <el-icon><Delete /></el-icon>
                  删除任务
                </el-button>
              </div>
            </div>
          </template>

          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="任务名称">
              <el-input
                v-if="isEditing"
                v-model="editForm.name"
                placeholder="请输入任务名称"
                size="small"
              />
              <span v-else>{{ task.name }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="步骤总数">
              <el-tag>{{ task.total_steps }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="任务描述">
              <el-input
                v-if="isEditing"
                v-model="editForm.description"
                type="textarea"
                :rows="3"
                placeholder="请输入任务描述"
                size="small"
              />
              <span v-else>{{ task.description || '暂无描述' }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="创建时间">
              {{ formatDate(task.created_at) }}
            </el-descriptions-item>
            <el-descriptions-item label="更新时间">
              {{ formatDate(task.updated_at) }}
            </el-descriptions-item>
          </el-descriptions>
        </el-card>

        <!-- Execution Progress Card -->
        <el-card
          v-if="task.last_execution_task_id && executionStatus"
          class="execution-progress-card"
          shadow="hover"
        >
          <template #header>
            <div class="card-header">
              <span class="card-title">执行进度</span>
              <div class="header-actions">
                <el-tag :type="getStatusTagType(executionStatus.status)">
                  {{ getStatusText(executionStatus.status) }}
                </el-tag>
                <el-button
                  v-if="['pending', 'running'].includes(executionStatus.status)"
                  type="danger"
                  size="small"
                  @click="handleStopExecution"
                >
                  <el-icon><Warning /></el-icon>
                  停止
                </el-button>
              </div>
            </div>
          </template>

          <div class="execution-progress-content">
            <!-- Overall Progress Bar -->
            <el-progress
              :percentage="calculateProgress()"
              :status="getProgressStatus(executionStatus.status)"
              :stroke-width="12"
            />

            <!-- Progress Info -->
            <div class="progress-info">
              <div class="progress-item">
                <el-icon><Refresh /></el-icon>
                <span>循环：第 {{ executionStatus.current_loop }}/{{ executionStatus.total_loops }} 轮</span>
              </div>
              <div class="progress-item">
                <el-icon><Operation /></el-icon>
                <span>步骤：第 {{ executionStatus.current_step }}/{{ executionStatus.total_steps }} 步</span>
              </div>
            </div>

            <!-- Error Message (if any) -->
            <div v-if="executionStatus.error_message" class="error-message">
              <el-alert
                type="error"
                :title="executionStatus.error_message"
                :closable="false"
                show-icon
              />
            </div>

            <!-- Polling Error (if any) -->
            <div v-if="pollError" class="poll-error">
              <el-alert
                type="warning"
                :title="pollError"
                :closable="false"
                show-icon
              />
            </div>
          </div>
        </el-card>

        <!-- 步骤详情卡片 -->
        <el-card class="steps-detail-card" shadow="never">
          <template #header>
            <div class="card-header">
              <span>步骤详情</span>
              <el-tag type="info" size="small">{{ task.total_steps }} 步</el-tag>
            </div>
          </template>

          <el-empty v-if="task.steps.length === 0" description="暂无步骤" />

          <div v-else class="steps-list">
            <el-collapse accordion>
              <el-collapse-item
                v-for="(step, index) in task.steps"
                :key="index"
                :name="index"
                :class="{ 'step-running': getStepStatus(index) === 'running' }"
              >
                <template #title>
                  <div class="step-title">
                    <!-- Status Icon -->
                    <el-icon
                      class="step-status-icon"
                      :class="getStepStatusClass(index)"
                    >
                      <component :is="getStepStatusIcon(index)" :class="{ 'is-loading': getStepStatus(index) === 'running' }" />
                    </el-icon>

                    <!-- Step Labels -->
                    <el-tag size="small" type="primary">步骤 {{ index + 1 }}</el-tag>
                    <el-tag size="small">{{ getStepTypeText(step.type) }}</el-tag>

                    <!-- Coordinates -->
                    <span class="step-coords">{{ formatCoordinates(step) }}</span>

                    <!-- Delete Button -->
                    <el-button
                      v-if="!shouldPoll"
                      size="small"
                      type="danger"
                      link
                      @click.stop="deleteStep(index)"
                    >
                      <el-icon><Delete /></el-icon>
                      删除
                    </el-button>
                  </div>
                </template>

                <div class="step-detail-content">
                  <el-descriptions :column="1" border size="small">
                    <el-descriptions-item label="操作类型">
                      <el-tag>{{ getStepTypeText(step.type) }}</el-tag>
                    </el-descriptions-item>
                    <el-descriptions-item label="坐标信息">
                      <pre>{{ JSON.stringify(step.coordinates, null, 2) }}</pre>
                    </el-descriptions-item>
                    <el-descriptions-item v-if="step.screen_state" label="屏幕状态">
                      <el-button size="small" link @click="showScreenState(step.screen_state)">
                        查看屏幕状态
                      </el-button>
                    </el-descriptions-item>
                    <el-descriptions-item v-if="step.bus_verification" label="总线验证">
                      <el-tag type="warning">已配置</el-tag>
                      <el-button size="small" link @click="showBusVerification(step.bus_verification)">
                        查看详情
                      </el-button>
                    </el-descriptions-item>
                  </el-descriptions>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
        </el-card>
      </div>
    </div>

    <!-- 屏幕状态查看对话框 -->
    <el-dialog
      v-model="screenStateDialogVisible"
      title="屏幕状态"
      width="600px"
    >
      <pre class="json-preview">{{ JSON.stringify(currentScreenState, null, 2) }}</pre>
    </el-dialog>

    <!-- 总线验证详情对话框 -->
    <el-dialog
      v-model="busVerificationDialogVisible"
      title="总线验证配置"
      width="500px"
    >
      <el-descriptions :column="1" border v-if="currentBusVerification">
        <el-descriptions-item label="启用状态">
          <el-tag :type="currentBusVerification.enabled ? 'success' : 'info'">
            {{ currentBusVerification.enabled ? '已启用' : '未启用' }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item v-if="currentBusVerification.message_id" label="消息ID">
          {{ currentBusVerification.message_id }}
        </el-descriptions-item>
        <el-descriptions-item v-if="currentBusVerification.signal_id" label="信号ID">
          {{ currentBusVerification.signal_id }}
        </el-descriptions-item>
        <el-descriptions-item v-if="currentBusVerification.operator" label="比较运算符">
          {{ getOperatorText(currentBusVerification.operator) }}
        </el-descriptions-item>
        <el-descriptions-item v-if="currentBusVerification.value !== undefined" label="比较值">
          {{ currentBusVerification.value }}
        </el-descriptions-item>
      </el-descriptions>
    </el-dialog>

    <!-- 执行对话框 -->
    <ExecutionDialog
      v-model="executeDialogVisible"
      :task="task"
      @execute="onExecuteTask"
    />
  </div>
</template>

<script>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, Delete, Clock, Loading, Select, Close, Refresh, VideoPlay, Edit, Check, Warning } from '@element-plus/icons-vue'
import PageHeader from '../../components/PageHeader.vue'
import ConnectionStatus from '../../components/ConnectionStatus.vue'
import ExecutionDialog from './ExecutionDialog.vue'
import { API_ENDPOINTS, getApiUrl, getTeachingTaskExecutionStatus } from '../../config/api'

export default {
  name: 'TeachingDetail',
  components: {
    PageHeader,
    ConnectionStatus,
    ExecutionDialog,
    ArrowLeft,
    Delete,
    Clock,
    Loading,
    Select,
    Close,
    Refresh,
    VideoPlay,
    Edit,
    Check,
    Warning
  },
  setup() {
    const router = useRouter()
    const route = useRoute()
    const loading = ref(true)
    const task = ref(null)

    // 编辑状态
    const isEditing = ref(false)
    const editForm = ref({
      name: '',
      description: ''
    })
    const saving = ref(false)

    // Execution status state
    const executionStatus = ref(null)
    const pollingTimer = ref(null)
    const pollError = ref(null)
    const pollFailureCount = ref(0)

    // 摄像头相关
    const connectionStatusRef = ref(null)
    const frameSrc = ref('')
    const currentBlobUrl = ref(null)

    // 屏幕 Bbox（使用百分比定位，参考 TeachingRecord.vue）
    const screenBbox = ref(null)

    // 计算 bbox 的实际显示样式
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

    // 对话框状态
    const executeDialogVisible = ref(false)
    const screenStateDialogVisible = ref(false)
    const busVerificationDialogVisible = ref(false)
    const currentScreenState = ref(null)
    const currentBusVerification = ref(null)

    // 加载任务详情
    const loadTask = async () => {
      loading.value = true
      try {
        const result = await fetch(
          getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + route.params.id,
          {
            method: 'GET',
            headers: { 'Content-Type': 'application/json' }
          }
        )
        const data = await result.json()

        if (data.success) {
          // 转换步骤格式：step_type -> type
          const convertedSteps = (data.steps || []).map(step => ({
            type: step.step_type,
            timestamp: step.timestamp,
            coordinates: step.coordinates,
            screenState: step.screen_state,
            busVerification: step.bus_verification
          }))

          task.value = {
            ...data,
            steps: convertedSteps
          }

          // Load execution status if available
          if (task.value.last_execution_task_id) {
            await loadExecutionStatus()
            // Start polling if task is still running
            if (executionStatus.value && ['pending', 'running'].includes(executionStatus.value.status)) {
              startPolling()
            }
          }
        } else {
          ElMessage.error(data.message || '加载任务详情失败')
          goBack()
        }
      } catch (error) {
        console.error('加载任务详情失败:', error)
        ElMessage.error('加载任务详情失败')
        goBack()
      } finally {
        loading.value = false
      }
    }

    // Load execution status
    const loadExecutionStatus = async () => {
      if (!task.value?.last_execution_task_id) {
        executionStatus.value = null
        return
      }

      try {
        const status = await getTeachingTaskExecutionStatus(task.value.id)
        executionStatus.value = status
        pollError.value = null
        pollFailureCount.value = 0
      } catch (error) {
        console.error('Failed to load execution status:', error)
        pollFailureCount.value++

        // Stop polling after 3 consecutive failures
        if (pollFailureCount.value >= 3) {
          stopPolling()
          pollError.value = 'Failed to fetch execution status. Please refresh the page.'
        }
      }
    }

    // Start polling execution status
    const startPolling = () => {
      if (pollingTimer.value) return  // Already polling

      // Initial load
      loadExecutionStatus()

      // Poll every 2 seconds
      pollingTimer.value = setInterval(() => {
        const status = executionStatus.value?.status
        if (status === 'completed' || status === 'failed') {
          stopPolling()  // Stop when finished
        } else {
          loadExecutionStatus()
        }
      }, 2000)
    }

    // Stop polling execution status
    const stopPolling = () => {
      if (pollingTimer.value) {
        clearInterval(pollingTimer.value)
        pollingTimer.value = null
      }
    }

    // Computed properties for polling and step status
    // Should we poll for status?
    const shouldPoll = computed(() => {
      return task.value?.last_execution_task_id &&
             ['pending', 'running'].includes(executionStatus.value?.status)
    })

    // Get status for a specific step
    const getStepStatus = (index) => {
      if (!executionStatus.value) return 'pending'

      const { current_loop, current_step, status, total_loops } = executionStatus.value
      const stepIndex = index + 1

      // Failed at this step
      if (status === 'failed' && stepIndex === current_step) return 'failed'

      // Completed - if task is completed, all steps are completed
      if (status === 'completed') {
        return 'completed'
      }

      // Cancelled - previous steps are completed, current and later are pending
      if (status === 'cancelled') {
        if (stepIndex < current_step) return 'completed'
        return 'pending'
      }

      // Currently running
      if (stepIndex === current_step && status === 'running') return 'running'

      // Previous steps in current loop (when running)
      if (status === 'running' && stepIndex < current_step) return 'completed'

      return 'pending'
    }

    // Get status tag type for Element Plus
    const getStatusTagType = (status) => {
      const types = {
        pending: 'info',
        running: 'warning',
        completed: 'success',
        cancelled: 'info',
        failed: 'danger'
      }
      return types[status] || 'info'
    }

    // Get status text in Chinese
    const getStatusText = (status) => {
      const texts = {
        pending: '等待中',
        running: '执行中',
        completed: '已完成',
        cancelled: '已取消',
        failed: '失败'
      }
      return texts[status] || status
    }

    // Calculate progress percentage
    const calculateProgress = () => {
      if (!executionStatus.value) return 0

      const { current_loop, total_loops, current_step, total_steps } = executionStatus.value

      if (total_loops === 0 || total_steps === 0) return 0

      // Calculate overall progress: (completed loops + current step progress) / total
      const loopProgress = (current_loop - 1) / total_loops
      const stepProgress = current_step / total_steps / total_loops

      return Math.round((loopProgress + stepProgress) * 100)
    }

    // Get progress bar status
    const getProgressStatus = (status) => {
      if (status === 'completed') return 'success'
      if (status === 'failed') return 'exception'
      if (status === 'cancelled') return 'exception'
      return null
    }

    // Get status icon component for step
    const getStepStatusIcon = (index) => {
      const status = getStepStatus(index)
      const icons = {
        pending: Clock,
        running: Loading,
        completed: Select,
        failed: Close
      }
      return icons[status] || Clock
    }

    // Get status CSS class for step
    const getStepStatusClass = (index) => {
      const status = getStepStatus(index)
      return `step-status-${status}`
    }

    // 删除步骤
    const deleteStep = async (index) => {
      try {
        await ElMessageBox.confirm(
          `确定要删除步骤 ${index + 1} 吗？`,
          '删除确认',
          {
            confirmButtonText: '确定',
            cancelButtonText: '取消',
            type: 'warning'
          }
        )

        const result = await fetch(
          getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + route.params.id + '/steps/' + index,
          {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
          }
        )
        const data = await result.json()

        if (data.success) {
          ElMessage.success('步骤删除成功')
          loadTask() // 重新加载任务详情
        } else {
          ElMessage.error(data.message || '删除步骤失败')
        }
      } catch (error) {
        if (error !== 'cancel') {
          console.error('删除步骤失败:', error)
          ElMessage.error('删除步骤失败')
        }
      }
    }

    // 开始编辑
    const startEdit = () => {
      editForm.value = {
        name: task.value.name,
        description: task.value.description || ''
      }
      isEditing.value = true
    }

    // 取消编辑
    const cancelEdit = () => {
      editForm.value = {
        name: '',
        description: ''
      }
      isEditing.value = false
    }

    // 保存编辑
    const saveEdit = async () => {
      if (!editForm.value.name.trim()) {
        ElMessage.warning('任务名称不能为空')
        return
      }

      saving.value = true
      try {
        const result = await fetch(
          getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + route.params.id,
          {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              name: editForm.value.name.trim(),
              description: editForm.value.description.trim()
            })
          }
        )
        const data = await result.json()

        if (data.success) {
          ElMessage.success('任务信息更新成功')
          // 更新本地任务数据
          task.value.name = editForm.value.name.trim()
          task.value.description = editForm.value.description.trim()
          isEditing.value = false
        } else {
          ElMessage.error(data.message || '更新任务失败')
        }
      } catch (error) {
        console.error('更新任务失败:', error)
        ElMessage.error('更新任务失败')
      } finally {
        saving.value = false
      }
    }

    // 删除任务
    const handleDeleteTask = async () => {
      try {
        await ElMessageBox.confirm(
          `确定要删除任务"${task.value.name}"吗？此操作不可恢复。`,
          '删除确认',
          {
            confirmButtonText: '确定',
            cancelButtonText: '取消',
            type: 'warning'
          }
        )

        const result = await fetch(
          getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + route.params.id,
          {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
          }
        )
        const data = await result.json()

        if (data.success) {
          ElMessage.success('任务删除成功')
          goBack()
        } else {
          ElMessage.error(data.message || '删除任务失败')
        }
      } catch (error) {
        if (error !== 'cancel') {
          console.error('删除任务失败:', error)
          ElMessage.error('删除任务失败')
        }
      }
    }

    // 执行任务
    const handleExecute = () => {
      if (task.value.total_steps === 0) {
        ElMessage.warning('该任务没有步骤，无法执行')
        return
      }
      executeDialogVisible.value = true
    }

    // 执行任务回调
    const onExecuteTask = async (config) => {
      const result = await fetch(
        getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + route.params.id + '/execute',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(config)
        }
      )
      const data = await result.json()

      if (data.success) {
        ElMessage.success('任务执行已启动')
        executeDialogVisible.value = false
        // Reload task to get execution task ID and start polling
        await loadTask()
        // Polling is started inside loadTask if status is pending/running
      } else {
        ElMessage.error(data.message || '启动任务失败')
      }
    }

    // 停止执行
    const handleStopExecution = async () => {
      try {
        await ElMessageBox.confirm(
          `确定要停止正在执行的任务吗？此操作将停止压力测试。`,
          '停止确认',
          {
            confirmButtonText: '确定停止',
            cancelButtonText: '取消',
            type: 'warning'
          }
        )

        const result = await fetch(
          `${getApiUrl(API_ENDPOINTS.PRESSURE_TEST_CANCEL)}/${executionStatus.value.task_id}`,
          { method: 'POST' }
        )
        const data = await result.json()

        if (data.success) {
          ElMessage.success('任务已停止')
          await loadExecutionStatus()
        } else {
          ElMessage.error(data.message || '停止任务失败')
        }
      } catch (error) {
        if (error !== 'cancel') {
          console.error('停止任务失败:', error)
          ElMessage.error('停止任务失败')
        }
      }
    }

    // 显示屏幕状态
    const showScreenState = (screenState) => {
      currentScreenState.value = screenState
      screenStateDialogVisible.value = true
    }

    // 显示总线验证配置
    const showBusVerification = (busVerification) => {
      currentBusVerification.value = busVerification
      busVerificationDialogVisible.value = true
    }

    // 获取运算符文本
    const getOperatorText = (operator) => {
      const map = {
        'gt': '大于 (>)',
        'eq': '等于 (=)',
        'lt': '小于 (<)',
        'gte': '大于等于 (>=)',
        'lte': '小于等于 (<=)'
      }
      return map[operator] || operator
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

    // 获取步骤类型文本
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

    // 格式化日期
    const formatDate = (dateStr) => {
      if (!dateStr) return '-'
      const date = new Date(dateStr)
      return date.toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      })
    }

    // 处理摄像头帧（小预览）
    const handleFrame = (base64Data) => {
      try {
        const byteCharacters = atob(base64Data)
        const byteNumbers = new Array(byteCharacters.length)
        for (let i = 0; i < byteCharacters.length; i++) {
          byteNumbers[i] = byteCharacters.charCodeAt(i)
        }
        const byteArray = new Uint8Array(byteNumbers)
        const blob = new Blob([byteArray], { type: 'image/jpeg' })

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

    // 加载屏幕 Bbox
    const loadScreenBbox = async () => {
      try {
        const result = await fetch(getApiUrl(API_ENDPOINTS.GET_SCREEN_BBOX))
        if (!result.ok) {
          throw new Error(`HTTP error! status: ${result.status}`)
        }
        const data = await result.json()
        if (data.success && data.bbox) {
          screenBbox.value = data.bbox
        }
      } catch (error) {
        console.error('获取屏幕Bbox失败:', error)
      }
    }

    // 返回列表
    const goBack = () => {
      router.push({ name: 'TeachingList' })
    }

    onMounted(() => {
      loadTask()
      loadScreenBbox()
    })

    onBeforeUnmount(() => {
      if (currentBlobUrl.value) {
        URL.revokeObjectURL(currentBlobUrl.value)
        currentBlobUrl.value = null
      }
      // Stop polling when component unmounts
      stopPolling()
    })

    return {
      loading,
      task,
      isEditing,
      editForm,
      saving,
      executionStatus,
      pollError,
      shouldPoll,
      connectionStatusRef,
      frameSrc,
      executeDialogVisible,
      screenStateDialogVisible,
      busVerificationDialogVisible,
      currentScreenState,
      currentBusVerification,
      deleteStep,
      handleDeleteTask,
      handleExecute,
      onExecuteTask,
      handleStopExecution,
      showScreenState,
      showBusVerification,
      handleFrame,
      handleMessage,
      getOperatorText,
      getStepTypeText,
      formatCoordinates,
      formatDate,
      goBack,
      getStepStatus,
      getStatusTagType,
      getStatusText,
      calculateProgress,
      getProgressStatus,
      getStepStatusIcon,
      getStepStatusClass,
      startEdit,
      cancelEdit,
      saveEdit,
      screenBbox,
      bboxStyle
    }
  }
}
</script>

<style scoped>
.teaching-detail-container {
  padding: 20px;
  height: 100vh;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}

.detail-layout {
  display: flex;
  gap: 20px;
  margin-top: 20px;
  flex: 1;
  min-height: 0;
}

.left-column {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.right-column {
  width: 450px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 15px;
  overflow-y: auto;
  padding-right: 5px;
}

.task-info-card,
.camera-preview-card,
.steps-detail-card,
.execution-progress-card {
  background: #ffffff;
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
  flex-shrink: 0;
}

/* 连接状态栏 */
.status-bar {
  flex-shrink: 0;
  padding: 8px 12px;
  background: #ffffff;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
}

.camera-preview-card {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.header-actions {
  display: flex;
  gap: 8px;
}

/* 摄像头预览卡片 */
.camera-preview-wrapper {
  position: relative;
  width: 100%;
  height: 100%;
  background: #000;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.camera-preview-image {
  position: relative;
  width: 100%;
  max-width: 960px;
  aspect-ratio: 4 / 3;
  flex-shrink: 0;
}

.camera-preview-image img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.no-video-preview {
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

.no-video {
  color: #64748b;
  font-size: 18px;
  text-align: center;
  padding: 40px;
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  border-radius: 8px;
  border: 2px dashed #cbd5e1;
}

.steps-list {
  max-height: 600px;
  overflow-y: auto;
}

.step-title {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding-right: 16px;
}

.step-status-icon {
  font-size: 18px;
  flex-shrink: 0;
}

.step-status-pending {
  color: #909399;
}

.step-status-running {
  color: #409EFF;
  animation: pulse 1.5s infinite;
}

.step-status-completed {
  color: #67C23A;
}

.step-status-failed {
  color: #F56C6C;
}

.step-running .el-collapse-item__header {
  background: linear-gradient(90deg, #ecf5ff 0%, #ffffff 100%);
  border-left: 3px solid #409EFF;
}

@keyframes pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.5;
  }
}

.step-coords {
  flex: 1;
  font-size: 13px;
  color: #909399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.step-detail-content {
  padding: 10px 0;
}

.step-detail-content pre {
  background-color: #f5f7fa;
  padding: 10px;
  border-radius: 4px;
  font-size: 12px;
  max-height: 200px;
  overflow-y: auto;
}

.json-preview {
  background-color: #f5f7fa;
  padding: 15px;
  border-radius: 4px;
  font-size: 12px;
  max-height: 400px;
  overflow-y: auto;
}

/* 响应式布局 */
@media (max-width: 1200px) {
  .detail-layout {
    flex-direction: column;
    height: auto;
  }

  .left-column,
  .right-column {
    width: 100%;
  }

  .right-column {
    overflow-y: visible;
  }
}

/* Execution Progress Card */
.execution-progress-card {
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
}

.execution-progress-card .card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.execution-progress-card .card-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}

.execution-progress-card .header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.execution-progress-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.progress-info {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.progress-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: #606266;
}

.progress-item .el-icon {
  font-size: 16px;
  color: #909399;
}

.error-message,
.poll-error {
  margin-top: 4px;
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
</style>
