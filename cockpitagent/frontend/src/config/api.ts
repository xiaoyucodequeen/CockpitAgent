/**
 * API 配置
 * 统一管理后端 API 地址
 */

// 后端服务器地址（可根据环境变量或配置文件修改）
const BACKEND_HOST = import.meta.env.VITE_BACKEND_HOST || 'localhost'
const BACKEND_PORT = import.meta.env.VITE_BACKEND_PORT || '8081'
const ASR_WS_PORT = import.meta.env.VITE_ASR_WS_PORT || '10095'

const BACKEND_SCHEME = import.meta.env.VITE_BACKEND_SCHEME || 'http'
if (!['http', 'https'].includes(BACKEND_SCHEME)) throw new Error('VITE_BACKEND_SCHEME must be http or https')
const WS_SCHEME = BACKEND_SCHEME === 'https' ? 'wss' : 'ws'
// HTTP API 基础地址
export const API_BASE_URL = `${BACKEND_SCHEME}://${BACKEND_HOST}:${BACKEND_PORT}/api`

// 后端基础地址（不包含 /api）
export const BACKEND_BASE_URL = `${BACKEND_SCHEME}://${BACKEND_HOST}:${BACKEND_PORT}`

// WebSocket 地址
export const WS_URL = `${WS_SCHEME}://${BACKEND_HOST}:${BACKEND_PORT}/ws`

export const ASR_WS_URL = `${WS_SCHEME}://${BACKEND_HOST}:${ASR_WS_PORT}/`
// 完整的 API 端点
export const API_ENDPOINTS = {
  // 屏幕相关
  IDENTIFY_SCREEN: '/identify_screen',
  VERIFY_SCREEN_STATE: '/verify_screen_state',
  CHECK_BLACKSCREEN: '/check_blackscreen',
  RANDOM_TEST_SCREEN: '/random_test_screen',
  SAVE_SCREEN_BBOX: '/save_screen_bbox',
  GET_SCREEN_BBOX: '/get_screen_bbox',
  DETECT_SCREEN_ROI: '/detect_screen_roi',
  
  // 操作相关
  CLICK: '/click',
  CLICK_MULTI: '/click_multi',
  DOUBLE_CLICK: '/double_click',
  SWIPE: '/swipe',
  CLICK_COMPONENT: '/click_component',
  SERIAL_COMMAND: '/serial_command',

  // 示教任务管理相关（数据库存储）
  TEACHING_TASKS: '/teaching/tasks',

  // 压力测试相关
  PRESSURE_TEST_START: '/pressure_test/start',
  PRESSURE_TEST_STATUS: '/pressure_test/status',
  PRESSURE_TEST_LOGS: '/pressure_test/logs',
  PRESSURE_TEST_CANCEL: '/pressure_test/cancel',
  PRESSURE_TEST_LATEST_TASK: '/pressure_test/latest_task',
  PRESSURE_TEST_CLEAR_LOGS: '/pressure_test/logs',
  
  // 随机测试相关
  RANDOM_TEST_START: '/random_test/start',
  RANDOM_TEST_STATUS: '/random_test/status',
  RANDOM_TEST_LOGS: '/random_test/logs',
  RANDOM_TEST_CANCEL: '/random_test/cancel',
  RANDOM_TEST_LATEST_TASK: '/random_test/latest_task',
  RANDOM_TEST_CLEAR_LOGS: '/random_test/logs',

  // 随机压力测试任务管理相关
  RANDOM_TEST_TASKS: '/random_test/tasks',
  RANDOM_TEST_TASK_DETAIL: '/random_test/tasks',
  RANDOM_TEST_EXECUTE: '/random_test/tasks',
  RANDOM_TEST_REPLAY: '/random_test/tasks',
  RANDOM_TEST_CANCEL_REPLAY: '/random_test/tasks',
  RANDOM_TEST_DELETE: '/random_test/tasks',
  RANDOM_TEST_RUNNING_TASK: '/random_test/running_task',
  
  // 测试设置相关
  SETTINGS_GET_TEST: '/settings/test',
  SETTINGS_UPDATE_TEST: '/settings/test',
  
  // 知识库相关
  KNOWLEDGE_SYSTEM_INFO: '/knowledge/system_info',
  KNOWLEDGE_PAGES: '/knowledge/pages',
  KNOWLEDGE_ELEMENTS: '/knowledge/elements',
  KNOWLEDGE_TRANSITIONS: '/knowledge/transitions',
  KNOWLEDGE_IMPORT: '/knowledge/import_from_context',

  // CAN 相关
  CAN_SAVE_CONFIG: '/can/save_config',
  CAN_LATEST_CONFIG: '/can/latest_config',
  
  // AI测试相关
  AI_TEST_CHAT: '/ai-test/chat',
  AI_TEST_CANCEL: '/ai-test/cancel',
  AI_TEST_CHAT_SESSIONS: '/ai-test/chat-sessions',
  AI_TEST_CHAT_SESSION: '/ai-test/chat-sessions',
  AI_TEST_REAL_TRAJECTORY: '/ai-test/distillation/real-trajectory',
  AI_TEST_SAVE_REAL_TRAJECTORY: '/ai-test/distillation/save-real-trajectory',
  AI_TEST_DISCARD_REAL_TRAJECTORY: '/ai-test/distillation/discard-real-trajectory',
  AI_TEST_UOG_CAPTURE: '/ai-test/uog-capture',
  AI_TEST_TIMING: '/ai-test/timing',

  // 自主学习相关
  SELF_LEARNING_START: '/self-learning/start',
  SELF_LEARNING_STOP: '/self-learning/stop',
  SELF_LEARNING_STATUS: '/self-learning/status',
  SELF_LEARNING_CLIP_HEALTH: '/self-learning/clip-health',

  // TODO LIST相关
  TODO_LIST_CREATE: '/todo-list/create',
  TODO_LIST_SESSION: '/todo-list/session',
  TODO_LIST_STATUS: '/todo-list/status',
  TODO_LIST_CANCEL: '/todo-list/cancel',
  TODO_LIST_SESSIONS: '/todo-list/sessions',

  // 总线协议相关
  BUS_PROTOCOL_MESSAGES: '/bus-protocol/messages',
  BUS_PROTOCOL_SIGNALS: '/bus-protocol/signals',
  BUS_PROTOCOL_IMPORT: '/bus-protocol/import',
  
  // 标注相关
  AUTO_ANNOTATE: '/auto_annotate',
  SAVE_ANNOTATION: '/save_annotation',
  UPDATE_ANNOTATION: '/update_annotation',
  GET_LATEST_ANNOTATION: '/get_latest_annotation',
  LIST_ANNOTATIONS: '/list_annotations',
  GET_ANNOTATION: '/get_annotation',
  DELETE_ANNOTATION: '/delete_annotation',
} as const

/**
 * 获取完整的 API URL
 * @param endpoint API 端点
 * @returns 完整的 API URL
 */
export const getApiUrl = (endpoint: string): string => {
  return `${API_BASE_URL}${endpoint}`
}

/**
 * 获取 WebSocket URL
 * @returns WebSocket URL
 */
export const getWsUrl = (): string => {
  return WS_URL
}

/**
 * 获取示教任务执行状态
 * @param taskId 任务ID
 * @returns 执行状态对象，如果不存在则返回 null
 */
export const getTeachingTaskExecutionStatus = async (taskId: string) => {
  try {
    const response = await fetch(`${API_BASE_URL}/teaching/tasks/${taskId}/execution`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
      },
    })

    if (!response.ok) {
      if (response.status === 404) {
        return null  // No execution found
      }
      throw new Error(`HTTP error! status: ${response.status}`)
    }

    const data = await response.json()
    return data.data  // Return execution status object
  } catch (error) {
    console.error('Failed to fetch teaching task execution status:', error)
    throw error
  }
}
