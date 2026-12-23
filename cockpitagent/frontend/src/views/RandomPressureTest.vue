<template>
  <div class="random-pressure-test-container">
    <PageHeader title="随机压力测试">
      <template #icon>
        <el-icon :size="24" color="#ffffff">
          <Operation />
        </el-icon>
      </template>
      <el-button type="primary" @click="showCreateDialog = true">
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
    <div class="task-list">
      <el-table :data="tasks" style="width: 100%" stripe v-loading="loading">
        <el-table-column prop="name" label="任务名称" min-width="200" show-overflow-tooltip />
        <el-table-column label="模式" width="100">
          <template #default="scope">
            <el-tag :type="scope.row.mode === 'duration' ? 'warning' : 'primary'" size="small">
              {{ scope.row.mode === 'duration' ? '时长模式' : '步数模式' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="参数" width="150">
          <template #default="scope">
            {{ scope.row.mode === 'duration' ? `${scope.row.duration}分钟` : `${scope.row.steps}步` }}
          </template>
        </el-table-column>
        <el-table-column label="总步骤数" width="100" align="center">
          <template #default="scope">
            <el-tag type="info" size="small">{{ scope.row.current_steps || 0 }} 步</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="黑屏间隔" width="100">
          <template #default="scope">
            {{ scope.row.black_screen_check_interval }}{{ scope.row.mode === 'duration' ? '分钟' : '步' }}
          </template>
        </el-table-column>
        <el-table-column label="执行次数" width="80" align="center">
          <template #default="scope">
            <el-tag type="info" size="small">{{ scope.row.total_executions }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="scope">
            <el-tag :type="getStatusTagType(scope.row.status)" size="small">
              {{ getStatusText(scope.row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最后执行时间" width="180">
          <template #default="scope">
            {{ scope.row.last_execution_at ? formatDate(scope.row.last_execution_at) : '-' }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="320" fixed="right">
          <template #default="scope">
            <el-button type="info" size="small" @click="handleView(scope.row)">查看</el-button>
            <el-button
              type="success"
              size="small"
              @click="handleExecute(scope.row)"
              :disabled="hasRunningTask || scope.row.status === 'running'"
            >
              执行
            </el-button>
            <el-button
              v-if="scope.row.status === 'running' || scope.row.status === 'pending'"
              type="warning"
              size="small"
              @click="handleCancel(scope.row)"
            >
              终止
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

    <!-- 创建任务对话框 -->
    <CreateTaskDialog
      v-model="showCreateDialog"
      @created="onTaskCreated"
      @execute="onTaskExecute"
    />
  </div>
</template>

<script>
import { ref, onMounted, onBeforeUnmount, computed, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Operation, Plus, Search } from '@element-plus/icons-vue'
import PageHeader from '../components/PageHeader.vue'
import CreateTaskDialog from '../components/CreateTaskDialog.vue'
import { API_ENDPOINTS, getApiUrl } from '../config/api'
import { useTaskExecutionSingleton } from '../composables/useTaskExecution'

export default {
  name: 'RandomPressureTest',
  components: {
    PageHeader,
    CreateTaskDialog,
    Operation,
    Plus,
    Search
  },
  setup() {
    const router = useRouter()
    const loading = ref(false)
    const tasks = ref([])
    const searchKeyword = ref('')
    const showCreateDialog = ref(false)
    const pagination = ref({
      page: 1,
      page_size: 20,
      total: 0
    })
    let pollingTimer = null

    // 全局任务执行状态
    const { hasRunningTask } = useTaskExecutionSingleton()

    // 检查是否有任务在运行（用于列表页轮询）
    const hasRunningTaskInList = computed(() => {
      return tasks.value.some(task => task.status === 'running' || task.status === 'pending')
    })

    // 启动轮询
    const startPolling = () => {
      if (pollingTimer) {
        return
      }

      pollingTimer = setInterval(() => {
        if (hasRunningTaskInList.value) {
          loadTasks(false) // 轮询时不显示 loading 遮罩层
        } else {
          stopPolling()
        }
      }, 2000) // 每2秒刷新一次
    }

    // 停止轮询
    const stopPolling = () => {
      if (pollingTimer) {
        clearInterval(pollingTimer)
        pollingTimer = null
      }
    }

    // 监听任务状态变化，自动开始/停止轮询
    watch(hasRunningTaskInList, (isRunning) => {
      if (isRunning) {
        startPolling()
      } else {
        stopPolling()
      }
    }, { immediate: true })

    // 加载任务列表
    const loadTasks = async (showLoading = true) => {
      if (showLoading) {
        loading.value = true
      }
      try {
        const params = new URLSearchParams({
          page: pagination.value.page.toString(),
          page_size: pagination.value.page_size.toString()
        })
        if (searchKeyword.value) {
          params.append('search', searchKeyword.value)
        }

        const response = await fetch(getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_TASKS}?${params}`))
        if (!response.ok) {
          throw new Error(`HTTP error! status: ${response.status}`)
        }

        const data = await response.json()
        tasks.value = data.tasks || []
        pagination.value.total = data.total || 0
      } catch (error) {
        console.error('加载任务列表失败:', error)
        ElMessage.error('加载任务列表失败')
      } finally {
        if (showLoading) {
          loading.value = false
        }
      }
    }

    // 查看任务详情
    const handleView = (task) => {
      router.push(`/random-pressure-test/${task.task_id}`)
    }

    // 执行任务
    const handleExecute = async (task) => {
      try {
        if (hasRunningTask.value) {
          ElMessage.warning('有任务正在执行中，请等待完成后再试')
          return
        }

        await ElMessageBox.confirm(
          `确认执行任务 "${task.name}" 吗？`,
          '执行确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_EXECUTE}/${task.task_id}/execute`),
          { method: 'POST' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '执行失败')
        }

        ElMessage.success('任务已开始执行')
        await loadTasks()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '执行任务失败')
        }
      }
    }

    // 终止任务
    const handleCancel = async (task) => {
      try {
        await ElMessageBox.confirm(
          `确认终止任务 "${task.name}" 吗？`,
          '终止确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_CANCEL}/${task.task_id}`),
          { method: 'POST' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '终止失败')
        }

        ElMessage.success('任务已终止')
        await loadTasks()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '终止任务失败')
        }
      }
    }

    // 删除任务
    const handleDelete = async (task) => {
      try {
        if (task.status === 'running') {
          ElMessage.warning('无法删除正在运行的任务')
          return
        }

        await ElMessageBox.confirm(
          `确认删除任务 "${task.name}" 吗？此操作不可恢复！`,
          '删除确认',
          { type: 'warning' }
        )

        const response = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_TASK_DETAIL}/${task.task_id}`),
          { method: 'DELETE' }
        )

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '删除失败')
        }

        ElMessage.success('任务已删除')
        await loadTasks()
      } catch (error) {
        if (error !== 'cancel') {
          ElMessage.error(error.message || '删除任务失败')
        }
      }
    }

    // 任务创建后的回调
    const onTaskCreated = () => {
      ElMessage.success('任务创建成功')
      loadTasks()
    }

    // 任务创建后直接执行
    const onTaskExecute = async () => {
      await loadTasks()
      ElMessage.success('任务已开始执行')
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
    })

    onBeforeUnmount(() => {
      stopPolling()
    })

    return {
      loading,
      tasks,
      searchKeyword,
      showCreateDialog,
      pagination,
      hasRunningTask,
      loadTasks,
      handleView,
      handleExecute,
      handleCancel,
      handleDelete,
      onTaskCreated,
      onTaskExecute,
      getStatusTagType,
      getStatusText,
      formatDate
    }
  }
}
</script>

<style scoped>
.random-pressure-test-container {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}

.filter-bar {
  display: flex;
  gap: var(--spacing-md);
  padding: var(--spacing-lg);
  background-color: var(--card-bg);
  border-radius: var(--radius-md);
  margin-bottom: var(--spacing-lg);
}

.task-list {
  flex: 1;
  overflow-y: auto;
  background-color: var(--card-bg);
  border-radius: var(--radius-md);
  padding: var(--spacing-lg);
}

.pagination-container {
  display: flex;
  justify-content: center;
  padding: var(--spacing-lg) 0;
}
</style>
