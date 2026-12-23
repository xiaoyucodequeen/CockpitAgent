<template>
  <div class="cockpit-container">
    <canvas ref="canvasRef" class="cockpit-canvas"></canvas>
    <div class="cockpit-info">
      <div>方向盘角度: <span class="status">{{ steeringAngleDeg }}°</span></div>
      <div>刹车状态: <span class="status">{{ brakeStatusText }}</span></div>
      <div>油门状态: <span class="status">{{ throttleStatusText }}</span></div>
      <div>灯光状态: <span class="status">{{ lightStatusText }}</span></div>
      <div>档位: <span class="status">{{ gearStatusText }}</span></div>
      <div style="margin-top: 8px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.2);">
        <div style="font-size: 11px; color: #aaa;">缩放: <span class="status">{{ Math.round(zoomScale * 100) }}%</span></div>
        <div style="font-size: 10px; color: #888; margin-top: 4px;">滚轮或双指缩放</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed, watch } from 'vue'
import { API_ENDPOINTS, getApiUrl } from '../config/api'

// Props
interface Props {
  width?: number
}

const props = withDefaults(defineProps<Props>(), {
  width: 500
})

// 状态变量
const steeringAngle = ref(0)
const brakePressed = ref(false)
const brakePedalDepth = ref(0)
const brakePedalType = ref<'none' | 'gentle' | 'hard'>('none')
const throttlePressed = ref(false)
const throttlePedalDepth = ref(0)
const throttlePedalType = ref<'none' | 'gentle' | 'hard'>('none')
const lightState = ref(0) // 0: 关闭, 1: 左转向, 2: 右转向
const gearState = ref(0) // 0: N, 1: R, 2: D, 3: P

// 拖拽状态
const isDragging = ref(false)
const dragStartX = ref(0)
const dragStartAngle = ref(0)
const lastMouseX = ref(0) // 记录上一次鼠标X位置
const brakePedalDragging = ref(false)
const brakePedalStartY = ref(0)
const brakePedalStartTime = ref(0)
const throttlePedalDragging = ref(false)
const throttlePedalStartY = ref(0)
const throttlePedalStartTime = ref(0)
const lightLeverDragging = ref(false)
const gearLeverDragging = ref(false)
const wiperButtonClicked = ref(false)

// 缩放状态
const zoomScale = ref(1.0) // 缩放比例，1.0为正常大小
const minZoom = 0.5 // 最小缩放
const maxZoom = 3.0 // 最大缩放
const zoomStep = 0.1 // 每次滚轮滚动的缩放步长

// 触摸缩放状态
const isPinching = ref(false)
const pinchStartDistance = ref(0)
const pinchStartScale = ref(1.0)

// 检测是否为触摸设备
const isTouchDevice = ref(false)
if (typeof window !== 'undefined') {
  isTouchDevice.value = 'ontouchstart' in window || navigator.maxTouchPoints > 0
}

// 触摸设备的点击区域放大倍数
const touchHitAreaMultiplier = 2.5 // pad上点击区域放大2.5倍

// Canvas引用
const canvasRef = ref<HTMLCanvasElement | null>(null)
let ctx: CanvasRenderingContext2D | null = null
let animationFrameId: number | null = null

// 座舱配置
const cockpit = {
  centerX: 0,
  centerY: 0,
  scale: 1,
  steeringWheel: { x: 0, y: 0, radius: 120, centerRadius: 30 }, // 增大方向盘尺寸
  brakePedal: { x: 0, y: 0, width: 80, height: 140, pressedHeight: 120 }, // 增大踏板尺寸
  throttlePedal: { x: 0, y: 0, width: 80, height: 140, pressedHeight: 120 },
  lightLever: { x: 0, y: 0, length: 60, angle: -Math.PI / 4 }, // 增大拨杆长度
  gearLever: { x: 0, y: 0, length: 70, angle: -Math.PI / 6 }
}

// 计算属性
const brakeStatusText = computed(() => {
  if (!brakePressed.value) return '未踩下'
  const typeText = brakePedalType.value === 'hard' ? '急踩' : (brakePedalType.value === 'gentle' ? '缓踩' : '踩下')
  return `${typeText} (${Math.round(brakePedalDepth.value)}%)`
})

const throttleStatusText = computed(() => {
  if (!throttlePressed.value) return '未踩下'
  const typeText = throttlePedalType.value === 'hard' ? '急踩' : (throttlePedalType.value === 'gentle' ? '缓踩' : '踩下')
  return `${typeText} (${Math.round(throttlePedalDepth.value)}%)`
})

const lightStatusText = computed(() => ['关闭', '左转向', '右转向'][lightState.value])
const gearStatusText = computed(() => ['N', 'R', 'D', 'P'][gearState.value])
const steeringAngleDeg = computed(() => {
  // 将弧度转换为度数，并保留1位小数
  return Math.round((steeringAngle.value * 180 / Math.PI) * 10) / 10
})

// 刹车持续时间（从设置中获取，默认3秒）
const brakeDuration = ref(3)

// 从后端获取刹车持续时间设置
const loadBrakeDuration = async () => {
  try {
    const response = await fetch(getApiUrl(API_ENDPOINTS.SETTINGS_GET_TEST))
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`)
    }
    const data = await response.json()
    if (data.success && data.brake_duration) {
      brakeDuration.value = data.brake_duration
    }
  } catch (error) {
    console.error('加载刹车持续时间设置失败:', error)
    // 使用默认值3秒
    brakeDuration.value = 3
  }
}

// 监听刹车持续时间变化事件
const handleBrakeDurationChanged = (event: CustomEvent) => {
  brakeDuration.value = event.detail
}

// 更新座舱布局
function updateCockpitLayout() {
  if (!canvasRef.value) return
  const canvas = canvasRef.value
  const centerX = canvas.width / 2
  const centerY = canvas.height / 2
  // 根据宽度自适应缩放，宽度越小，scale越小
  const baseScale = props.width / 500 // 以500px为基准
  const baseLayoutScale = Math.min(canvas.width / 600, canvas.height / 800) * baseScale
  // 应用用户缩放
  const scale = baseLayoutScale * zoomScale.value
  
  cockpit.centerX = centerX
  cockpit.centerY = centerY
  cockpit.scale = scale
  
  // 方向盘：放在上方中央，增大尺寸
  cockpit.steeringWheel.x = centerX
  cockpit.steeringWheel.y = centerY * 0.35
  cockpit.steeringWheel.radius = 120 * scale
  cockpit.steeringWheel.centerRadius = 30 * scale
  
  // 灯光拨杆：放在方向盘左侧
  cockpit.lightLever.x = centerX * 0.3
  cockpit.lightLever.y = centerY * 0.35
  cockpit.lightLever.length = 60 * scale
  
  // 档位拨杆：放在方向盘右侧
  cockpit.gearLever.x = centerX * 1.7
  cockpit.gearLever.y = centerY * 0.35
  cockpit.gearLever.length = 70 * scale
  
  // 刹车踏板：放在下方左侧
  cockpit.brakePedal.x = centerX * 0.6
  cockpit.brakePedal.y = centerY * 1.4
  cockpit.brakePedal.width = 80 * scale
  cockpit.brakePedal.height = 140 * scale
  
  // 油门踏板：放在下方右侧
  cockpit.throttlePedal.x = centerX * 1.4
  cockpit.throttlePedal.y = centerY * 1.4
  cockpit.throttlePedal.width = 80 * scale
  cockpit.throttlePedal.height = 140 * scale
}

// 绘制函数
function drawSteeringWheel() {
  if (!ctx) return
  const sw = cockpit.steeringWheel
  const x = sw.x
  const y = sw.y
  const scale = cockpit.scale
  
  ctx.save()
  ctx.translate(x, y)
  ctx.rotate(steeringAngle.value)
  
  ctx.strokeStyle = '#8B4513'
  ctx.lineWidth = 8 * scale
  ctx.beginPath()
  ctx.arc(0, 0, sw.radius, 0, Math.PI * 2)
  ctx.stroke()
  
  ctx.strokeStyle = '#654321'
  ctx.lineWidth = 6 * scale
  ctx.beginPath()
  ctx.arc(0, 0, sw.radius - 15 * scale, 0, Math.PI * 2)
  ctx.stroke()
  
  ctx.fillStyle = '#555555'
  ctx.beginPath()
  ctx.arc(0, 0, sw.centerRadius, 0, Math.PI * 2)
  ctx.fill()

  ctx.strokeStyle = '#666666'
  ctx.lineWidth = 4 * scale
  for (let i = 0; i < 3; i++) {
    const angle = (i * Math.PI * 2) / 3
    ctx.beginPath()
    ctx.moveTo(Math.cos(angle) * sw.centerRadius, Math.sin(angle) * sw.centerRadius)
    ctx.lineTo(Math.cos(angle) * (sw.radius - 10 * scale), Math.sin(angle) * (sw.radius - 10 * scale))
    ctx.stroke()
  }

  // 绘制CHERY车标（随方向盘旋转）
  // 绘制车标外圈
  ctx.fillStyle = '#C8102E' // 奇瑞红色
  ctx.beginPath()
  ctx.arc(0, 0, sw.centerRadius * 0.85, 0, Math.PI * 2)
  ctx.fill()

  // 绘制车标内圈（银色边框）
  ctx.strokeStyle = '#CCCCCC'
  ctx.lineWidth = 2 * scale
  ctx.beginPath()
  ctx.arc(0, 0, sw.centerRadius * 0.85, 0, Math.PI * 2)
  ctx.stroke()

  // 绘制CHERY文字
  ctx.fillStyle = '#FFFFFF'
  ctx.font = `bold ${8 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText('CHERY', 0, 0)

  ctx.restore()
  
  ctx.fillStyle = '#fff'
  ctx.font = `bold ${16 * cockpit.scale}px Arial`
  ctx.textAlign = 'center'
  ctx.fillText('方向盘', x, y + sw.radius + 25 * cockpit.scale)
}

// 移除中控屏绘制函数

function drawBrakePedal() {
  if (!ctx) return
  const pedal = cockpit.brakePedal
  const scale = cockpit.scale
  const maxOffset = 30 * scale
  const offsetY = (brakePedalDepth.value / 100) * maxOffset
  const height = pedal.height - offsetY * 0.3
  
  ctx.fillStyle = '#444444'
  ctx.fillRect(pedal.x - 5 * scale, pedal.y + height - 10 * scale, 10 * scale, 30 * scale)
  
  if (brakePedalType.value === 'hard') {
    ctx.fillStyle = '#cc4444'
  } else if (brakePedalType.value === 'gentle') {
    ctx.fillStyle = '#cc8844'
  } else {
    ctx.fillStyle = '#555555'
  }
  ctx.fillRect(pedal.x - pedal.width / 2, pedal.y + offsetY, pedal.width, height)
  
  ctx.fillStyle = brakePedalType.value === 'hard' ? '#ff6666' : (brakePedalType.value === 'gentle' ? '#ffaa66' : '#666666')
  ctx.fillRect(pedal.x - pedal.width / 2 + 5 * scale, pedal.y + offsetY + 5 * scale, 
               pedal.width - 10 * scale, height - 10 * scale)
  
  ctx.fillStyle = '#fff'
  ctx.font = `bold ${16 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.fillText('刹车踏板', pedal.x, pedal.y + height + 35 * scale)
}

function drawThrottlePedal() {
  if (!ctx) return
  const pedal = cockpit.throttlePedal
  const scale = cockpit.scale
  const maxOffset = 30 * scale
  const offsetY = (throttlePedalDepth.value / 100) * maxOffset
  const height = pedal.height - offsetY * 0.3
  
  ctx.fillStyle = '#444444'
  ctx.fillRect(pedal.x - 5 * scale, pedal.y + height - 10 * scale, 10 * scale, 30 * scale)
  
  if (throttlePedalType.value === 'hard') {
    ctx.fillStyle = '#4acc4a'
  } else if (throttlePedalType.value === 'gentle') {
    ctx.fillStyle = '#4a7c59'
  } else {
    ctx.fillStyle = '#3a6a49'
  }
  ctx.fillRect(pedal.x - pedal.width / 2, pedal.y + offsetY, pedal.width, height)
  
  ctx.fillStyle = throttlePedalType.value === 'hard' ? '#6aff6a' : (throttlePedalType.value === 'gentle' ? '#5a9c6a' : '#4a8a5a')
  ctx.fillRect(pedal.x - pedal.width / 2 + 5 * scale, pedal.y + offsetY + 5 * scale, 
               pedal.width - 10 * scale, height - 10 * scale)
  
  ctx.fillStyle = '#fff'
  ctx.font = `bold ${16 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.fillText('油门踏板', pedal.x, pedal.y + height + 35 * scale)
}

function drawLightLever() {
  if (!ctx) return
  const lever = cockpit.lightLever
  const scale = cockpit.scale
  let currentAngle = Math.PI
  if (lightState.value === 1) {
    currentAngle = -Math.PI / 2
  } else if (lightState.value === 2) {
    currentAngle = Math.PI / 2
  }
  
  // 绘制可点击区域提示（半透明圆圈）- PC和触摸设备都显示
  const hitRadius = isTouchDevice.value 
    ? 35 * scale * touchHitAreaMultiplier 
    : 35 * scale
  ctx.fillStyle = 'rgba(64, 158, 255, 0.15)'
  ctx.beginPath()
  ctx.arc(lever.x, lever.y, hitRadius, 0, Math.PI * 2)
  ctx.fill()
  ctx.strokeStyle = 'rgba(64, 158, 255, 0.3)'
  ctx.lineWidth = 2 * scale
  ctx.stroke()
  
  // 增大底座
  ctx.fillStyle = '#555555'
  ctx.beginPath()
  ctx.arc(lever.x, lever.y, 12 * scale, 0, Math.PI * 2)
  ctx.fill()
  
  // 增大拨杆线条
  ctx.strokeStyle = '#888888'
  ctx.lineWidth = 6 * scale
  ctx.beginPath()
  ctx.moveTo(lever.x, lever.y)
  ctx.lineTo(lever.x + Math.cos(currentAngle) * lever.length, lever.y + Math.sin(currentAngle) * lever.length)
  ctx.stroke()
  
  const leverEndX = lever.x + Math.cos(currentAngle) * lever.length
  const leverEndY = lever.y + Math.sin(currentAngle) * lever.length
  
  // 绘制可点击区域提示 - 按钮区域
  const buttonHitRadius = isTouchDevice.value 
    ? 20 * scale * touchHitAreaMultiplier 
    : 20 * scale
  ctx.fillStyle = 'rgba(255, 68, 68, 0.15)'
  ctx.beginPath()
  ctx.arc(leverEndX, leverEndY, buttonHitRadius, 0, Math.PI * 2)
  ctx.fill()
  ctx.strokeStyle = 'rgba(255, 68, 68, 0.3)'
  ctx.lineWidth = 2 * scale
  ctx.stroke()
  
  // 增大拨杆头部（作为按钮）
  // 点击效果：按钮按下时改变颜色和大小
  const buttonRadius = wiperButtonClicked.value ? 10 * scale : 12 * scale
  const buttonColor = wiperButtonClicked.value 
    ? '#ff4444'  // 点击时变为亮红色
    : (lightState.value === 0 ? '#999999' : (lightState.value === 1 ? '#ffaa00' : '#00aaff'))
  
  ctx.fillStyle = buttonColor
  ctx.beginPath()
  ctx.arc(leverEndX, leverEndY, buttonRadius, 0, Math.PI * 2)
  ctx.fill()
  
  // 添加边框（点击时边框更明显）
  ctx.strokeStyle = wiperButtonClicked.value ? '#ffffff' : '#333333'
  ctx.lineWidth = wiperButtonClicked.value ? 3 * scale : 2 * scale
  ctx.stroke()
  
  // 在按钮上绘制雨刷图标或文字提示
  ctx.fillStyle = wiperButtonClicked.value ? '#ffffff' : '#ffffff'
  ctx.font = `bold ${10 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText('雨刷', leverEndX, leverEndY)
  
  ctx.fillStyle = '#fff'
  ctx.font = `bold ${14 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'alphabetic'
  ctx.fillText('灯光拨杆', lever.x, lever.y + lever.length + 35 * scale)
}

function drawGearLever() {
  if (!ctx) return
  const lever = cockpit.gearLever
  const scale = cockpit.scale
  let currentAngle = 0
  if (gearState.value === 1) {
    currentAngle = -Math.PI / 2
  } else if (gearState.value === 2) {
    currentAngle = Math.PI / 2
  }
  
  const leverEndX = lever.x + Math.cos(currentAngle) * lever.length
  const leverEndY = lever.y + Math.sin(currentAngle) * lever.length
  
  // 绘制可点击区域提示 - PC和触摸设备都显示
  // 拨杆底座区域
  const leverBaseRadius = isTouchDevice.value 
    ? 30 * scale * touchHitAreaMultiplier 
    : 30 * scale
  ctx.fillStyle = 'rgba(64, 158, 255, 0.15)'
  ctx.beginPath()
  ctx.arc(lever.x, lever.y, leverBaseRadius, 0, Math.PI * 2)
  ctx.fill()
  ctx.strokeStyle = 'rgba(64, 158, 255, 0.3)'
  ctx.lineWidth = 2 * scale
  ctx.stroke()
  
  // 按钮区域
  const buttonHitRadius = isTouchDevice.value 
    ? 20 * scale * touchHitAreaMultiplier 
    : 20 * scale
  ctx.fillStyle = 'rgba(255, 68, 68, 0.15)'
  ctx.beginPath()
  ctx.arc(leverEndX, leverEndY, buttonHitRadius, 0, Math.PI * 2)
  ctx.fill()
  ctx.strokeStyle = 'rgba(255, 68, 68, 0.3)'
  ctx.stroke()
  
  // 拨杆线条区域（绘制一个粗线条表示可点击区域）
  const lineThreshold = isTouchDevice.value 
    ? 25 * scale * touchHitAreaMultiplier 
    : 25 * scale
  ctx.strokeStyle = 'rgba(64, 158, 255, 0.2)'
  ctx.lineWidth = lineThreshold * 2
  ctx.beginPath()
  ctx.moveTo(lever.x, lever.y)
  ctx.lineTo(leverEndX, leverEndY)
  ctx.stroke()
  
  // 增大底座
  ctx.fillStyle = '#555555'
  ctx.beginPath()
  ctx.arc(lever.x, lever.y, 14 * scale, 0, Math.PI * 2)
  ctx.fill()
  
  // 增大拨杆线条
  ctx.strokeStyle = '#888888'
  ctx.lineWidth = 7 * scale
  ctx.beginPath()
  ctx.moveTo(lever.x, lever.y)
  ctx.lineTo(leverEndX, leverEndY)
  ctx.stroke()
  
  const buttonX = leverEndX
  const buttonY = leverEndY
  const buttonRadius = 12 * scale
  
  // 按钮颜色根据状态变化
  if (gearState.value === 3) {
    ctx.fillStyle = '#ff4444'
  } else if (gearState.value === 1) {
    ctx.fillStyle = '#ffaa00'
  } else if (gearState.value === 2) {
    ctx.fillStyle = '#00aaff'
  } else {
    ctx.fillStyle = '#8B4513'
  }
  ctx.beginPath()
  ctx.arc(buttonX, buttonY, buttonRadius, 0, Math.PI * 2)
  ctx.fill()
  
  ctx.strokeStyle = '#333333'
  ctx.lineWidth = 3 * scale
  ctx.stroke()
  
  if (gearState.value === 3) {
    ctx.fillStyle = '#ffffff'
    ctx.font = `bold ${14 * scale}px Arial`
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText('P', buttonX, buttonY)
  }
  
  // 档位指示器
  ctx.fillStyle = '#222222'
  ctx.fillRect(lever.x - 40 * scale, lever.y + lever.length + 10 * scale, 80 * scale, 30 * scale)
  ctx.fillStyle = '#00ff00'
  ctx.font = `bold ${20 * scale}px Arial`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText(gearStatusText.value, lever.x, lever.y + lever.length + 25 * scale)
  
  ctx.fillStyle = '#fff'
  ctx.font = `bold ${14 * scale}px Arial`
  ctx.fillText('档位拨杆', lever.x, lever.y + lever.length + 50 * scale)
}

function drawCockpitBackground() {
  if (!ctx) return
  
  // 简化背景，只绘制渐变背景
  const gradient = ctx.createLinearGradient(0, 0, 0, canvasRef.value?.height || 0)
  gradient.addColorStop(0, '#2a2a2a')
  gradient.addColorStop(1, '#1a1a1a')
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, canvasRef.value?.width || 0, canvasRef.value?.height || 0)
}

function draw() {
  if (!canvasRef.value || !ctx) return
  
  ctx.fillStyle = '#6a6a6a'
  ctx.fillRect(0, 0, canvasRef.value.width, canvasRef.value.height)
  
  updateCockpitLayout()
  
  // 应用缩放变换
  ctx.save()
  const centerX = canvasRef.value.width / 2
  const centerY = canvasRef.value.height / 2
  ctx.translate(centerX, centerY)
  ctx.scale(zoomScale.value, zoomScale.value)
  ctx.translate(-centerX, -centerY)
  
  drawCockpitBackground()
  drawSteeringWheel()
  drawGearLever()
  drawLightLever()
  drawBrakePedal()
  drawThrottlePedal()
  
  ctx.restore()
  
  if (!isDragging.value) {
    // 自动回弹：当角度很小时直接设为0，避免一直跳变
    if (Math.abs(steeringAngle.value) < 0.01) {
      steeringAngle.value = 0
    } else {
      steeringAngle.value *= 0.95
    }
  }
  
  animationFrameId = requestAnimationFrame(draw)
}

// 工具函数
function getMousePos(event: MouseEvent | TouchEvent) {
  if (!canvasRef.value) return { x: 0, y: 0 }
  const rect = canvasRef.value.getBoundingClientRect()
  let clientX = 0
  let clientY = 0
  
  if (event instanceof MouseEvent) {
    clientX = event.clientX
    clientY = event.clientY
  } else {
    clientX = event.touches[0].clientX
    clientY = event.touches[0].clientY
  }
  
  // 转换为canvas坐标
  let x = clientX - rect.left
  let y = clientY - rect.top
  
  // 考虑缩放变换：将屏幕坐标转换为缩放后的坐标
  const centerX = canvasRef.value.width / 2
  const centerY = canvasRef.value.height / 2
  x = (x - centerX) / zoomScale.value + centerX
  y = (y - centerY) / zoomScale.value + centerY
  
  return { x, y }
}

function isPointInCircle(x: number, y: number, centerX: number, centerY: number, radius: number) {
  const dx = x - centerX
  const dy = y - centerY
  return dx * dx + dy * dy <= radius * radius
}

function isPointInRect(x: number, y: number, rectX: number, rectY: number, width: number, height: number) {
  return x >= rectX - width / 2 && x <= rectX + width / 2 &&
         y >= rectY && y <= rectY + height
}

function isPointNearLine(x: number, y: number, x1: number, y1: number, x2: number, y2: number, threshold = 10) {
  const A = x - x1
  const B = y - y1
  const C = x2 - x1
  const D = y2 - y1
  const dot = A * C + B * D
  const lenSq = C * C + D * D
  const param = lenSq !== 0 ? dot / lenSq : -1
  const xx = param < 0 ? x1 : param > 1 ? x2 : x1 + param * C
  const yy = param < 0 ? y1 : param > 1 ? y2 : y1 + param * D
  const dx = x - xx
  const dy = y - yy
  // 触摸设备使用更大的阈值
  const adjustedThreshold = isTouchDevice.value ? threshold * touchHitAreaMultiplier : threshold
  return dx * dx + dy * dy < adjustedThreshold * adjustedThreshold
}

// 事件处理
function handleMouseDown(event: Event) {
  const mouseOrTouchEvent = event as MouseEvent | TouchEvent
  mouseOrTouchEvent.preventDefault()
  const pos = getMousePos(mouseOrTouchEvent)
  const sw = cockpit.steeringWheel
  const brakePedal = cockpit.brakePedal
  const throttlePedal = cockpit.throttlePedal
  const gearLever = cockpit.gearLever
  
  if (isPointInCircle(pos.x, pos.y, sw.x, sw.y, sw.radius + 10 * cockpit.scale)) {
    isDragging.value = true
    dragStartX.value = pos.x
    dragStartAngle.value = steeringAngle.value
    lastMouseX.value = pos.x  // 记录上一次鼠标位置
  } else if (isPointInRect(pos.x, pos.y, brakePedal.x, brakePedal.y, brakePedal.width, brakePedal.height)) {
    brakePedalDragging.value = true
    brakePressed.value = true
    brakePedalStartY.value = pos.y
    brakePedalStartTime.value = Date.now()
    brakePedalDepth.value = 0
    brakePedalType.value = 'none'
  } else if (isPointInRect(pos.x, pos.y, throttlePedal.x, throttlePedal.y, throttlePedal.width, throttlePedal.height)) {
    throttlePedalDragging.value = true
    throttlePressed.value = true
    throttlePedalStartY.value = pos.y
    throttlePedalStartTime.value = Date.now()
    throttlePedalDepth.value = 0
    throttlePedalType.value = 'none'
  } else {
    // 灯光拨杆：检测点击位置
    const lightLever = cockpit.lightLever
    const lightScale = cockpit.scale
    let lightCurrentAngle = Math.PI
    if (lightState.value === 1) {
      lightCurrentAngle = -Math.PI / 2
    } else if (lightState.value === 2) {
      lightCurrentAngle = Math.PI / 2
    }
    
    const lightLeverEndX = lightLever.x + Math.cos(lightCurrentAngle) * lightLever.length
    const lightLeverEndY = lightLever.y + Math.sin(lightCurrentAngle) * lightLever.length
    
    // 按钮区域：触摸设备使用更大的点击区域
    const lightButtonRadius = isTouchDevice.value 
      ? 20 * lightScale * touchHitAreaMultiplier 
      : 20 * lightScale
    // 拨杆底座区域：触摸设备使用更大的点击区域
    const lightLeverRadius = isTouchDevice.value 
      ? 35 * lightScale * touchHitAreaMultiplier 
      : 35 * lightScale
    
    // 先检测是否点击了按钮
    if (isPointInCircle(pos.x, pos.y, lightLeverEndX, lightLeverEndY, lightButtonRadius)) {
      // 点击按钮：触发雨刷
      wiperButtonClicked.value = true
      emit('serialCommand', 'LEFT_MOTOR_BUTTON_WIPERS_ON')
      // 200ms后恢复按钮状态
      setTimeout(() => {
        wiperButtonClicked.value = false
      }, 200)
    } else if (isPointInCircle(pos.x, pos.y, lightLever.x, lightLever.y, lightLeverRadius)) {
      // 点击拨杆底座：触发转向灯
      lightLeverDragging.value = true
      if (pos.y < lightLever.y) {
        lightState.value = 1
        emit('serialCommand', 'LEFT_MOTOR_LEVER_RIGHT_LIGHT_ON')
      } else {
        lightState.value = 2
        emit('serialCommand', 'LEFT_MOTOR_LEVER_LEFT_LIGHT_ON')
      }
    } else {
      // 档位拨杆：增大点击区域
      const lever = gearLever
      const scale = cockpit.scale
      let currentAngle = 0
      if (gearState.value === 1) {
        currentAngle = -Math.PI / 2
      } else if (gearState.value === 2) {
        currentAngle = Math.PI / 2
      }
      
      const leverEndX = lever.x + Math.cos(currentAngle) * lever.length
      const leverEndY = lever.y + Math.sin(currentAngle) * lever.length
      // 按钮区域：触摸设备使用更大的点击区域
      const buttonRadius = isTouchDevice.value 
        ? 20 * scale * touchHitAreaMultiplier 
        : 20 * scale
      // 拨杆底座区域：触摸设备使用更大的点击区域
      const leverBaseRadius = isTouchDevice.value 
        ? 30 * scale * touchHitAreaMultiplier 
        : 30 * scale
      // 拨杆线条区域：触摸设备使用更大的阈值
      const lineThreshold = isTouchDevice.value 
        ? 25 * scale * touchHitAreaMultiplier 
        : 25 * scale
      
      if (isPointInCircle(pos.x, pos.y, leverEndX, leverEndY, buttonRadius)) {
        gearState.value = 3
        emit('serialCommand', 'RIGHT_MOTOR_BOTTOM_P')
      } else if (isPointInCircle(pos.x, pos.y, lever.x, lever.y, leverBaseRadius) ||
                 isPointNearLine(pos.x, pos.y, lever.x, lever.y, leverEndX, leverEndY, lineThreshold)) {
        gearLeverDragging.value = true
        if (pos.y < lever.y) {
          gearState.value = 1
          emit('serialCommand', 'RIGHT_MOTOR_LEVER_R')
        } else {
          gearState.value = 2
          emit('serialCommand', 'RIGHT_MOTOR_LEVER_D')
        }
      }
    }
  }
}

function handleMouseMove(event: Event) {
  if (!isDragging.value && !brakePedalDragging.value && !throttlePedalDragging.value) {
    return
  }
  const mouseOrTouchEvent = event as MouseEvent | TouchEvent
  mouseOrTouchEvent.preventDefault()
  const pos = getMousePos(mouseOrTouchEvent)
  
  if (isDragging.value) {
    // 使用鼠标移动的相对增量，而不是绝对位置
    const deltaX = pos.x - lastMouseX.value
    steeringAngle.value += deltaX * 0.02  // 提高灵敏度从0.01到0.02
    // 允许正负360度旋转（2π弧度）
    steeringAngle.value = Math.max(-Math.PI * 2, Math.min(Math.PI * 2, steeringAngle.value))
    // 更新上一次鼠标位置
    lastMouseX.value = pos.x
  }
  
  if (brakePedalDragging.value) {
    const deltaY = pos.y - brakePedalStartY.value
    const maxDrag = 80 * cockpit.scale
    brakePedalDepth.value = Math.min(100, Math.max(0, (deltaY / maxDrag) * 100))
    
    const dragTime = Date.now() - brakePedalStartTime.value
    const dragSpeed = brakePedalDepth.value / (dragTime / 1000)
    
    if (brakePedalDepth.value > 20) {
      if (dragSpeed > 50 || dragTime < 200) {
        brakePedalType.value = 'hard'
      } else {
        brakePedalType.value = 'gentle'
      }
    }
  }
  
  if (throttlePedalDragging.value) {
    const deltaY = pos.y - throttlePedalStartY.value
    const maxDrag = 80 * cockpit.scale
    throttlePedalDepth.value = Math.min(100, Math.max(0, (deltaY / maxDrag) * 100))
    
    const dragTime = Date.now() - throttlePedalStartTime.value
    const dragSpeed = throttlePedalDepth.value / (dragTime / 1000)
    
    if (throttlePedalDepth.value > 20) {
      if (dragSpeed > 50 || dragTime < 200) {
        throttlePedalType.value = 'hard'
      } else {
        throttlePedalType.value = 'gentle'
      }
    }
  }
}

function handleMouseUp(event?: Event) {
  if (event) {
    const mouseOrTouchEvent = event as MouseEvent | TouchEvent
    mouseOrTouchEvent.preventDefault()
  }
  
  if (isDragging.value) {
    isDragging.value = false
  }
  if (brakePedalDragging.value) {
    brakePedalDragging.value = false
    brakePressed.value = false
    // 在松开时发送刹车命令，添加持续时间后缀
    if (brakePedalType.value === 'hard') {
      emit('serialCommand', `BOTTOM_MOTOR_HARD_BRAKE_${brakeDuration.value}`)
    } else if (brakePedalType.value === 'gentle') {
      emit('serialCommand', `BOTTOM_MOTOR_SOFT_BRAKE_${brakeDuration.value}`)
    }
    setTimeout(() => {
      brakePedalDepth.value = 0
      brakePedalType.value = 'none'
    }, 100)
  }
  if (throttlePedalDragging.value) {
    throttlePedalDragging.value = false
    throttlePressed.value = false
    setTimeout(() => {
      throttlePedalDepth.value = 0
      throttlePedalType.value = 'none'
    }, 100)
  }
  if (lightLeverDragging.value) {
    lightLeverDragging.value = false
    lightState.value = 0
  }
  if (gearLeverDragging.value && gearState.value !== 3) {
    gearLeverDragging.value = false
    gearState.value = 0
  }
}

// 发送串口命令
const emit = defineEmits<{
  serialCommand: [command: string]
}>()

// 滚轮缩放处理
function handleWheel(event: WheelEvent) {
  event.preventDefault()
  
  const delta = event.deltaY > 0 ? -zoomStep : zoomStep
  zoomScale.value = Math.max(minZoom, Math.min(maxZoom, zoomScale.value + delta))
}

// 计算两点之间的距离
function getDistance(touch1: Touch, touch2: Touch): number {
  const dx = touch1.clientX - touch2.clientX
  const dy = touch1.clientY - touch2.clientY
  return Math.sqrt(dx * dx + dy * dy)
}

// 触摸手势缩放处理
function handleTouchStartForZoom(event: TouchEvent) {
  if (event.touches.length === 2) {
    isPinching.value = true
    pinchStartDistance.value = getDistance(event.touches[0], event.touches[1])
    pinchStartScale.value = zoomScale.value
    event.preventDefault()
  }
}

function handleTouchMoveForZoom(event: TouchEvent) {
  if (isPinching.value && event.touches.length === 2) {
    const currentDistance = getDistance(event.touches[0], event.touches[1])
    const scaleRatio = currentDistance / pinchStartDistance.value
    zoomScale.value = Math.max(minZoom, Math.min(maxZoom, pinchStartScale.value * scaleRatio))
    event.preventDefault()
  }
}

function handleTouchEndForZoom(event: TouchEvent) {
  if (event.touches.length < 2) {
    isPinching.value = false
  }
}

// 窗口大小调整
function resizeCanvas() {
  if (!canvasRef.value) return
  canvasRef.value.width = canvasRef.value.offsetWidth
  canvasRef.value.height = canvasRef.value.offsetHeight
}

// 监听宽度变化
watch(() => props.width, () => {
  resizeCanvas()
})

onMounted(async () => {
  if (!canvasRef.value) return
  ctx = canvasRef.value.getContext('2d')
  resizeCanvas()
  draw()
  
  // 加载刹车持续时间设置
  await loadBrakeDuration()
  
  // 监听刹车持续时间变化事件
  window.addEventListener('brakeDurationChanged', handleBrakeDurationChanged as EventListener)

  // 鼠标事件
  canvasRef.value.addEventListener('mousedown', handleMouseDown as EventListener)
  canvasRef.value.addEventListener('mousemove', handleMouseMove as EventListener)
  canvasRef.value.addEventListener('mouseup', handleMouseUp as EventListener)

  // 在window上添加mousemove和mouseup事件，以便鼠标移出canvas时仍能继续拖动
  window.addEventListener('mousemove', handleMouseMove as EventListener)
  window.addEventListener('mouseup', (e: Event) => {
    if (isDragging.value || brakePedalDragging.value || throttlePedalDragging.value ||
        lightLeverDragging.value || gearLeverDragging.value) {
      handleMouseUp(e)
    }
  })

  // 触摸事件（交互）
  canvasRef.value.addEventListener('touchstart', (e: Event) => {
    const touchEvent = e as TouchEvent
    // 如果是单点触摸，处理交互；如果是两点触摸，处理缩放
    if (touchEvent.touches.length === 1) {
      handleMouseDown(e)
    } else if (touchEvent.touches.length === 2) {
      handleTouchStartForZoom(touchEvent)
    }
  }, { passive: false })
  
  canvasRef.value.addEventListener('touchmove', (e: Event) => {
    const touchEvent = e as TouchEvent
    if (isPinching.value && touchEvent.touches.length === 2) {
      handleTouchMoveForZoom(touchEvent)
    } else if (touchEvent.touches.length === 1 && !isPinching.value) {
      handleMouseMove(e)
    }
  }, { passive: false })
  
  canvasRef.value.addEventListener('touchend', (e: Event) => {
    const touchEvent = e as TouchEvent
    if (touchEvent.touches.length < 2) {
      handleTouchEndForZoom(touchEvent)
    }
    if (touchEvent.touches.length === 0) {
      handleMouseUp(e)
    }
  })
  
  // 滚轮缩放事件
  canvasRef.value.addEventListener('wheel', handleWheel, { passive: false })
  
  window.addEventListener('resize', resizeCanvas)
})

onBeforeUnmount(() => {
  if (animationFrameId) {
    cancelAnimationFrame(animationFrameId)
  }
  
  // 移除刹车持续时间变化事件监听器
  window.removeEventListener('brakeDurationChanged', handleBrakeDurationChanged as EventListener)

  // 移除window上的mousemove和mouseup事件监听器
  window.removeEventListener('mousemove', handleMouseMove as EventListener)

  if (canvasRef.value) {
    canvasRef.value.removeEventListener('mousedown', handleMouseDown as EventListener)
    canvasRef.value.removeEventListener('mousemove', handleMouseMove as EventListener)
    canvasRef.value.removeEventListener('mouseup', handleMouseUp as EventListener)
    canvasRef.value.removeEventListener('touchstart', handleMouseDown as EventListener)
    canvasRef.value.removeEventListener('touchmove', handleMouseMove as EventListener)
    canvasRef.value.removeEventListener('touchend', handleMouseUp as EventListener)
    canvasRef.value.removeEventListener('wheel', handleWheel)
  }
  window.removeEventListener('resize', resizeCanvas)
})
</script>

<style scoped>
.cockpit-container {
  width: 100%;
  height: 100%;
  position: relative;
  background: #000;
}

.cockpit-canvas {
  width: 100%;
  height: 100%;
  display: block;
  cursor: pointer;
}

.cockpit-info {
  position: absolute;
  top: 50%;
  right: 10px;
  transform: translateY(-50%);
  color: white;
  background: rgba(0, 0, 0, 0.7);
  padding: 10px;
  border-radius: 8px;
  font-size: 12px;
  z-index: 100;
  line-height: 1.6;
  text-align: left;
}

.cockpit-info .status {
  color: #FFC107;
  font-weight: bold;
}
</style>
