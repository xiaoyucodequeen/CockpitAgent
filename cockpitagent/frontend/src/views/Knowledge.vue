<template>
  <div class="knowledge-container">
    <PageHeader title="知识库" :icon="MagicStick">
      <el-button v-if="debugMode" type="primary" @click="handleImport">
        <el-icon><Download /></el-icon>
        <span>从context.json导入</span>
      </el-button>
    </PageHeader>
    
    <el-tabs v-model="activeTab" class="knowledge-tabs">
      <!-- 系统信息标签页 -->
      <el-tab-pane label="系统信息" name="system">
        <div class="tab-content">
          <el-card v-if="systemInfo" class="info-card">
            <template #header>
              <div class="card-header">
                <span>系统信息</span>
                <el-button type="primary" size="small" @click="editSystemInfo">编辑</el-button>
              </div>
            </template>
            <div class="info-item">
              <label>系统名称：</label>
              <span>{{ systemInfo.system_name }}</span>
            </div>
            <div class="info-item">
              <label>版本：</label>
              <span>{{ systemInfo.version }}</span>
            </div>
            <div class="info-item">
              <label>描述：</label>
              <span>{{ systemInfo.description }}</span>
            </div>
          </el-card>
          <el-empty v-else description="暂无系统信息" />
        </div>
      </el-tab-pane>
      
      <!-- 页面标签页 -->
      <el-tab-pane label="页面" name="pages">
        <div class="tab-content">
          <div class="table-header">
            <el-button type="primary" @click="handleAddPage">
              <span class="btn-icon">➕</span>
              <span class="btn-text">添加页面</span>
            </el-button>
          </div>
          <el-table :data="pages" style="width: 100%" stripe>
            <el-table-column prop="page_id" label="页面ID" width="200" />
            <el-table-column prop="page_name" label="页面名称" width="150" />
            <el-table-column prop="description" label="描述" show-overflow-tooltip />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="scope">
                <el-button type="primary" size="small" @click="handleEditPage(scope.row)">编辑</el-button>
                <el-button type="danger" size="small" @click="handleDeletePage(scope.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
      
      <!-- 元素标签页 -->
      <el-tab-pane label="元素" name="elements">
        <div class="tab-content">
          <div class="table-header">
            <el-button type="primary" @click="handleAddElement">
              <span class="btn-icon">➕</span>
              <span class="btn-text">添加元素</span>
            </el-button>
            <el-select
              v-model="selectedPageId"
              placeholder="筛选页面"
              clearable
              style="width: 200px; margin-left: 12px"
              @change="loadElements"
            >
              <el-option
                v-for="page in pages"
                :key="page.page_id"
                :label="page.page_name"
                :value="page.page_id"
              />
            </el-select>
          </div>
          <el-table :data="elements" style="width: 100%" stripe>
            <el-table-column prop="element_id" label="元素ID" width="200" />
            <el-table-column prop="page_id" label="页面ID" width="150" />
            <el-table-column prop="type" label="类型" width="100" />
            <el-table-column prop="display_text" label="显示文本" width="150" />
            <el-table-column prop="position" label="位置" width="150" show-overflow-tooltip />
            <el-table-column prop="function" label="功能" show-overflow-tooltip />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="scope">
                <el-button type="primary" size="small" @click="handleEditElement(scope.row)">编辑</el-button>
                <el-button type="danger" size="small" @click="handleDeleteElement(scope.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
      
      <!-- 转换标签页 -->
      <el-tab-pane label="转换" name="transitions">
        <div class="tab-content">
          <div class="table-header">
            <el-button type="primary" @click="handleAddTransition">
              <span class="btn-icon">➕</span>
              <span class="btn-text">添加转换</span>
            </el-button>
          </div>
          <el-table :data="transitions" style="width: 100%" stripe>
            <el-table-column prop="transition_id" label="转换ID" width="250" />
            <el-table-column prop="trigger_element_id" label="触发元素" width="200" />
            <el-table-column prop="action" label="操作" width="100" />
            <el-table-column prop="target_page_id" label="目标页面" width="150" />
            <el-table-column prop="condition" label="条件" width="150" show-overflow-tooltip />
            <el-table-column prop="feedback" label="反馈" show-overflow-tooltip />
            <el-table-column label="操作" width="200" fixed="right">
              <template #default="scope">
                <el-button type="primary" size="small" @click="handleEditTransition(scope.row)">编辑</el-button>
                <el-button type="danger" size="small" @click="handleDeleteTransition(scope.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>
    
    <!-- 页面编辑对话框 -->
    <el-dialog
      v-model="pageDialogVisible"
      :title="pageDialogTitle"
      width="600px"
    >
      <el-form :model="pageForm" label-width="100px">
        <el-form-item label="页面ID" required>
          <el-input v-model="pageForm.page_id" :disabled="isEditMode" />
        </el-form-item>
        <el-form-item label="页面名称" required>
          <el-input v-model="pageForm.page_name" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="pageForm.description" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pageDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="savePage">保存</el-button>
      </template>
    </el-dialog>
    
    <!-- 元素编辑对话框 -->
    <el-dialog
      v-model="elementDialogVisible"
      :title="elementDialogTitle"
      width="600px"
    >
      <el-form :model="elementForm" label-width="100px">
        <el-form-item label="元素ID" required>
          <el-input v-model="elementForm.element_id" :disabled="isEditMode" />
        </el-form-item>
        <el-form-item label="页面ID" required>
          <el-select v-model="elementForm.page_id" placeholder="请选择页面" style="width: 100%">
            <el-option
              v-for="page in pages"
              :key="page.page_id"
              :label="page.page_name"
              :value="page.page_id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="类型" required>
          <el-input v-model="elementForm.type" />
        </el-form-item>
        <el-form-item label="显示文本">
          <el-input v-model="elementForm.display_text" />
        </el-form-item>
        <el-form-item label="位置">
          <el-input v-model="elementForm.position" />
        </el-form-item>
        <el-form-item label="功能">
          <el-input v-model="elementForm.function" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="elementDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveElement">保存</el-button>
      </template>
    </el-dialog>
    
    <!-- 转换编辑对话框 -->
    <el-dialog
      v-model="transitionDialogVisible"
      :title="transitionDialogTitle"
      width="600px"
    >
      <el-form :model="transitionForm" label-width="120px">
        <el-form-item label="转换ID" required>
          <el-input v-model="transitionForm.transition_id" :disabled="isEditMode" />
        </el-form-item>
        <el-form-item label="触发元素ID" required>
          <el-input v-model="transitionForm.trigger_element_id" />
        </el-form-item>
        <el-form-item label="操作" required>
          <el-input v-model="transitionForm.action" />
        </el-form-item>
        <el-form-item label="目标页面ID" required>
          <el-select v-model="transitionForm.target_page_id" placeholder="请选择页面" style="width: 100%">
            <el-option
              v-for="page in pages"
              :key="page.page_id"
              :label="page.page_name"
              :value="page.page_id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="条件">
          <el-input v-model="transitionForm.condition" />
        </el-form-item>
        <el-form-item label="反馈">
          <el-input v-model="transitionForm.feedback" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="transitionDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveTransition">保存</el-button>
      </template>
    </el-dialog>
    
    <!-- 系统信息编辑对话框 -->
    <el-dialog
      v-model="systemInfoDialogVisible"
      title="编辑系统信息"
      width="600px"
    >
      <el-form :model="systemInfoForm" label-width="100px">
        <el-form-item label="系统名称" required>
          <el-input v-model="systemInfoForm.system_name" />
        </el-form-item>
        <el-form-item label="版本" required>
          <el-input v-model="systemInfoForm.version" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="systemInfoForm.description" type="textarea" :rows="4" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="systemInfoDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveSystemInfo">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed } from 'vue'
import { ElMessage, ElMessageBox, ElIcon } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { MagicStick, Download, Plus } from '@element-plus/icons-vue'
import { getApiUrl, API_ENDPOINTS } from '@/config/api'

// 响应式数据
const activeTab = ref('system')
const systemInfo = ref<any>(null)
const pages = ref<any[]>([])
const elements = ref<any[]>([])
const transitions = ref<any[]>([])
const selectedPageId = ref<string>('')
const debugMode = ref(false)

// 对话框状态
const pageDialogVisible = ref(false)
const elementDialogVisible = ref(false)
const transitionDialogVisible = ref(false)
const systemInfoDialogVisible = ref(false)
const isEditMode = ref(false)

// 表单数据
const pageForm = ref({
  page_id: '',
  page_name: '',
  description: ''
})

const elementForm = ref({
  element_id: '',
  page_id: '',
  type: '',
  display_text: '',
  position: '',
  function: ''
})

const transitionForm = ref({
  transition_id: '',
  trigger_element_id: '',
  action: '',
  target_page_id: '',
  condition: '',
  feedback: ''
})

const systemInfoForm = ref({
  system_name: '',
  version: '',
  description: ''
})

// 计算属性
const pageDialogTitle = computed(() => isEditMode.value ? '编辑页面' : '添加页面')
const elementDialogTitle = computed(() => isEditMode.value ? '编辑元素' : '添加元素')
const transitionDialogTitle = computed(() => isEditMode.value ? '编辑转换' : '添加转换')

// 加载数据
const loadSystemInfo = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.KNOWLEDGE_SYSTEM_INFO))
    if (response.ok) {
      const result = await response.json()
      systemInfo.value = result
    }
  } catch (error) {
    console.error('加载系统信息失败:', error)
  }
}

const loadPages = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.KNOWLEDGE_PAGES))
    if (response.ok) {
      const result = await response.json()
      pages.value = result
    }
  } catch (error) {
    console.error('加载页面列表失败:', error)
    ElMessage.error('加载页面列表失败')
  }
}

const loadElements = async () => {
  try {
    const url = selectedPageId.value
      ? `${getApiUrl(API_ENDPOINTS.KNOWLEDGE_ELEMENTS)}?page_id=${selectedPageId.value}`
      : getApiUrl(API_ENDPOINTS.KNOWLEDGE_ELEMENTS)
    const response = await fetch(url)
    if (response.ok) {
      const result = await response.json()
      elements.value = result
    }
  } catch (error) {
    console.error('加载元素列表失败:', error)
    ElMessage.error('加载元素列表失败')
  }
}

const loadTransitions = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.KNOWLEDGE_TRANSITIONS))
    if (response.ok) {
      const result = await response.json()
      transitions.value = result
    }
  } catch (error) {
    console.error('加载转换列表失败:', error)
    ElMessage.error('加载转换列表失败')
  }
}

// 页面操作
const handleAddPage = () => {
  isEditMode.value = false
  pageForm.value = { page_id: '', page_name: '', description: '' }
  pageDialogVisible.value = true
}

const handleEditPage = (row: any) => {
  isEditMode.value = true
  pageForm.value = { ...row }
  pageDialogVisible.value = true
}

const handleDeletePage = async (row: any) => {
  try {
    await ElMessageBox.confirm('确定要删除该页面吗？删除后相关的元素和转换也会被删除。', '确认删除', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_PAGES}/${row.page_id}`), {
      method: 'DELETE'
    })
    
    if (response.ok) {
      ElMessage.success('删除成功')
      loadPages()
      loadElements()
      loadTransitions()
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

const savePage = async () => {
  try {
    const url = isEditMode.value
      ? getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_PAGES}/${pageForm.value.page_id}`)
      : getApiUrl(API_ENDPOINTS.KNOWLEDGE_PAGES)
    
    const method = isEditMode.value ? 'PUT' : 'POST'
    
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(pageForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      pageDialogVisible.value = false
      loadPages()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '保存失败')
    }
  } catch (error) {
    ElMessage.error('保存失败')
  }
}

// 元素操作
const handleAddElement = () => {
  isEditMode.value = false
  elementForm.value = {
    element_id: '',
    page_id: pages.value[0]?.page_id || '',
    type: '',
    display_text: '',
    position: '',
    function: ''
  }
  elementDialogVisible.value = true
}

const handleEditElement = (row: any) => {
  isEditMode.value = true
  elementForm.value = { ...row }
  elementDialogVisible.value = true
}

const handleDeleteElement = async (row: any) => {
  try {
    await ElMessageBox.confirm('确定要删除该元素吗？', '确认删除', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_ELEMENTS}/${row.element_id}`), {
      method: 'DELETE'
    })
    
    if (response.ok) {
      ElMessage.success('删除成功')
      loadElements()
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

const saveElement = async () => {
  try {
    const url = isEditMode.value
      ? getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_ELEMENTS}/${elementForm.value.element_id}`)
      : getApiUrl(API_ENDPOINTS.KNOWLEDGE_ELEMENTS)
    
    const method = isEditMode.value ? 'PUT' : 'POST'
    
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(elementForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      elementDialogVisible.value = false
      loadElements()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '保存失败')
    }
  } catch (error) {
    ElMessage.error('保存失败')
  }
}

// 转换操作
const handleAddTransition = () => {
  isEditMode.value = false
  transitionForm.value = {
    transition_id: '',
    trigger_element_id: '',
    action: '',
    target_page_id: pages.value[0]?.page_id || '',
    condition: '',
    feedback: ''
  }
  transitionDialogVisible.value = true
}

const handleEditTransition = (row: any) => {
  isEditMode.value = true
  transitionForm.value = { ...row }
  transitionDialogVisible.value = true
}

const handleDeleteTransition = async (row: any) => {
  try {
    await ElMessageBox.confirm('确定要删除该转换吗？', '确认删除', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_TRANSITIONS}/${row.transition_id}`), {
      method: 'DELETE'
    })
    
    if (response.ok) {
      ElMessage.success('删除成功')
      loadTransitions()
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

const saveTransition = async () => {
  try {
    const url = isEditMode.value
      ? getApiUrl(`${API_ENDPOINTS.KNOWLEDGE_TRANSITIONS}/${transitionForm.value.transition_id}`)
      : getApiUrl(API_ENDPOINTS.KNOWLEDGE_TRANSITIONS)
    
    const method = isEditMode.value ? 'PUT' : 'POST'
    
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(transitionForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      transitionDialogVisible.value = false
      loadTransitions()
    } else {
      const result = await response.json()
      ElMessage.error(result.detail || '保存失败')
    }
  } catch (error) {
    ElMessage.error('保存失败')
  }
}

// 系统信息操作
const editSystemInfo = () => {
  if (systemInfo.value) {
    systemInfoForm.value = { ...systemInfo.value }
  }
  systemInfoDialogVisible.value = true
}

const saveSystemInfo = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.KNOWLEDGE_SYSTEM_INFO), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(systemInfoForm.value)
    })
    
    if (response.ok) {
      ElMessage.success('保存成功')
      systemInfoDialogVisible.value = false
      loadSystemInfo()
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
    await ElMessageBox.confirm('确定要从context.json导入数据吗？这将覆盖现有数据。', '确认导入', {
      type: 'warning'
    })
    
    const response = await fetch(getApiUrl(API_ENDPOINTS.KNOWLEDGE_IMPORT), {
      method: 'POST'
    })
    
    if (response.ok) {
      ElMessage.success('导入成功')
      loadSystemInfo()
      loadPages()
      loadElements()
      loadTransitions()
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

// 生命周期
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
    // 失败时使用默认值false
    debugMode.value = false
  }
}

// 事件处理函数（需要在onBeforeUnmount中移除）
let debugModeChangeHandler: ((e: Event) => void) | null = null

onMounted(() => {
  loadSystemInfo()
  loadPages()
  loadElements()
  loadTransitions()
  // 加载调试模式设置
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
.knowledge-container {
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

.knowledge-tabs {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.knowledge-tabs :deep(.el-tabs__content) {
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

.info-card {
  max-width: 800px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.info-item {
  margin-bottom: 16px;
  display: flex;
  align-items: flex-start;
}

.info-item label {
  font-weight: 600;
  color: #606266;
  min-width: 100px;
  margin-right: 12px;
}

.info-item span {
  color: #303133;
  flex: 1;
  word-break: break-word;
}

.el-table {
  flex: 1;
}

.el-empty {
  padding: 40px 0;
}
</style>
