<template>
  <div class="settings-container">
    <PageHeader title="设置" :icon="Setting" />
    <div class="settings-content">
      <!-- 测试行为相关设置 -->
      <el-card class="settings-card">
        <template #header>
          <div class="card-header">
            <div class="header-left">
              <el-icon :size="20" color="#ffffff">
                <Setting />
              </el-icon>
              <span>测试设置</span>
            </div>
          </div>
        </template>
        <div class="settings-list">
          <!-- 遇到错误是否退出测试 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <CircleClose />
                  </el-icon>
                  <span>遇到错误是否退出测试</span>
                </div>
                <div class="setting-description">
                  <p>当勾选此选项时，在压力测试或随机测试过程中遇到错误将退出测试流程。</p>
                  <p class="setting-default">默认：否（遇到错误时继续测试）</p>
                </div>
              </div>
              <div class="setting-control">
                <el-switch
                  v-model="settings.exitOnError"
                  active-text="是"
                  inactive-text="否"
                  size="large"
                  @change="handleExitOnErrorChange"
                />
              </div>
            </div>
          </div>

          <!-- 调试模式 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <Tools />
                  </el-icon>
                  <span>调试模式</span>
                </div>
                <div class="setting-description">
                  <p>开启调试模式后，AI测试页面将显示识别屏幕、选择组件、点击测试和设定屏幕区域等调试按钮。</p>
                  <p class="setting-default">默认：关闭</p>
                </div>
              </div>
              <div class="setting-control">
                <el-switch
                  v-model="settings.debugMode"
                  active-text="开启"
                  inactive-text="关闭"
                  size="large"
                  @change="handleDebugModeChange"
                />
              </div>
            </div>
          </div>

          <!-- 示教录制后是否弹出总线验证配置框 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <SetUp />
                  </el-icon>
                  <span>示教录制后显示总线验证配置框</span>
                </div>
                <div class="setting-description">
                  <p>开启后，在示教录制过程中每完成一步操作（点击、双击、滑动）后都会弹出总线验证配置框。</p>
                  <p class="setting-default">默认：关闭（不自动弹出总线验证配置框）</p>
                </div>
              </div>
              <div class="setting-control">
                <el-switch
                  v-model="settings.busVerificationOnTeaching"
                  active-text="开启"
                  inactive-text="关闭"
                  size="large"
                  @change="handleBusVerificationOnTeachingChange"
                />
              </div>
            </div>
          </div>

          <!-- 刹车持续时间 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <Timer />
                  </el-icon>
                  <span>刹车持续时间</span>
                </div>
                <div class="setting-description">
                  <p>设置每次踩刹车时，刹车指令的持续时间（单位：秒）。该时间会附加到刹车命令中，例如：BOTTOM_MOTOR_HARD_BRAKE_3 表示急刹持续3秒。</p>
                  <p class="setting-default">默认：3秒</p>
                </div>
              </div>
              <div class="setting-control">
                <el-input-number
                  v-model="settings.brakeDuration"
                  :min="1"
                  :max="60"
                  :step="1"
                  size="large"
                  style="width: 120px"
                  @change="handleBrakeDurationChange"
                />
                <span style="margin-left: 8px; color: #64748b; font-size: 14px">秒</span>
              </div>
            </div>
          </div>

          <!-- 工作流执行每步检查黑屏 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <Monitor />
                  </el-icon>
                  <span>工作流执行每步检查黑屏</span>
                </div>
                <div class="setting-description">
                  <p>开启后，在工作流执行过程中，每个节点执行前都会检测屏幕是否黑屏。如果检测到黑屏，将停止测试并记录错误。</p>
                  <p class="setting-default">默认：关闭（不检查黑屏）</p>
                </div>
              </div>
              <div class="setting-control">
                <el-switch
                  v-model="settings.checkBlackScreenEachStep"
                  active-text="开启"
                  inactive-text="关闭"
                  size="large"
                  @change="handleCheckBlackScreenEachStepChange"
                />
              </div>
            </div>
          </div>

          <!-- AI 测试使用 ROI 裁剪 -->
          <div class="setting-item">
            <div class="setting-main">
              <div class="setting-info">
                <div class="setting-title">
                  <el-icon :size="18" color="#667eea">
                    <Crop />
                  </el-icon>
                  <span>AI 测试使用 ROI 裁剪</span>
                </div>
                <div class="setting-description">
                  <p>开启后，AI 自主测试将只分析摄像头画面中框选的屏幕区域（ROI），排除桌面背景等环境干扰。</p>
                  <p class="setting-default">默认：开启（使用 ROI 裁剪）</p>
                </div>
              </div>
              <div class="setting-control">
                <el-switch
                  v-model="settings.useRoiForAiTest"
                  active-text="开启"
                  inactive-text="关闭"
                  size="large"
                  @change="handleUseRoiForAiTestChange"
                />
              </div>
            </div>
          </div>
        </div>
      </el-card>

    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElCard, ElSwitch, ElMessage, ElRadioButton, ElRadioGroup } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { Setting, CircleClose, Tools, SetUp, Timer, Management, Monitor, Crop } from '@element-plus/icons-vue'
import JsonViewer from 'vue-json-viewer'
import { API_ENDPOINTS, getApiUrl } from '../config/api'

// 设置项
const settings = ref({
  exitOnError: false, // 默认不退出（遇到错误继续执行），True表示遇到错误退出测试
  debugMode: false, // 默认关闭调试模式
  busVerificationOnTeaching: false, // 默认示教录制后不弹出总线验证配置框
  brakeDuration: 3, // 默认刹车持续时间3秒
  checkBlackScreenEachStep: false, // 默认不检查黑屏
  useRoiForAiTest: true, // 默认使用 ROI 裁剪
})

// CAN JSON 配置
const canJson = ref<Record<string, unknown> | null>(null)
const canFileName = ref<string>('')
const canDescription = ref<string>('')

const loadCanConfigFromDb = async () => {
  try {
    const resp = await fetch(getApiUrl(API_ENDPOINTS.CAN_LATEST_CONFIG))
    const data = await resp.json()

    if (!resp.ok || !data.success) {
      // 后端没有配置时不提示为错误，只在真正失败时打印日志
      console.error('加载 CAN 配置失败:', data.error || 'unknown error')
      return
    }

    if (!data.config) {
      // 数据库里还没有 CAN 配置，保持空状态
      return
    }

    canFileName.value = data.config.name || ''
    canDescription.value = data.config.description || ''
    canJson.value = data.config.data || null
  } catch (error) {
    console.error('加载 CAN 配置失败:', error)
  }
}

const handleCanJsonUpload = (event: Event) => {
  const input = event.target as HTMLInputElement
  const file = input.files && input.files[0]

  if (!file) {
    return
  }

  // 只允许 JSON 文件
  if (
    file.type !== 'application/json' &&
    !file.name.toLowerCase().endsWith('.json')
  ) {
    ElMessage({
      message: '请选择 JSON 格式的 CAN 数据库文件',
      type: 'warning',
      duration: 2000
    })
    canJson.value = null
    canFileName.value = ''
    // 重置 input，方便再次选择同一文件
    input.value = ''
    return
  }

  const reader = new FileReader()
  reader.onload = e => {
    try {
      const text = e.target?.result as string
      const parsed = JSON.parse(text)
      canJson.value = parsed
      canFileName.value = file.name
      ElMessage({
        message: 'CAN JSON 文件加载成功',
        type: 'success',
        duration: 2000
      })
    } catch (error) {
      console.error('解析 CAN JSON 失败:', error)
      canJson.value = null
      canFileName.value = ''
      ElMessage({
        message: '解析 CAN JSON 失败，请检查文件格式是否正确',
        type: 'error',
        duration: 3000
      })
    } finally {
      // 重置 input，用户可以再次选择同一文件
      input.value = ''
    }
  }

  reader.onerror = () => {
    canJson.value = null
    canFileName.value = ''
    ElMessage({
      message: '读取文件失败，请重试',
      type: 'error',
      duration: 3000
    })
    input.value = ''
  }

  reader.readAsText(file, 'utf-8')
}

const handleSaveCanConfig = async () => {
  if (!canJson.value) {
    ElMessage({
      message: '请先导入 CAN JSON 文件',
      type: 'warning',
      duration: 2000
    })
    return
  }

  try {
    const resp = await fetch(getApiUrl(API_ENDPOINTS.CAN_SAVE_CONFIG), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        name: canFileName.value || 'can_config.json',
        description: canDescription.value || '',
        data: canJson.value
      })
    })

    const data = await resp.json()

    if (resp.ok && data.success) {
      ElMessage({
        message: data.message || 'CAN 配置已保存到数据库',
        type: 'success',
        duration: 2000
      })
    } else {
      ElMessage({
        message: data.error || '保存 CAN 配置失败',
        type: 'error',
        duration: 3000
      })
    }
  } catch (error) {
    console.error('保存 CAN 配置失败:', error)
    ElMessage({
      message: '保存 CAN 配置失败，请检查后端服务是否正常',
      type: 'error',
      duration: 3000
    })
  }
}

// 从数据库加载设置
const loadSettings = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.SETTINGS_GET_TEST))
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    const data = await response.json()
    if (data.success) {
      settings.value.exitOnError = data.exit_on_error ?? false
      settings.value.debugMode = data.debug_mode ?? false
      settings.value.busVerificationOnTeaching = data.bus_verification_on_teaching ?? false
      settings.value.brakeDuration = data.brake_duration ?? 3
      settings.value.checkBlackScreenEachStep = data.check_black_screen_each_step ?? false
      settings.value.useRoiForAiTest = data.use_roi_for_ai_test ?? true
    } else {
      console.error('加载设置失败:', data.error)
    }
  } catch (error) {
    console.error('加载设置失败:', error)
  }
}

// 保存设置到数据库
const saveSettings = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.SETTINGS_UPDATE_TEST), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        exit_on_error: settings.value.exitOnError,
        debug_mode: settings.value.debugMode,
        bus_verification_on_teaching: settings.value.busVerificationOnTeaching,
        brake_duration: settings.value.brakeDuration,
        check_black_screen_each_step: settings.value.checkBlackScreenEachStep,
        use_roi_for_ai_test: settings.value.useRoiForAiTest,
      })
    })

    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }

    const data = await response.json()
    if (!data.success) {
      throw new Error(data.error || '保存设置失败')
    }
  } catch (error: any) {
    console.error('保存设置失败:', error)
    ElMessage({
      message: `保存设置失败: ${error.message || '未知错误'}`,
      type: 'error',
      duration: 3000
    })
    throw error
  }
}

// 处理退出设置变化
const handleExitOnErrorChange = async (value: string | number | boolean) => {
  try {
    await saveSettings()
    const boolValue = Boolean(value)
    ElMessage({
      message: boolValue ? '已启用：遇到错误将退出测试' : '已禁用：遇到错误将继续执行测试',
      type: 'success',
      duration: 2000
    })
  } catch (error) {
    // saveSettings已经显示了错误消息
  }
}

// 处理调试模式变化
const handleDebugModeChange = async (value: string | number | boolean) => {
  try {
    await saveSettings()
    const boolValue = Boolean(value)
    // 触发自定义事件，通知其他组件
    window.dispatchEvent(new CustomEvent('debugModeChanged', { detail: boolValue }))
    ElMessage({
      message: boolValue ? '已开启调试模式' : '已关闭调试模式',
      type: 'success',
      duration: 2000
    })
  } catch (error) {
    // saveSettings已经显示了错误消息，这里只需要恢复状态
    settings.value.debugMode = !Boolean(value)
  }
}

// 处理示教录制后总线验证开关变化
const handleBusVerificationOnTeachingChange = async (value: string | number | boolean) => {
  try {
    await saveSettings()
    const boolValue = Boolean(value)
    // 通知示教页面刷新本地开关状态
    window.dispatchEvent(
      new CustomEvent('teachingBusVerificationChanged', { detail: boolValue }),
    )
    ElMessage({
      message: boolValue
        ? '已开启：示教录制每步后弹出总线验证配置框'
        : '已关闭：示教录制每步后不再自动弹出总线验证配置框',
      type: 'success',
      duration: 2000,
    })
  } catch (error) {
    // saveSettings 已经显示错误，这里无需重复提示
    settings.value.busVerificationOnTeaching = !Boolean(value)
  }
}

// 处理刹车持续时间变化
const handleBrakeDurationChange = async (value: number | null) => {
  if (value === null || value < 1 || value > 60) {
    // 恢复原值
    await loadSettings()
    ElMessage({
      message: '刹车持续时间必须在1-60秒之间',
      type: 'warning',
      duration: 2000,
    })
    return
  }
  try {
    await saveSettings()
    // 通知其他组件刹车持续时间已更改
    window.dispatchEvent(
      new CustomEvent('brakeDurationChanged', { detail: value }),
    )
    ElMessage({
      message: `刹车持续时间已设置为 ${value} 秒`,
      type: 'success',
      duration: 2000,
    })
  } catch (error) {
    // saveSettings 已经显示错误，这里恢复原值
    await loadSettings()
  }
}

// 处理黑屏检测开关变化
const handleCheckBlackScreenEachStepChange = async (value: string | number | boolean) => {
  try {
    await saveSettings()
    const boolValue = Boolean(value)
    ElMessage({
      message: boolValue ? '已开启：工作流执行时每步检查黑屏' : '已关闭：工作流执行时不检查黑屏',
      type: 'success',
      duration: 2000,
    })
  } catch (error) {
    // saveSettings 已经显示错误，这里恢复原值
    await loadSettings()
  }
}

// 处理 AI 测试 ROI 裁剪开关变化
const handleUseRoiForAiTestChange = async (value: string | number | boolean) => {
  try {
    await saveSettings()
    const boolValue = Boolean(value)
    ElMessage({
      message: boolValue ? '已开启：AI 测试使用 ROI 裁剪' : '已关闭：AI 测试使用完整帧',
      type: 'success',
      duration: 2000,
    })
  } catch (error) {
    // saveSettings 已经显示错误，这里恢复原值
    await loadSettings()
  }
}

// 组件挂载时加载设置
onMounted(async () => {
  await loadSettings()
})
</script>

<style scoped>
.settings-container {
  padding: var(--spacing-sm);
  height: 100%;
  overflow-y: auto;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
  min-height: 100vh;
}

.page-header {
  margin-bottom: var(--spacing-2xl);
  padding: var(--header-padding);
  background: var(--header-bg);
  border-radius: var(--radius-lg);
  box-shadow: 0 6px 20px rgba(102, 126, 234, 0.2);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.page-header h2 {
  font-size: var(--font-size-2xl);
  font-weight: var(--font-weight-bold);
  color: #ffffff;
  margin: 0;
  text-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
}

.settings-content {
  max-width: 1000px;
  margin: 0 auto;
}

.settings-card {
  margin-bottom: var(--spacing-3xl);
  border-radius: var(--radius-xl);
  box-shadow: var(--card-hover-shadow);
  border: 1px solid rgba(255, 255, 255, 0.8);
  background: var(--bg-primary);
  overflow: hidden;
  transition: all var(--transition-slow);
}

.settings-card:hover {
  box-shadow: 0 15px 40px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--spacing-xl) var(--spacing-2xl);
  background: linear-gradient(135deg, var(--primary-color-start) 0%, var(--primary-color-end) 100%);
  color: #ffffff;
}

.header-left {
  display: flex;
  align-items: center;
  gap: var(--spacing-md);
  font-size: var(--font-size-xl);
  font-weight: var(--font-weight-semibold);
}

.settings-list {
  padding: var(--spacing-sm) 0;
}

.setting-item {
  padding: var(--spacing-2xl);
  border-bottom: 1px solid var(--bg-tertiary);
  transition: background-color var(--transition-base);
}

.setting-item:last-child {
  border-bottom: none;
}

.setting-item:hover {
  background-color: var(--bg-secondary);
}

.setting-main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--spacing-2xl);
}

.setting-info {
  flex: 1;
  min-width: 0;
}

.setting-title {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  font-size: var(--font-size-lg);
  font-weight: var(--font-weight-semibold);
  color: var(--text-primary);
  margin-bottom: var(--spacing-sm);
}

.setting-description {
  margin-top: var(--spacing-sm);
  color: var(--text-tertiary);
  font-size: var(--font-size-base);
  line-height: 1.7;
}

.setting-description p {
  margin: 6px 0;
}

.setting-default {
  margin-top: var(--spacing-sm);
  padding: 6px var(--spacing-md);
  background: var(--bg-tertiary);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-size: var(--font-size-xs);
  display: inline-block;
  font-weight: var(--font-weight-medium);
}

.setting-control {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  padding-top: var(--spacing-xs);
}

/* 美化开关按钮 */
.setting-control :deep(.el-switch) {
  --el-switch-on-color: var(--success-color);
  --el-switch-off-color: var(--border-hover);
}

.setting-control :deep(.el-switch__core) {
  background-color: var(--el-switch-off-color);
  border-color: var(--el-switch-off-color);
}

.setting-control :deep(.el-switch.is-checked .el-switch__core) {
  background-color: var(--el-switch-on-color);
  border-color: var(--el-switch-on-color);
}

.setting-control :deep(.el-switch__action) {
  background-color: var(--bg-primary);
  box-shadow: var(--shadow-sm);
}

.setting-control :deep(.el-switch.is-checked .el-switch__action) {
  background-color: var(--bg-primary);
}

.setting-control :deep(.el-switch__label) {
  font-weight: var(--font-weight-medium);
  font-size: var(--font-size-base);
}

.setting-control :deep(.el-switch__label.is-active) {
  color: var(--success-color);
  font-weight: var(--font-weight-semibold);
}

/* CAN 配置区域美化 */
.can-config {
  display: flex;
  flex-direction: column;
  gap: 20px;
  padding: 8px 0;
}

.can-upload-row,
.can-desc-row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 16px;
  background: #f8fafc;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  transition: all 0.2s ease;
}

.can-upload-row:hover,
.can-desc-row:hover {
  background: #f1f5f9;
  border-color: #cbd5e1;
}

.can-upload-label,
.can-desc-label {
  flex: 0 0 200px;
  font-size: 14px;
  font-weight: 500;
  color: #334155;
  text-align: right;
}

.can-file-input {
  flex: 1;
  padding: 10px 16px;
  border: 2px dashed #cbd5e1;
  border-radius: 8px;
  background: #ffffff;
  cursor: pointer;
  transition: all 0.2s ease;
  font-size: 14px;
}

.can-file-input:hover {
  border-color: #667eea;
  background: #f8faff;
}

.can-file-info {
  margin-left: 216px;
  padding: 12px 16px;
  background: linear-gradient(135deg, #e0f2fe 0%, #f0f9ff 100%);
  border-radius: 8px;
  font-size: 14px;
  color: #0c4a6e;
  border: 1px solid #bae6fd;
}

.can-file-name {
  font-weight: 600;
  color: #0369a1;
  margin-left: 8px;
}

.can-desc-input {
  flex: 1;
}

.can-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
  padding: 0 16px;
}

.can-actions .el-button {
  padding: 12px 32px;
  font-size: 14px;
  font-weight: 500;
  border-radius: 8px;
  box-shadow: 0 4px 12px rgba(102, 126, 234, 0.3);
  transition: all 0.3s ease;
}

.can-actions .el-button:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(102, 126, 234, 0.4);
}

.can-json-viewer {
  margin-top: 12px;
  padding: 20px;
  border-radius: 12px;
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
  color: #e5e7eb;
  max-height: 500px;
  overflow: auto;
  border: 1px solid #334155;
  box-shadow: inset 0 2px 8px rgba(0, 0, 0, 0.3);
}

.can-json-viewer::-webkit-scrollbar {
  width: 8px;
}

.can-json-viewer::-webkit-scrollbar-track {
  background: #1e293b;
  border-radius: 4px;
}

.can-json-viewer::-webkit-scrollbar-thumb {
  background: #475569;
  border-radius: 4px;
}

.can-json-viewer::-webkit-scrollbar-thumb:hover {
  background: #64748b;
}

.can-json-empty {
  margin-top: 12px;
  padding: 32px;
  border-radius: 12px;
  background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  border: 2px dashed #cbd5e1;
  font-size: 14px;
  color: #64748b;
  text-align: center;
  transition: all 0.2s ease;
}

.can-json-empty:hover {
  border-color: #94a3b8;
  background: linear-gradient(135deg, #f1f5f9 0%, #e2e8f0 100%);
}
</style>
