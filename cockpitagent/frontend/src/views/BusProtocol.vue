<template>
  <div class="bus-protocol-container">
    <PageHeader title="总线协议" :icon="Connection">
      <el-button v-if="debugMode" type="primary" @click="handleImport">
        <el-icon><Download /></el-icon>
        <span>从cheryET.json导入</span>
      </el-button>
    </PageHeader>
    
    <el-tabs v-model="activeTab" class="bus-protocol-tabs">
      <!-- 消息标签页 -->
      <el-tab-pane label="消息" name="messages">
        <div class="tab-content">
          <div class="table-header">
            <el-button type="primary" @click="handleAddMessage">
              <span class="btn-icon">➕</span>
              <span class="btn-text">添加消息</span>
            </el-button>
          </div>
          <el-table :data="messages" style="width: 100%" stripe>
            <el-table-column prop="id" label="ID" width="100" />
            <el-table-column prop="name" label="消息名称" width="200" />
            <el-table-column prop="is_extended_frame" label="扩展帧" width="100">
              <template #default="scope">
                <el-tag :type="scope.row.is_extended_frame ? 'success' : 'info'" size="small">
                  {{ scope.row.is_extended_frame ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="is_fd" label="FD帧" width="100">
              <template #default="scope">
                <el-tag :type="scope.row.is_fd ? 'success' : 'info'" size="small">
                  {{ scope.row.is_fd ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="description" label="描述" show-overflow-tooltip />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="scope">
                <el-button type="primary" size="small" @click="handleEditMessage(scope.row)">编辑</el-button>
                <el-button type="danger" size="small" @click="handleDeleteMessage(scope.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="pagination-container">
            <el-pagination
              v-model:current-page="messagePage"
              v-model:page-size="messagePageSize"
              :page-sizes="[10, 20, 50, 100]"
              :total="messageTotal"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="handleMessageSizeChange"
              @current-change="handleMessagePageChange"
            />
          </div>
        </div>
      </el-tab-pane>
      
      <!-- 信号标签页 -->
      <el-tab-pane label="信号" name="signals">
        <div class="tab-content">
          <div class="table-header">
            <el-button type="primary" @click="handleAddSignal">
              <span class="btn-icon">➕</span>
              <span class="btn-text">添加信号</span>
            </el-button>
            <el-select
              v-model="selectedMessageId"
              placeholder="筛选消息"
              clearable
              style="width: 200px; margin-left: 12px"
              @change="handleMessageFilterChange"
            >
              <el-option
                v-for="message in messages"
                :key="message.id"
                :label="`${message.id} - ${message.name}`"
                :value="message.id"
              />
            </el-select>
          </div>
          <el-table :data="signals" style="width: 100%" stripe>
            <el-table-column prop="id" label="ID" width="80" />
            <el-table-column prop="message_id" label="消息ID" width="100" />
            <el-table-column prop="name" label="信号名称" width="200" />
            <el-table-column prop="start_bit" label="起始位" width="100" />
            <el-table-column prop="bit_length" label="位长度" width="100" />
            <el-table-column prop="offset" label="偏移量" width="100" />
            <el-table-column prop="factor" label="因子" width="100" />
            <el-table-column prop="is_big_endian" label="大端序" width="100">
              <template #default="scope">
                <el-tag :type="scope.row.is_big_endian ? 'success' : 'info'" size="small">
                  {{ scope.row.is_big_endian ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="is_float" label="浮点数" width="100">
              <template #default="scope">
                <el-tag :type="scope.row.is_float ? 'success' : 'info'" size="small">
                  {{ scope.row.is_float ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="is_signed" label="有符号" width="100">
              <template #default="scope">
                <el-tag :type="scope.row.is_signed ? 'success' : 'info'" size="small">
                  {{ scope.row.is_signed ? '是' : '否' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="description" label="描述" show-overflow-tooltip />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="scope">
                <el-button type="primary" size="small" @click="handleEditSignal(scope.row)">编辑</el-button>
                <el-button type="danger" size="small" @click="handleDeleteSignal(scope.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="pagination-container">
            <el-pagination
              v-model:current-page="signalPage"
              v-model:page-size="signalPageSize"
              :page-sizes="[10, 20, 50, 100]"
              :total="signalTotal"
              layout="total, sizes, prev, pager, next, jumper"
              @size-change="handleSignalSizeChange"
              @current-change="handleSignalPageChange"
            />
          </div>
        </div>
      </el-tab-pane>
    </el-tabs>
    
    <!-- 消息编辑对话框 -->
    <el-dialog
      v-model="messageDialogVisible"
      :title="messageDialogTitle"
      width="600px"
    >
      <el-form :model="messageForm" label-width="120px">
        <el-form-item label="消息ID" required>
          <el-input-number v-model="messageForm.id" :disabled="isEditMode" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="消息名称" required>
          <el-input v-model="messageForm.name" />
        </el-form-item>
        <el-form-item label="扩展帧">
          <el-switch v-model="messageForm.is_extended_frame" />
        </el-form-item>
        <el-form-item label="FD帧">
          <el-switch v-model="messageForm.is_fd" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="messageForm.description" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="messageDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveMessage">保存</el-button>
      </template>
    </el-dialog>
    
    <!-- 信号编辑对话框 -->
    <el-dialog
      v-model="signalDialogVisible"
      :title="signalDialogTitle"
      width="700px"
    >
      <el-form :model="signalForm" label-width="120px">
        <el-form-item label="所属消息" required>
          <el-select v-model="signalForm.message_id" placeholder="请选择消息" style="width: 100%">
            <el-option
              v-for="message in messages"
              :key="message.id"
              :label="`${message.id} - ${message.name}`"
              :value="message.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="信号名称" required>
          <el-input v-model="signalForm.name" />
        </el-form-item>
        <el-form-item label="起始位" required>
          <el-input-number v-model="signalForm.start_bit" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="位长度" required>
          <el-input-number v-model="signalForm.bit_length" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="偏移量" required>
          <el-input v-model="signalForm.offset" />
        </el-form-item>
        <el-form-item label="因子" required>
          <el-input v-model="signalForm.factor" />
        </el-form-item>
        <el-form-item label="大端序">
          <el-switch v-model="signalForm.is_big_endian" />
        </el-form-item>
        <el-form-item label="浮点数">
          <el-switch v-model="signalForm.is_float" />
        </el-form-item>
        <el-form-item label="有符号">
          <el-switch v-model="signalForm.is_signed" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="signalForm.description" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="signalDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveSignal">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed, onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox, ElIcon } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { Connection, Download, Plus } from '@element-plus/icons-vue'
import { getApiUrl, API_ENDPOINTS } from '@/config/api'

// 响应式数据
const activeTab = ref('messages')
const messages = ref<any[]>([])
const signals = ref<any[]>([])
const selectedMessageId = ref<number | null>(null)
const debugMode = ref(false)

// 分页数据
const messagePage = ref(1)
const messagePageSize = ref(20)
const messageTotal = ref(0)

const signalPage = ref(1)
const signalPageSize = ref(20)
const signalTotal = ref(0)

// 对话框状态
const messageDialogVisible = ref(false)
const signalDialogVisible = ref(false)
const isEditMode = ref(false)

// 表单数据
const messageForm = ref({
  id: 0,
  name: '',
  is_extended_frame: false,
  is_fd: false,
  description: ''
})

const signalForm = ref({
  message_id: 0,
  name: '',
  start_bit: 0,
  bit_length: 1,
  offset: '0',
  factor: '1',
  is_big_endian: false,
  is_float: false,
  is_signed: false,
  description: ''
})

// 计算属性
const messageDialogTitle = computed(() => isEditMode.value ? '编辑消息' : '添加消息')
const signalDialogTitle = computed(() => isEditMode.value ? '编辑信号' : '添加信号')

// 加载数据
const loadMessages = async () => {
  try {
    const url = `${getApiUrl(API_ENDPOINTS.BUS_PROTOCOL_MESSAGES)}?page=${messagePage.value}&page_size=${messagePageSize.value}`
    const response = await fetch(url)
    if (response.ok) {
      const result = await response.json()
      messages.value = result.items || []
      messageTotal.value = result.total || 0
    } else {
      ElMessage.error('加载消息列表失败')
    }
  } catch (error) {
    console.error('加载消息列表失败:', error)
    ElMessage.error('加载消息列表失败')
  }
}

const loadSignals = async () => {
  try {
    let url = `${getApiUrl(API_ENDPOINTS.BUS_PROTOCOL_SIGNALS)}?page=${signalPage.value}&page_size=${signalPageSize.value}`
    if (selectedMessageId.value) {
      url += `&message_id=${selectedMessageId.value}`
    }
    const response = await fetch(url)
    if (response.ok) {
      const result = await response.json()
      signals.value = result.items || []
      signalTotal.value = result.total || 0
    } else {
      ElMessage.error('加载信号列表失败')
    }
  } catch (error) {
    console.error('加载信号列表失败:', error)
    ElMessage.error('加载信号列表失败')
  }
}

// 分页处理
const handleMessagePageChange = (page: number) => {
  messagePage.value = page
  loadMessages()
}

const handleMessageSizeChange = (size: number) => {
  messagePageSize.value = size
  messagePage.value = 1
  loadMessages()
}

const handleSignalPageChange = (page: number) => {
  signalPage.value = page
  loadSignals()
}

const handleSignalSizeChange = (size: number) => {
  signalPageSize.value = size
  signalPage.value = 1
  loadSignals()
}

const handleMessageFilterChange = () => {
  signalPage.value = 1
  loadSignals()
}

// 消息操作
const handleAddMessage = () => {
  isEditMode.value = false
  messageForm.value = {
    id: 0,
    name: '',
    is_extended_frame: false,
    is_fd: false,
    description: ''
  }
  messageDialogVisible.value = true
}

const handleEditMessage = (row: any) => {
  isEditMode.value = true
  messageForm.value = { ...row }
  messageDialogVisible.value = true
}

const handleDeleteMessage = async (row: any) => {
  try {
    await ElMessageBox.confirm('确定要删除该消息吗？删除后相关的信号也会被删除。', '确认删除', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.BUS_PROTOCOL_MESSAGES}/${row.id}`), {
      method: 'DELETE'
    })
    
    if (response.ok) {
      ElMessage.success('删除成功')
      // 如果当前页没有数据了，回到上一页
      if (messages.value.length === 1 && messagePage.value > 1) {
        messagePage.value--
      }
      loadMessages()
      loadSignals()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '删除失败')
    }
  } catch (error: any) {
    if (error !== 'cancel') {
      ElMessage.error('删除失败')
    }
  }
}

const saveMessage = async () => {
  try {
    const url = isEditMode.value
      ? getApiUrl(`${API_ENDPOINTS.BUS_PROTOCOL_MESSAGES}/${messageForm.value.id}`)
      : getApiUrl(API_ENDPOINTS.BUS_PROTOCOL_MESSAGES)
    
    const method = isEditMode.value ? 'PUT' : 'POST'
    
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(messageForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      messageDialogVisible.value = false
      // 如果是新增，可能需要跳转到最后一页
      if (!isEditMode.value) {
        // 新增后刷新列表，如果数据很多可能需要跳转到最后一页
        loadMessages()
      } else {
        loadMessages()
      }
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '保存失败')
    }
  } catch (error) {
    ElMessage.error('保存失败')
  }
}

// 信号操作
const handleAddSignal = () => {
  isEditMode.value = false
  signalForm.value = {
    message_id: messages.value[0]?.id || 0,
    name: '',
    start_bit: 0,
    bit_length: 1,
    offset: '0',
    factor: '1',
    is_big_endian: false,
    is_float: false,
    is_signed: false,
    description: ''
  }
  signalDialogVisible.value = true
}

const handleEditSignal = (row: any) => {
  isEditMode.value = true
  signalForm.value = { ...row }
  signalDialogVisible.value = true
}

const handleDeleteSignal = async (row: any) => {
  try {
    await ElMessageBox.confirm('确定要删除该信号吗？', '确认删除', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.BUS_PROTOCOL_SIGNALS}/${row.id}`), {
      method: 'DELETE'
    })
    
    if (response.ok) {
      ElMessage.success('删除成功')
      // 如果当前页没有数据了，回到上一页
      if (signals.value.length === 1 && signalPage.value > 1) {
        signalPage.value--
      }
      loadSignals()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '删除失败')
    }
  } catch (error: any) {
    if (error !== 'cancel') {
      ElMessage.error('删除失败')
    }
  }
}

const saveSignal = async () => {
  try {
    const url = isEditMode.value
      ? getApiUrl(`${API_ENDPOINTS.BUS_PROTOCOL_SIGNALS}/${signalForm.value.id}`)
      : getApiUrl(API_ENDPOINTS.BUS_PROTOCOL_SIGNALS)
    
    const method = isEditMode.value ? 'PUT' : 'POST'
    
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(signalForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      signalDialogVisible.value = false
      loadSignals()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '保存失败')
    }
  } catch (error) {
    ElMessage.error('保存失败')
  }
}

// 导入功能
const handleImport = async () => {
  try {
    await ElMessageBox.confirm('确定要从cheryET.json导入数据吗？这将覆盖现有数据。', '确认导入', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(API_ENDPOINTS.BUS_PROTOCOL_IMPORT), {
      method: 'POST'
    })
    
    if (response.ok) {
      ElMessage.success('导入成功')
      // 导入后重置到第一页
      messagePage.value = 1
      signalPage.value = 1
      loadMessages()
      loadSignals()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '导入失败')
    }
  } catch (error: any) {
    if (error !== 'cancel') {
      ElMessage.error('导入失败')
    }
  }
}

// 加载调试模式设置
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
    debugMode.value = false
  }
}

// 事件处理函数（需要在onBeforeUnmount中移除）
let debugModeChangeHandler: ((e: Event) => void) | null = null

// 生命周期
onMounted(() => {
  loadMessages()
  loadSignals()
  loadDebugMode()
  // 监听调试模式变化事件
  debugModeChangeHandler = (e: Event) => {
    const customEvent = e as CustomEvent
    debugMode.value = customEvent.detail
  }
  window.addEventListener('debugModeChanged', debugModeChangeHandler)
})

onBeforeUnmount(() => {
  // 移除事件监听器
  if (debugModeChangeHandler) {
    window.removeEventListener('debugModeChanged', debugModeChangeHandler)
    debugModeChangeHandler = null
  }
})
</script>

<style scoped>
.bus-protocol-container {
  padding: var(--spacing-sm);
  height: 100%;
  display: flex;
  flex-direction: column;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
  padding: 12px 20px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border-radius: 12px;
  box-shadow: 0 6px 20px rgba(102, 126, 234, 0.2);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.header-icon {
  font-size: 20px;
  display: flex;
  align-items: center;
  filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.2));
}

.page-header h2 {
  font-size: 20px;
  font-weight: 700;
  color: #ffffff;
  margin: 0;
  text-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
}

.header-actions {
  display: flex;
  gap: 12px;
}

.btn-icon {
  font-size: 16px;
  margin-right: 4px;
}

.btn-text {
  font-size: 14px;
}

.bus-protocol-tabs {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.bus-protocol-tabs :deep(.el-tabs__content) {
  flex: 1;
  overflow: auto;
}

.tab-content {
  padding: 20px 0;
  height: 100%;
  display: flex;
  flex-direction: column;
}

.table-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.el-table {
  flex: 1;
}

.pagination-container {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
  padding: 16px 0;
}
</style>
