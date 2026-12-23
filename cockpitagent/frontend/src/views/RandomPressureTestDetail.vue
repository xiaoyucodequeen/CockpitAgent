<template>
  <div class="random-pressure-test-detail-container">
    <PageHeader :title="task?.name || '加载中...'">
      <template #icon>
        <el-icon :size="24" color="#ffffff">
          <Operation />
        </el-icon>
      </template>
      <el-button @click="goBack">
        <el-icon><ArrowLeft /></el-icon>
        <span>返回</span>
      </el-button>
      <el-button
        v-if="task?.status === 'running' || task?.status === 'pending'"
        type="warning"
        @click="handleCancel"
      >
        <el-icon><VideoPause /></el-icon>
        <span>终止任务</span>
      </el-button>
      <el-button type="primary" @click="handleExecute" :disabled="hasRunningTask || task?.status === 'running'">
        <el-icon><VideoPlay /></el-icon>
        <span>执行任务</span>
      </el-button>
      <!-- 连接状态 -->
      <ConnectionStatus :emitFrame="false" />
    </PageHeader>

    <div v-if="loading" class="loading-container">
      <el-icon class="is-loading" :size="32"><Loading /></el-icon>
      <p>加载中...</p>
    </div>

    <div v-else-if="task" class="detail-content">
      <div class="content-layout">
        <!-- 左侧：任务配置和执行历史 -->
        <div class="left-sidebar">
          <!-- 任务配置信息 -->
          <el-card class="info-card" shadow="never">
            <template #header>
              <div class="card-header">
                <span>任务配置</span>
                <el-tag :type="getStatusTagType(task.status)">{{ getStatusText(task.status) }}</el-tag>
              </div>
            </template>
            <el-descriptions :column="1" border size="small">
              <el-descriptions-item label="任务名称">{{ task.name }}</el-descriptions-item>
              <el-descriptions-item label="测试模式">
                <el-tag :type="task.mode === 'duration' ? 'warning' : 'primary'" size="small">
                  {{ task.mode === 'duration' ? '时长模式' : '步数模式' }}
                </el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="测试参数">
                {{ task.mode === 'duration' ? `${task.duration}分钟` : `${task.steps}步` }}
              </el-descriptions-item>
              <el-descriptions-item label="黑屏检测间隔">
                {{ task.black_screen_check_interval }}{{ task.mode === 'duration' ? '分钟' : '步' }}
              </el-descriptions-item>
              <el-descriptions-item label="描述">
                {{ task.description || '-' }}
              </el-descriptions-item>
            </el-descriptions>
          </el-card>

          <!-- 执行历史 -->
          <el-card class="info-card" shadow="never">
            <template #header>
              <span>执行历史</span>
            </template>
            <el-descriptions :column="1" border size="small">
              <el-descriptions-item label="总执行次数">{{ task.total_executions }}</el-descriptions-item>
              <el-descriptions-item label="最后执行时间">
                {{ task.last_execution_at ? formatDate(task.last_execution_at) : '-' }}
              </el-descriptions-item>
              <el-descriptions-item label="创建时间">
                {{ formatDate(task.created_at) }}
              </el-descriptions-item>
            </el-descriptions>
          </el-card>

          <!-- 摄像头画面 -->
          <div class="camera-card">
            <CameraView />
          </div>
        </div>

        <!-- 右侧：执行步骤列表 -->
        <div class="right-content">
          <!-- 执行步骤列表 -->
          <el-card class="steps-card" shadow="never">
            <template #header>
              <div class="card-header">
                <span>执行步骤（最近一次）</span>
                <div class="header-actions">
                  <el-tag v-if="task.replay_status === 'running'" type="primary" size="small">
                    正在执行第 {{ task.replay_current_step + 1 }}/{{ task.replay_total_steps }} 步
                  </el-tag>
                  <el-tag v-if="task.last_execution_steps" type="info" size="small">
                    共 {{ actualStepCount }} 步
                  </el-tag>
                  <el-button
                    v-if="task.replay_status === 'running'"
                    type="warning"
                    size="small"
                    @click="handleCancelReplay"
                  >
                    <el-icon><VideoPause /></el-icon>
                    停止复现
                  </el-button>
                  <el-button
                    v-if="task.last_execution_steps && task.last_execution_steps.length > 0 && task.replay_status !== 'running'"
                    type="primary"
                    size="small"
                    @click="showReplayDialog = true"
                    :disabled="hasRunningTask || task?.status === 'running' || task?.status === 'pending'"
                  >
                    <el-icon><RefreshRight /></el-icon>
                    复现步骤
                  </el-button>
                </div>
              </div>
            </template>

            <div class="steps-table-wrapper">
              <el-table
                v-if="paginatedSteps.length > 0"
                :data="paginatedSteps"
                :row-class-name="getRowClassName"
                :cell-class-name="getCellClassName"
                stripe
              >
                <el-table-column label="#" width="80" align="center">
                  <template #default="scope">
                    <span v-if="task.replay_status === 'running' && (scope.$index + (currentPage - 1) * pageSize) === task.replay_current_step" class="executing-arrow">
                      ➜
                    </span>
                    <span v-else-if="currentPageStepIndexes[scope.$index]" class="row-index">
                      {{ currentPageStepIndexes[scope.$index] }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="操作类型" width="150">
                  <template #default="scope">
                    <el-tag :type="getStepTypeTag(scope.row.step_type)" size="small">
                      {{ getStepTypeText(scope.row.step_type) }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="坐标/结果" width="200">
                  <template #default="scope">
                    <span v-html="formatCoordinates(scope.row)"></span>
                  </template>
                </el-table-column>
                <el-table-column label="耗时" width="100">
                  <template #default="scope">
                    {{ scope.row.duration_ms ? `${scope.row.duration_ms}ms` : '-' }}
                  </template>
                </el-table-column>
                <el-table-column label="时间戳" width="150">
                  <template #default="scope">
                    {{ formatTimestamp(scope.row.timestamp) }}
                  </template>
                </el-table-column>
              </el-table>

              <el-empty v-else description="暂无执行步骤记录" />
            </div>

            <!-- 分页控件 -->
            <div class="steps-pagination">
              <el-pagination
                v-model:current-page="currentPage"
                v-model:page-size="pageSize"
                :page-sizes="[20, 50, 100, 200]"
                :total="totalSteps"
                layout="total, sizes, prev, pager, next, jumper"
                @size-change="handleSizeChange"
                @current-change="handlePageChange"
              />
            </div>
          </el-card>
        </div>
      </div>
    </div>

    <!-- 复现步骤对话框 -->
    <ReplayDialog
      v-model="showReplayDialog"
      :total-steps="task?.last_execution_steps?.length || 0"
      @replay="handleReplay"
    />
  </div>
</template>

<script>
import { ref, onMounted, onBeforeUnmount, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Operation,
  ArrowLeft,
  VideoPlay,
  VideoPause,
  Loading,
  RefreshRight
} from '@element-plus/icons-vue'
import PageHeader from '../components/PageHeader.vue'
import ReplayDialog from '../components/ReplayDialog.vue'
import ConnectionStatus from '../components/ConnectionStatus.vue'
import CameraView from './CameraView.vue'
import { API_ENDPOINTS, getApiUrl } from '../config/api'
import { useTaskExecutionSingleton } from '../composables/useTaskExecution'

export default {
  name: 'RandomPressureTestDetail',
  components: {
    PageHeader,
    ReplayDialog,
    ConnectionStatus,
    CameraView,
    Operation,
    ArrowLeft,
    VideoPlay,
    VideoPause,
    Loading,
    RefreshRight
  },
  setup() {
    const route = useRoute()
    const router = useRouter()
    const loading = ref(true)
    const task = ref(null)
    const showReplayDialog = ref(false)
    let pollingTimer = null

    // 分页状态
    const currentPage = ref(1)
    const pageSize = ref(50)

    const { hasRunningTask } = useTaskExecutionSingleton()

    // 加载任务详情
    const loadTaskDetail = async () => {
      // 只在首次加载时显示loading
      const isFirstLoad = !task.value
      if (isFirstLoad) loading.value = true

      try {
        const taskId = route.params.id
        const response = await fetch(getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_TASK_DETAIL}/${taskId}`))

        if (!response.ok) {
          throw new Error(`HTTP error! status: ${response.status}`)
        }

        const data = await response.json()
        task.value = data
      } catch (error) {
        console.error('加载任务详情失败:', error)
        ElMessage.error('加载任务详情失败')
      } finally {
        if (isFirstLoad) loading.value = false
      }
    }

    // 启动轮询
    const startPolling = () => {
      if (pollingTimer) {
        return
      }

      pollingTimer = setInterval(() => {
        if (task.value && (task.value.status === 'running' || task.value.status === 'pending' || task.value.replay_status === 'running')) {
          loadTaskDetail()
        } else {
          stopPolling()
        }
      }, 500) // 每0.5秒刷新一次，确保实时显示当前执行步骤
    }

    // 停止轮询
    const stopPolling = () => {
      if (pollingTimer) {
        clearInterval(pollingTimer)
        pollingTimer = null
      }
    }

    // 监听任务状态变化，自动开始/停止轮询
    watch(() => [task.value?.status, task.value?.replay_status], ([status, replayStatus]) => {
      if (status === 'running' || status === 'pending' || replayStatus === 'running') {
        startPolling()
      } else {
        stopPolling()
      }
    })

    // 返回列表
    const goBack = () => {
      router.push('/random-pressure-test')
    }

    // 执行任务
    const handleExecute = async () => {
      try {
        if (hasRunningTask.value) {
          ElMessage.warning('有任务正在执行中，请等待完成后再试')
          return
        }

        await ElMessageBox.confirm(
          `确认执行任务 "${task.value.name}" 吗？`,
          '执行确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_EXECUTE}/${task.value.task_id}/execute`),
          { method: 'POST' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '执行失败')
        }

        ElMessage.success('任务已开始执行')
        await loadTaskDetail()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '执行任务失败')
        }
      }
    }

    // 终止任务
    const handleCancel = async () => {
      try {
        await ElMessageBox.confirm(
          `确认终止任务 "${task.value.name}" 吗？`,
          '终止确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_CANCEL}/${task.value.task_id}`),
          { method: 'POST' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '终止失败')
        }

        ElMessage.success('任务已终止')
        await loadTaskDetail()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '终止任务失败')
        }
      }
    }

    // 复现步骤
    const handleReplay = async (params) => {
      try {
        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_REPLAY}/${task.value.task_id}/replay`),
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              from_step: params.fromStep,
              stop_on_error: params.stopOnError
            })
          }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '复现失败')
        }

        ElMessage.success('开始复现步骤')
        showReplayDialog.value = false
        // 立即刷新任务详情以获取最新的 replay_status
        await loadTaskDetail()
        // 手动启动轮询（如果还没启动）
        if (!pollingTimer) {
          startPolling()
        }
      } catch (error) {
        ElMessage.error(error.message || '复现步骤失败')
      }
    }

    // 停止复现
    const handleCancelReplay = async () => {
      try {
        await ElMessageBox.confirm(
          `确认停止复现步骤吗？`,
          '停止确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_CANCEL_REPLAY}/${task.value.task_id}/cancel-replay`),
          { method: 'POST' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '停止复现失败')
        }

        ElMessage.success('复现已停止')
        await loadTaskDetail()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '停止复现失败')
        }
      }
    }

    // 获取状态标签类型
    const getStatusTagType = (status) => {
      const typeMap = {
        saved: 'info',
        pending: 'warning',
        running: 'primary',
        completed: 'success',
        failed: 'danger',
        cancelled: 'info'
      }
      return typeMap[status] || 'info'
    }

    // 获取状态文本
    const getStatusText = (status) => {
      const textMap = {
        saved: '已保存',
        pending: '等待中',
        running: '运行中',
        completed: '已完成',
        failed: '失败',
        cancelled: '已取消'
      }
      return textMap[status] || status
    }

    // 获取步骤类型标签
    const getStepTypeTag = (type) => {
      const tagMap = {
        CLICK: 'success',
        DOUBLE_CLICK: 'warning',
        SWIPE: 'primary',
        BLACK_SCREEN_CHECK: 'info'
      }
      return tagMap[type] || 'info'
    }

    // 获取步骤类型显示文本
    const getStepTypeText = (type) => {
      const textMap = {
        CLICK: '点击',
        DOUBLE_CLICK: '双击',
        SWIPE: '滑动',
        BLACK_SCREEN_CHECK: '黑屏检测'
      }
      return textMap[type] || type?.toLowerCase() || '-'
    }

    // 格式化坐标
    const formatCoordinates = (step) => {
      if (step.step_type === 'BLACK_SCREEN_CHECK') {
        const resultText = step.result === 'normal' ? '正常' : '异常'
        const resultClass = step.result === 'normal' ? 'screen-normal' : 'screen-abnormal'
        return `<span class="${resultClass}">${resultText}</span>`
      } else if (step.step_type === 'SWIPE') {
        const coords = step.coordinates || {}
        return `(${coords.x1}, ${coords.y1}) → (${coords.x2}, ${coords.y2})`
      } else {
        const coords = step.coordinates || {}
        return `(${coords.x}, ${coords.y})`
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
        minute: '2-digit',
        second: '2-digit'
      })
    }

    // 格式化时间戳
    const formatTimestamp = (timestamp) => {
      if (!timestamp) return '-'
      const date = new Date(timestamp)
      return date.toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        fractionalSecondDigits: 3
      })
    }

    // 获取表格行的类名（用于高亮当前执行步骤）
    const getRowClassName = ({ rowIndex }) => {
      if (task.value?.replay_status === 'running' && rowIndex === task.value?.replay_current_step) {
        return 'current-executing-row'
      }
      return ''
    }

    // 获取单元格的类名（用于给执行行的单元格添加边框）
    const getCellClassName = ({ rowIndex, row }) => {
      if (task.value?.replay_status === 'running' && rowIndex === task.value?.replay_current_step) {
        return 'executing-cell'
      }
      // 黑屏检测异常显示红色
      if (row.step_type === 'BLACK_SCREEN_CHECK' && row.result === 'abnormal') {
        return 'black-screen-abnormal'
      }
      return ''
    }

    // 分页后的步骤数据
    const paginatedSteps = computed(() => {
      if (!task.value?.last_execution_steps || task.value.last_execution_steps.length === 0) {
        return []
      }
      const start = (currentPage.value - 1) * pageSize.value
      const end = start + pageSize.value
      return task.value.last_execution_steps.slice(start, end)
    })

    // 总步数（所有步骤，包括黑屏检测）
    const totalSteps = computed(() => {
      return task.value?.last_execution_steps?.length || 0
    })

    // 实际操作步数（不包括黑屏检测）
    const actualStepCount = computed(() => {
      const steps = task.value?.last_execution_steps || []
      return steps.filter(step => step.step_type !== 'BLACK_SCREEN_CHECK').length
    })

    // 预计算所有步骤的序号（跳过黑屏检测）
    const stepIndexMap = computed(() => {
      const map = []
      let count = 0
      const steps = task.value?.last_execution_steps || []
      for (let i = 0; i < steps.length; i++) {
        const step = steps[i]
        if (step.step_type !== 'BLACK_SCREEN_CHECK') {
          count++
        }
        map[i] = step.step_type === 'BLACK_SCREEN_CHECK' ? null : count
      }
      return map
    })

    // 获取当前页的步骤序号
    const currentPageStepIndexes = computed(() => {
      const start = (currentPage.value - 1) * pageSize.value
      const end = start + pageSize.value
      return stepIndexMap.value.slice(start, end)
    })

    // 页码改变处理
    const handlePageChange = (page) => {
      currentPage.value = page
    }

    // 每页数量改变处理
    const handleSizeChange = (size) => {
      pageSize.value = size
      currentPage.value = 1
    }

    // 自动跳转到包含指定步骤的页面
    const jumpToStepPage = (stepIndex) => {
      const targetPage = Math.floor(stepIndex / pageSize.value) + 1
      if (currentPage.value !== targetPage) {
        currentPage.value = targetPage
      }
    }

    // 监听 replay_current_step 变化，自动跳转页面
    watch(() => task.value?.replay_current_step, (newStep) => {
      if (newStep !== undefined && task.value?.replay_status === 'running') {
        jumpToStepPage(newStep)
      }
    })

    onMounted(() => {
      loadTaskDetail()
    })

    onBeforeUnmount(() => {
      stopPolling()
    })

    return {
      loading,
      task,
      showReplayDialog,
      hasRunningTask,
      currentPage,
      pageSize,
      paginatedSteps,
      totalSteps,
      actualStepCount,
      currentPageStepIndexes,
      goBack,
      handleExecute,
      handleCancel,
      handleReplay,
      handleCancelReplay,
      handlePageChange,
      handleSizeChange,
      getStatusTagType,
      getStatusText,
      getStepTypeTag,
      getStepTypeText,
      formatCoordinates,
      formatDate,
      formatTimestamp,
      getRowClassName,
      getCellClassName
    }
  }
}
</script>

<style scoped>
.random-pressure-test-detail-container {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}

/* 摄像头卡片 */
.camera-card {
  flex-shrink: 0;
  background-color: var(--card-bg);
  border-radius: var(--radius-lg);
  overflow: hidden;
  border: 1px solid var(--border-color);
}

.camera-card :deep(.camera-container) {
  background: #000;
}

.camera-card :deep(.camera-content) {
  height: 100%;
}

.camera-card :deep(.camera-image) {
  width: 100%;
  height: auto;
  display: block;
}

/* 隐藏调试模式下的 UI 元素 */
.camera-card :deep(.bbox-overlay) {
  display: none !important;
}

.camera-card :deep(.pixel-tooltip) {
  display: none !important;
}

.camera-card :deep(.camera-controls) {
  display: none !important;
}

.loading-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--text-secondary);
}

.detail-content {
  flex: 1;
  overflow: hidden;
  padding: var(--spacing-lg);
  display: flex;
  flex-direction: column;
}

.content-layout {
  display: flex;
  gap: var(--spacing-lg);
  height: 100%;
  overflow: hidden;
}

.left-sidebar {
  width: 400px;
  min-width: 400px;
  display: flex;
  flex-direction: column;
  gap: var(--spacing-lg);
  overflow-y: auto;
}

.right-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.info-card,
.steps-card {
  background-color: var(--card-bg);
}

.info-card {
  flex-shrink: 0;
}

.steps-card {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.steps-card :deep(.el-card__body) {
  flex: 1;
  overflow: hidden;
  padding: 0;
  display: flex;
  flex-direction: column;
}

/* 分页控件样式 */
.steps-pagination {
  flex-shrink: 0;
  padding: var(--spacing-md);
  border-top: 1px solid var(--border-color);
  display: flex;
  justify-content: center;
  background: var(--card-bg);
}

.steps-table-wrapper {
  flex: 1;
  overflow: hidden;
  padding: var(--spacing-md);
  display: flex;
  flex-direction: column;
}

.steps-table-wrapper :deep(.el-table) {
  flex: 1;
  border: none;
}

.steps-table-wrapper :deep(.el-table td.el-table__cell),
.steps-table-wrapper :deep(.el-table th.el-table__cell) {
  border: none;
}

.steps-table-wrapper :deep(.el-table--border::after),
.steps-table-wrapper :deep(.el-table--group::after),
.steps-table-wrapper :deep(.el-table::before) {
  display: none;
}

.steps-table-wrapper :deep(.el-table__inner-wrapper) {
  border: none;
}

.steps-table-wrapper :deep(.el-table__body-wrapper) {
  flex: 1;
  overflow-y: auto;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.header-actions {
  display: flex;
  gap: var(--spacing-sm);
  align-items: center;
}

/* 当前执行步骤的高亮样式 */
:deep(.current-executing-row) {
  background-color: #e6f7ff !important;
}

:deep(.current-executing-row.el-table__row--striped) {
  background-color: #e6f7ff !important;
}

:deep(.current-executing-row:hover) {
  background-color: #bae7ff !important;
}

/* 当前执行行的边框 */
:deep(.current-executing-row td.el-table__cell) {
  border-top: 3px solid #409EFF !important;
  border-bottom: 3px solid #409EFF !important;
}

:deep(.current-executing-row td.el-table__cell:first-child) {
  border-left: 3px solid #409EFF !important;
}

:deep(.current-executing-row td.el-table__cell:last-child) {
  border-right: 3px solid #409EFF !important;
}

/* 黑屏检测异常行样式 */
:deep(.black-screen-abnormal) {
  background-color: #fef0f0 !important;
  color: #f56c6c !important;
}

:deep(.black-screen-abnormal:hover) {
  background-color: #fde2e2 !important;
}

/* 黑屏检测结果文字样式 */
.screen-normal {
  color: #67c23a;
  font-weight: 500;
}

.screen-abnormal {
  color: #f56c6c;
  font-weight: 600;
}

/* 当前执行行的箭头样式 */
.executing-arrow {
  display: inline-block;
  font-size: 20px;
  color: #409EFF;
  animation: pulse 1s ease-in-out infinite;
  font-weight: bold;
}

.row-index {
  color: var(--text-secondary);
}

/* 箭头脉冲动画 */
@keyframes pulse {
  0%, 100% {
    opacity: 1;
    transform: translateX(0);
  }
  50% {
    opacity: 0.6;
    transform: translateX(3px);
  }
}
</style>
