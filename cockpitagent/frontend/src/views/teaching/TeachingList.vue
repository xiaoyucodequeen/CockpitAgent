<template>
  <div class="teaching-list-container">
    <PageHeader title="示教压力测试">
      <template #icon>
        <el-icon :size="24" color="#ffffff">
          <Management />
        </el-icon>
      </template>
      <el-button type="primary" @click="goToRecord">
        <el-icon><Plus /></el-icon>
        <span>新建任务</span>
      </el-button>
    </PageHeader>

    <!-- 筛选区域 -->
    <div class="filter-bar">
      <el-input
        v-model="searchKeyword"
        placeholder="搜索任务名称"
        style="width: 250px"
        clearable
        @clear="loadTasks"
        @keyup.enter="loadTasks"
      >
        <template #prefix>
          <el-icon><Search /></el-icon>
        </template>
      </el-input>
      <el-button type="primary" @click="loadTasks">搜索</el-button>
    </div>

    <!-- 任务列表 -->
    <div class="teaching-list">
      <el-table :data="tasks" style="width: 100%" stripe v-loading="loading">
        <el-table-column prop="name" label="任务名称" min-width="200" show-overflow-tooltip />
        <el-table-column prop="description" label="描述" min-width="250" show-overflow-tooltip />
        <el-table-column label="步骤数" width="80" align="center">
          <template #default="scope">
            <el-tag>{{ scope.row.total_steps }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="执行状态" width="200">
          <template #default="scope">
            <div v-if="getTaskExecutionStatus(scope.row.id)" class="execution-status-cell">
              <el-tag :type="getStatusTagType(getTaskExecutionStatus(scope.row.id)?.status)" size="small">
                {{ getStatusText(getTaskExecutionStatus(scope.row.id)?.status) }}
              </el-tag>
              <el-progress
                v-if="getTaskExecutionStatus(scope.row.id)?.status === 'running'"
                :percentage="calculateProgress(getTaskExecutionStatus(scope.row.id))"
                :stroke-width="4"
                :show-text="false"
                style="margin-top: 4px;"
              />
              <div v-if="getTaskExecutionStatus(scope.row.id)?.status === 'running'" class="progress-text">
                {{ getTaskExecutionStatus(scope.row.id).current_loop }}/{{ getTaskExecutionStatus(scope.row.id).total_loops }} 轮,
                {{ getTaskExecutionStatus(scope.row.id).current_step }}/{{ getTaskExecutionStatus(scope.row.id).total_steps }} 步
              </div>
            </div>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="180">
          <template #default="scope">
            {{ formatDate(scope.row.created_at) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="scope">
            <el-button type="info" size="small" @click="handleView(scope.row)">查看</el-button>
            <el-button
              type="success"
              size="small"
              @click="handleExecute(scope.row)"
              :disabled="hasRunningTask || getTaskExecutionStatus(scope.row.id)?.status === 'running'"
            >
              执行
            </el-button>
            <el-button type="danger" size="small" @click="handleDelete(scope.row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 分页 -->
    <div class="pagination-container">
      <el-pagination
        v-model:current-page="pagination.page"
        v-model:page-size="pagination.page_size"
        :page-sizes="[10, 20, 50, 100]"
        :total="pagination.total"
        layout="total, sizes, prev, pager, next, jumper"
        @size-change="loadTasks"
        @current-change="loadTasks"
      />
    </div>

    <!-- 执行对话框 -->
    <ExecutionDialog
      v-model="executeDialogVisible"
      :task="currentTask"
      @execute="onExecuteTask"
    />
  </div>
</template>

<script>
import { ref, onMounted, onBeforeUnmount, computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Management, Plus, Search } from '@element-plus/icons-vue'
import PageHeader from '../../components/PageHeader.vue'
import ExecutionDialog from './ExecutionDialog.vue'
import { API_ENDPOINTS, getApiUrl, getTeachingTaskExecutionStatus } from '../../config/api'

export default {
  name: 'TeachingList',
  components: {
    PageHeader,
    ExecutionDialog,
    Management,
    Plus,
    Search
  },
  setup() {
    const router = useRouter()
    const loading = ref(false)
    const tasks = ref([])
    const searchKeyword = ref('')
    const pagination = ref({
      page: 1,
      page_size: 20,
      total: 0
    })

    // 对话框状态
    const executeDialogVisible = ref(false)
    const currentTask = ref(null)

    // 执行状态管理
    const executionStatuses = ref({})
    const pollingTimer = ref(null)

    // 判断是否有任务正在执行
    const hasRunningTask = computed(() => {
      return Object.values(executionStatuses.value).some(
        status => status && ['pending', 'running'].includes(status.status)
      )
    })

    // 获取任务的执行状态
    const getTaskExecutionStatus = (taskId) => {
      return executionStatuses.value[taskId]
    }

    // 获取状态标签类型
    const getStatusTagType = (status) => {
      const types = {
        pending: 'info',
        running: 'primary',
        completed: 'success',
        failed: 'danger'
      }
      return types[status] || 'info'
    }

    // 获取状态文本
    const getStatusText = (status) => {
      const texts = {
        pending: '等待中',
        running: '执行中',
        completed: '已完成',
        failed: '失败'
      }
      return texts[status] || status
    }

    // 计算进度百分比
    const calculateProgress = (status) => {
      if (!status || status.total_loops === 0) return 0
      const totalSteps = status.total_loops * status.total_steps
      const currentStep = (status.current_loop - 1) * status.total_steps + status.current_step
      return Math.floor((currentStep / totalSteps) * 100)
    }

    // 加载所有任务的执行状态
    const loadExecutionStatuses = async () => {
      for (const task of tasks.value) {
        if (task.last_execution_task_id) {
          try {
            const status = await getTeachingTaskExecutionStatus(task.id)
            executionStatuses.value[task.id] = status
          } catch (error) {
            console.error(`Failed to load execution status for task ${task.id}:`, error)
          }
        }
      }
    }

    // 启动轮询
    const startPolling = () => {
      if (pollingTimer.value) return

      // 立即加载一次
      loadExecutionStatuses()

      pollingTimer.value = setInterval(() => {
        loadExecutionStatuses()
      }, 2000) // 每2秒轮询一次
    }

    // 停止轮询
    const stopPolling = () => {
      if (pollingTimer.value) {
        clearInterval(pollingTimer.value)
        pollingTimer.value = null
      }
    }

    // 加载任务列表
    const loadTasks = async () => {
      loading.value = true
      try {
        const params = {
          page: pagination.value.page,
          page_size: pagination.value.page_size
        }
        if (searchKeyword.value) {
          params.search = searchKeyword.value
        }

        const response = await fetch(getApiUrl(API_ENDPOINTS.TEACHING_TASKS), {
          method: 'GET',
          headers: { 'Content-Type': 'application/json' },
          params  // URLSearchParams will handle this
        })

        // Build query string manually
        const queryString = new URLSearchParams(params).toString()
        const url = getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '?' + queryString

        const result = await fetch(url, {
          method: 'GET',
          headers: { 'Content-Type': 'application/json' }
        })
        const data = await result.json()

        if (data.success) {
          tasks.value = data.data
          pagination.value.total = data.total
          // 加载完任务列表后，加载执行状态
          loadExecutionStatuses()
        } else {
          ElMessage.error(data.message || '加载任务列表失败')
        }
      } catch (error) {
        console.error('加载任务列表失败:', error)
        ElMessage.error('加载任务列表失败')
      } finally {
        loading.value = false
      }
    }

    // 查看任务
    const handleView = (task) => {
      router.push({ name: 'TeachingDetail', params: { id: task.id } })
    }

    // 执行任务
    const handleExecute = (task) => {
      if (task.total_steps === 0) {
        ElMessage.warning('该任务没有步骤，无法执行')
        return
      }
      currentTask.value = task
      executeDialogVisible.value = true
    }

    // 删除任务
    const handleDelete = async (task) => {
      try {
        await ElMessageBox.confirm(
          `确定要删除任务"${task.name}"吗？`,
          '删除确认',
          {
            confirmButtonText: '确定',
            cancelButtonText: '取消',
            type: 'warning'
          }
        )

        const url = getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + task.id
        const result = await fetch(url, {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' }
        })
        const data = await result.json()

        if (data.success) {
          ElMessage.success('任务删除成功')
          loadTasks()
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

    // 跳转到录制页面
    const goToRecord = () => {
      router.push({ name: 'TeachingRecord' })
    }

    // 执行任务回调
    const onExecuteTask = async (config) => {
      const url = getApiUrl(API_ENDPOINTS.TEACHING_TASKS) + '/' + currentTask.value.id + '/execute'
      const result = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config)
      })
      const data = await result.json()

      if (data.success) {
        ElMessage.success('任务已开始执行')
        executeDialogVisible.value = false
        // 跳转到任务详情页面查看执行进度
        router.push({ name: 'TeachingDetail', params: { id: currentTask.value.id } })
      } else {
        ElMessage.error(data.message || '启动测试失败')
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

    onMounted(() => {
      loadTasks()
      startPolling()
    })

    onBeforeUnmount(() => {
      stopPolling()
    })

    return {
      loading,
      tasks,
      searchKeyword,
      pagination,
      executeDialogVisible,
      currentTask,
      executionStatuses,
      hasRunningTask,
      getTaskExecutionStatus,
      getStatusTagType,
      getStatusText,
      calculateProgress,
      loadTasks,
      handleView,
      handleExecute,
      handleDelete,
      goToRecord,
      onExecuteTask,
      formatDate
    }
  }
}
</script>

<style scoped>
.teaching-list-container {
  padding: 20px;
}

.filter-bar {
  display: flex;
  gap: 10px;
  margin-bottom: 20px;
  align-items: center;
}

.teaching-list {
  margin-bottom: 20px;
}

.pagination-container {
  display: flex;
  justify-content: center;
  padding: 20px 0;
}

.execution-status-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.progress-text {
  font-size: 12px;
  color: #909399;
}

.text-muted {
  color: #909399;
}
</style>
