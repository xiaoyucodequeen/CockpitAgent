<template>
    <div class="auto-annotation-container">
      <!-- 列表视图 -->
      <div v-if="viewMode === 'list'" class="annotation-list-view">
        <PageHeader title="自动标注" :icon="PriceTag">
          <el-button type="primary" @click="handleAddAnnotation" class="add-btn">
            <el-icon><Plus /></el-icon>
            <span>添加标注</span>
          </el-button>
        </PageHeader>
        <div class="record-count" v-if="totalCount > 0">
          共 {{ totalCount }} 条记录
        </div>
        <div class="list-content">
          <el-table
            :data="annotationList"
            style="width: 100%"
            v-loading="isLoadingList"
            :empty-text="'暂无标注记录，点击上方按钮添加标注'"
            class="annotation-table"
            stripe
            :row-class-name="tableRowClassName"
          >
            <el-table-column prop="id" label="ID" width="80" align="center">
              <template #default="scope">
                <span class="id-badge">{{ scope.row.id }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="page_name" label="页面名称" min-width="200">
              <template #default="scope">
                <div class="page-name-cell">
                  <span class="page-icon">📄</span>
                  <span class="page-name-text">{{ scope.row.page_name || '未命名页面' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="page_description" label="页面特征" min-width="180">
              <template #default="scope">
                <div class="page-description-cell">
                  <span class="description-icon">🎨</span>
                  <span class="description-text">{{ scope.row.page_description || '-' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="environment" label="环境" width="100" align="center">
              <template #default="scope">
                <el-tag :type="scope.row.environment === 'prod' ? 'danger' : 'success'" size="small">
                  {{ scope.row.environment === 'prod' ? '生产' : '开发' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="标注数量" width="140" align="center">
              <template #default="scope">
                <span class="count-badge">
                  <span class="count-icon">🏷️</span>
                  <span class="count-value">{{ scope.row.bboxes_count || 0 }}</span>
                  <span class="count-unit">个</span>
                </span>
              </template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="200">
              <template #default="scope">
                <div class="time-cell">
                  <span class="time-icon">🕐</span>
                  <span class="time-text">{{ formatDate(scope.row.created_at) }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="220" align="center" fixed="right">
              <template #default="scope">
                <div class="action-buttons">
                  <el-button 
                    size="small" 
                    type="primary" 
                    @click="handleViewAnnotation(scope.row.id)"
                    class="action-btn view-btn"
                  >
                    <span class="btn-icon">👁️</span>
                    <span>查看</span>
                  </el-button>
                  <el-button 
                    size="small" 
                    type="danger" 
                    @click="handleDeleteAnnotation(scope.row.id)"
                    class="action-btn delete-btn"
                  >
                    <span class="btn-icon">🗑️</span>
                    <span>删除</span>
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>

          <!-- 分页组件 -->
          <div class="pagination-container" v-if="totalCount > 0">
            <el-pagination
              v-model:current-page="currentPage"
              v-model:page-size="pageSize"
              :page-sizes="[10, 20, 50, 100]"
              :total="totalCount"
              layout="total, sizes, prev, pager, next, jumper"
              @current-change="handlePageChange"
              @size-change="handleSizeChange"
            />
          </div>
        </div>
      </div>

      <!-- 查看详情视图 -->
      <div v-else-if="viewMode === 'view'" class="annotation-view-view">
        <div class="annotation-header">
          <div class="header-left">
            <h2>查看标注详情</h2>
            <div v-if="viewingAnnotation" class="annotation-info-bar">
              <div class="info-item">
                <span class="info-label">标注数量：</span>
                <span class="info-value">{{ detailBboxes.length }} 个</span>
              </div>
              <div class="info-item">
                <span class="info-label">创建时间：</span>
                <span class="info-value">{{ formatDate(viewingAnnotation.created_at) }}</span>
              </div>
              <div class="info-item">
                <span class="info-label">页面名称：</span>
                <el-input
                  v-model="viewingAnnotation.page_name"
                  size="small"
                  class="page-name-input"
                />
              </div>
              <div class="info-item">
                <span class="info-label">页面特征：</span>
                <el-input
                  v-model="viewingAnnotation.page_description"
                  size="small"
                  class="page-description-input"
                  placeholder="不超过100个字"
                  maxlength="100"
                  show-word-limit
                />
              </div>
            </div>
          </div>
          <div class="header-controls">
            <el-button @click="handleBackToList">
              <span class="btn-icon">←</span>
              <span class="btn-text">返回列表</span>
            </el-button>
            <el-button 
              :type="isAddingBbox ? 'success' : 'default'" 
              @click="toggleAddBboxMode"
            >
              {{ isAddingBbox ? '取消添加' : '添加标注' }}
            </el-button>
            <el-button @click="handleDeleteDetailBbox" :disabled="!detailSelectedBboxId" type="danger">
              删除选中
            </el-button>
            <el-button type="primary" @click="handleSaveDetailAnnotation" :loading="isSavingDetail">
              保存修改
            </el-button>
          </div>
        </div>

        <div class="annotation-content" v-if="viewingAnnotation">
          <div class="detail-info-section" v-if="viewingAnnotation.notes">
            <p><strong>备注：</strong>{{ viewingAnnotation.notes }}</p>
          </div>
          <div
            class="camera-image-wrapper"
            :class="{ 'adding-bbox-mode': isAddingBbox }"
            @mousemove="handleDetailMouseMove"
            @mousedown="handleDetailImageMouseDown"
            @mouseup="handleDetailMouseUp"
            @mouseleave="handleDetailMouseLeave"
            ref="detailImageWrapper"
          >
            <!-- 图片包裹容器：使用绝对定位确保图片和overlay完全重合 -->
            <div class="image-container" ref="imageContainer">
              <div
                class="image-wrapper"
                ref="imageWrapper"
                :style="imageWrapperStyle"
              >
                <img
                  v-if="viewingAnnotation.image_data"
                  :src="`data:image/jpeg;base64,${viewingAnnotation.image_data}`"
                  alt="标注图片"
                  class="camera-image"
                  ref="detailImage"
                  @load="handleDetailImageLoad"
                  :style="imageStyle"
                />

                <!-- Bbox overlay - 与图片在同一个wrapper中，简单覆盖 -->
                <div class="bbox-overlay" v-if="detailBboxes.length > 0 || (isAddingBbox && creatingBbox)" ref="bboxOverlay">
                  <!-- 正在创建的bbox预览 -->
                  <div
                    v-if="isAddingBbox && creatingBbox"
                    class="bbox-box creating-bbox"
                    :style="getDetailBboxStyle(creatingBbox)"
                  ></div>

                  <!-- 已有的bbox -->
                  <div
                    v-for="bbox in detailBboxes"
                    :key="bbox.id"
                    class="bbox-box"
                    :class="{ 'bbox-selected': detailSelectedBboxId === bbox.id }"
                    :style="getDetailBboxStyle(bbox)"
                    @mousedown.stop="handleDetailBboxMouseDown($event, bbox.id)"
                  >
                    <!-- 标签 -->
                    <div
                      class="bbox-label"
                      :style="getDetailLabelStyle(bbox)"
                      @dblclick.stop="handleDetailEditLabel(bbox.id)"
                    >
                      <span v-if="!bbox.editing">{{ bbox.component_name }}</span>
                      <el-input
                        v-else
                        v-model="bbox.component_name"
                        size="small"
                        @blur="handleDetailLabelBlur(bbox.id)"
                        @keyup.enter="handleDetailLabelBlur(bbox.id)"
                        :ref="(el) => setDetailLabelInputRef(el, bbox.id)"
                        class="label-input"
                      />
                    </div>

                    <!-- 调整大小的控制点 -->
                    <div
                      v-if="detailSelectedBboxId === bbox.id"
                      class="bbox-resize-handle"
                      :class="`resize-${handle}`"
                      v-for="handle in ['nw', 'ne', 'sw', 'se', 'n', 's', 'e', 'w']"
                      :key="handle"
                      :style="getDetailResizeHandleStyle(bbox, handle)"
                      @mousedown.stop="handleDetailResizeMouseDown($event, bbox.id, handle)"
                    ></div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 标注工具视图 -->
      <div v-else-if="viewMode === 'editor'" class="annotation-editor-view">
        <div class="annotation-header">
          <div class="header-left">
            <h2>自动标注工具</h2>
            <div v-if="pageName" class="page-info-display">
              <div class="page-info-item">
                <span class="info-label">页面名称：</span>
                <span class="info-value">{{ pageName }}</span>
              </div>
              <div v-if="pageDescription" class="page-info-item">
                <span class="info-label">页面特征：</span>
                <span class="info-value">{{ pageDescription }}</span>
              </div>
            </div>
          </div>
          <div class="header-controls">
            <el-button @click="handleBackToList">
              <span class="btn-icon">←</span>
              <span class="btn-text">返回列表</span>
            </el-button>
          <el-button 
            type="primary" 
            :loading="isAnnotating"
            :disabled="!frameSrc"
            @click="handleAutoAnnotate"
          >
            <span class="btn-icon">🤖</span>
            <span class="btn-text">自动标注</span>
          </el-button>
          <el-button 
            type="success" 
            :disabled="bboxes.length === 0 || isSaving"
            :loading="isSaving"
            @click="handleSaveAnnotation"
          >
            <span class="btn-icon">💾</span>
            <span class="btn-text">保存标注</span>
          </el-button>
          <el-button 
            type="warning" 
            :disabled="bboxes.length === 0"
            @click="handleClearAll"
          >
            <span class="btn-icon">🗑️</span>
            <span class="btn-text">清除所有</span>
          </el-button>
          </div>
        </div>
  
        <div class="annotation-content">
        <div 
          class="camera-image-wrapper"
          ref="cameraImageWrapper"
          @mousemove="handleMouseMove"
          @mouseup="handleMouseUp"
          @mouseleave="handleMouseLeave"
        >
          <img
            v-if="frameSrc"
            :src="frameSrc"
            alt="Camera Feed"
            class="camera-image"
            ref="cameraImage"
            draggable="false"
            @dragstart.prevent
            @load="updateImageDisplaySize"
          />
          <div v-else class="no-video">
            <p>等待视频流...</p>
          </div>
  
          <!-- Bbox overlay -->
          <div class="bbox-overlay" ref="bboxOverlay">
            <div
              v-for="(bbox, index) in bboxes"
              :key="bbox.id"
              class="bbox-box"
              :class="{ 'bbox-selected': selectedBboxId === bbox.id }"
              :style="getBboxStyle(bbox)"
              @mousedown.stop="handleBboxMouseDown($event, bbox.id, index)"
            >
              <!-- 标签 -->
              <div 
                class="bbox-label"
                :style="getLabelStyle(bbox)"
                @dblclick.stop="handleEditLabel(bbox.id)"
              >
                <span v-if="!bbox.editing">{{ bbox.component_name }}</span>
                <el-input
                  v-else
                  v-model="bbox.component_name"
                  size="small"
                  @blur="handleLabelBlur(bbox.id)"
                  @keyup.enter="handleLabelBlur(bbox.id)"
                  :ref="(el) => setLabelInputRef(el, bbox.id)"
                  class="label-input"
                />
              </div>
  
              <!-- 调整大小的控制点 -->
              <div
                v-if="selectedBboxId === bbox.id"
                class="bbox-resize-handle"
                :class="`resize-${handle}`"
                v-for="handle in ['nw', 'ne', 'sw', 'se', 'n', 's', 'e', 'w']"
                :key="handle"
                :style="getResizeHandleStyle(bbox, handle)"
                @mousedown.stop="handleResizeMouseDown($event, bbox.id, handle)"
              ></div>
            </div>
          </div>
        </div>
        </div>
      </div>
    </div>
  </template>
  
  <script setup lang="ts">
  import { ref, onMounted, onBeforeUnmount, nextTick, watch, computed } from 'vue'
  import { ElButton, ElInput, ElMessage, ElMessageBox, ElLoading, ElTable, ElTableColumn, ElIcon, ElPagination, ElTag } from 'element-plus'
  import PageHeader from '@/components/PageHeader.vue'
  import { PriceTag, Plus } from '@element-plus/icons-vue'
  import { WS_URL, API_ENDPOINTS, getApiUrl } from '@/config/api'
  
  // 视图模式：'list' 列表视图, 'editor' 标注工具视图, 'view' 查看详情视图
  const viewMode = ref<'list' | 'editor' | 'view'>('list')
  
  // 列表相关
  const annotationList = ref<Array<{
    id: number
    page_name: string
    page_description?: string
    bboxes_count: number
    environment: string
    created_at: string
    updated_at: string
  }>>([])
  const isLoadingList = ref(false)

  // 分页相关
  const currentPage = ref(1)
  const pageSize = ref(20)
  const totalCount = ref(0)
  const totalPages = ref(0)
  
  // 查看详情相关
  const viewingAnnotation = ref<any>(null)
  
  // 响应式数据
  const ws = ref<WebSocket | null>(null)
  const frameSrc = ref('')
  const bboxes = ref<Array<{
    id: string
    x1: number
    y1: number
    x2: number
    y2: number
    component_name: string
    editing?: boolean
  }>>([])
  const selectedBboxId = ref<string | null>(null)
  const isAnnotating = ref(false)
  const isSaving = ref(false)
  const pageName = ref<string>('')
  const pageDescription = ref<string>('')
  
  // 模板引用
  const cameraImage = ref<HTMLImageElement | null>(null)
  const cameraImageWrapper = ref<HTMLDivElement | null>(null)
  const labelInputRefs = ref<Map<string, InstanceType<typeof ElInput>>>(new Map())
  
  // 详情视图相关
  const detailImage = ref<HTMLImageElement | null>(null)
  const detailImageWrapper = ref<HTMLDivElement | null>(null)
  const imageContainer = ref<HTMLDivElement | null>(null)
  const imageWrapper = ref<HTMLDivElement | null>(null)
  const bboxOverlay = ref<HTMLDivElement | null>(null)
  const detailImageSize = ref<{ width: number; height: number; offsetX: number; offsetY: number }>({
    width: 0,
    height: 0,
    offsetX: 0,
    offsetY: 0
  })
  const detailBboxes = ref<Array<{
    id: string
    x1: number
    y1: number
    x2: number
    y2: number
    component_name: string
    editing?: boolean
  }>>([])
  const detailSelectedBboxId = ref<string | null>(null)
  const detailLabelInputRefs = ref<Map<string, InstanceType<typeof ElInput>>>(new Map())
  const isSavingDetail = ref(false)
  const isAddingBbox = ref(false)
  const creatingBbox = ref<{ x1: number; y1: number; x2: number; y2: number } | null>(null)
  const creatingBboxStart = ref<{ x: number; y: number } | null>(null)
  const detailDragState = ref<{
    type: 'move' | 'resize' | null
    bboxId: string | null
    startX: number
    startY: number
    startBbox: { x1: number; y1: number; x2: number; y2: number } | null
    resizeHandle: string | null
  }>({
    type: null,
    bboxId: null,
    startX: 0,
    startY: 0,
    startBbox: null,
    resizeHandle: null
  })
  
  // 图片显示尺寸和偏移量
  const imageDisplaySize = ref<{ width: number; height: number; offsetX: number; offsetY: number }>({
    width: 960,
    height: 720,
    offsetX: 0,
    offsetY: 0
  })

  // 计算属性：image-wrapper 的样式（用于居中和尺寸控制）
  const imageWrapperStyle = computed(() => {
    if (detailImageSize.value.width === 0 || detailImageSize.value.height === 0) {
      return {}
    }

    // 获取容器的尺寸
    const containerWidth = imageContainer.value?.clientWidth || 0
    const containerHeight = imageContainer.value?.clientHeight || 0

    if (containerWidth === 0 || containerHeight === 0) {
      return {}
    }

    // 计算图片在容器中的位置（居中）
    const left = Math.max(0, (containerWidth - detailImageSize.value.width) / 2)
    const top = Math.max(0, (containerHeight - detailImageSize.value.height) / 2)

    return {
      position: 'absolute' as const,
      left: `${left}px`,
      top: `${top}px`,
      width: `${detailImageSize.value.width}px`,
      height: `${detailImageSize.value.height}px`
    }
  })

  // 计算属性：图片的样式（占满整个wrapper）
  const imageStyle = computed(() => {
    return {
      width: '100%',
      height: '100%',
      display: 'block' as const,
      objectFit: 'contain' as const
    }
  })

  // 防抖的resize处理
  let resizeTimer: number | null = null
  const handleResize = () => {
    if (resizeTimer) {
      clearTimeout(resizeTimer)
    }
    resizeTimer = window.setTimeout(() => {
      if (viewMode.value === 'editor') {
        updateImageDisplaySize()
      } else if (viewMode.value === 'view') {
        updateDetailImageSize()
      }
      resizeTimer = null
    }, 150)
  }

  // ResizeObserver 用于监听 imageContainer 的大小变化
  let resizeObserver: ResizeObserver | null = null
  let resizeObserverTimer: number | null = null

  // 防抖的 ResizeObserver 回调
  const handleResizeObserverChange = () => {
    if (resizeObserverTimer) {
      clearTimeout(resizeObserverTimer)
    }
    resizeObserverTimer = window.setTimeout(() => {
      updateDetailImageSize()
      resizeObserverTimer = null
    }, 100)
  }
  
  // 拖拽和调整大小状态
  const dragState = ref<{
    type: 'move' | 'resize' | null
    bboxId: string | null
    startX: number
    startY: number
    startBbox: { x1: number; y1: number; x2: number; y2: number } | null
    resizeHandle: string | null
  }>({
    type: null,
    bboxId: null,
    startX: 0,
    startY: 0,
    startBbox: null,
    resizeHandle: null
  })

  // WebSocket连接管理
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  let reconnectAttempts = 0
  const maxReconnectDelay = 30000 // 最大重连延迟 30 秒

  const connect = () => {
    // 清除现有的重连定时器
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }

    if (ws.value) {
      ws.value.close()
      ws.value = null
    }

    try {
      ws.value = new WebSocket(WS_URL)

      ws.value.onopen = () => {
        console.log('WebSocket 连接已建立')
        // 连接成功，重置重连计数
        reconnectAttempts = 0
      }

      ws.value.onmessage = (event) => {
        if (event.data.startsWith('FRAME:')) {
          const base64Data = event.data.split('FRAME:')[1]
          frameSrc.value = `data:image/jpeg;base64,${base64Data}`
        } else if (event.data === 'PING') {
          ws.value?.send('PONG')
        }
      }

      ws.value.onerror = (error) => {
        console.error('WebSocket error:', error)
        // 错误事件会在 onclose 之前触发，所以不需要在这里处理重连
      }

      ws.value.onclose = (event) => {
        console.log('WebSocket 连接已关闭, code:', event.code, 'reason:', event.reason)

        // 只有在非正常关闭时才重连
        // 正常关闭的 code 是 1000
        if (event.code !== 1000) {
          // 指数退避策略：每次重连延迟加倍
          const delay = Math.min(3000 * Math.pow(2, reconnectAttempts), maxReconnectDelay)
          reconnectAttempts++

          console.log(`将在 ${delay / 1000} 秒后尝试重连 (第 ${reconnectAttempts} 次)`)
          reconnectTimer = setTimeout(() => {
            connect()
          }, delay)
        } else {
          // 正常关闭，不重连
          reconnectAttempts = 0
        }
      }
    } catch (error) {
      console.error('连接失败:', error)
      // 连接创建失败，延迟重试
      const delay = Math.min(3000 * Math.pow(2, reconnectAttempts), maxReconnectDelay)
      reconnectAttempts++
      reconnectTimer = setTimeout(() => {
        connect()
      }, delay)
    }
  }

  // 清理函数
  const disconnect = () => {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    if (ws.value) {
      // 正常关闭连接（code 1000）
      ws.value.close(1000, 'Component unmounted')
      ws.value = null
    }
    reconnectAttempts = 0
  }

  // 更新图片显示尺寸
  const updateImageDisplaySize = () => {
    if (cameraImage.value && cameraImageWrapper.value) {
      // 使用requestAnimationFrame确保在浏览器渲染下一帧前获取尺寸
      requestAnimationFrame(() => {
        if (!cameraImage.value || !cameraImageWrapper.value) return

        const imageRect = cameraImage.value.getBoundingClientRect()
        const wrapperRect = cameraImageWrapper.value.getBoundingClientRect()

        // 检查图片是否真的有尺寸
        if (imageRect.width === 0 || imageRect.height === 0) {
          // 如果图片还没有尺寸，延迟重试
          setTimeout(() => {
            updateImageDisplaySize()
          }, 100)
          return
        }

        const offsetX = imageRect.left - wrapperRect.left
        const offsetY = imageRect.top - wrapperRect.top

        imageDisplaySize.value = {
          width: imageRect.width,
          height: imageRect.height,
          offsetX: offsetX,
          offsetY: offsetY
        }

        // console.log('Editor image size updated:', imageDisplaySize.value)
      })
    }
  }
  
  // 将1000x1000坐标转换为显示坐标
  const convertToDisplay = (x: number, y: number) => {
    const scaleX = imageDisplaySize.value.width / 1000
    const scaleY = imageDisplaySize.value.height / 1000
    return {
      x: x * scaleX + imageDisplaySize.value.offsetX,
      y: y * scaleY + imageDisplaySize.value.offsetY
    }
  }
  
  // 将显示坐标转换为1000x1000坐标
  const convertFromDisplay = (x: number, y: number) => {
    const scaleX = 1000 / imageDisplaySize.value.width
    const scaleY = 1000 / imageDisplaySize.value.height
    return {
      x: Math.round((x - imageDisplaySize.value.offsetX) * scaleX),
      y: Math.round((y - imageDisplaySize.value.offsetY) * scaleY)
    }
  }
  
  // 获取bbox样式
  const getBboxStyle = (bbox: any) => {
    const pos1 = convertToDisplay(bbox.x1, bbox.y1)
    const pos2 = convertToDisplay(bbox.x2, bbox.y2)
    const left = Math.min(pos1.x, pos2.x)
    const top = Math.min(pos1.y, pos2.y)
    const width = Math.abs(pos2.x - pos1.x)
    const height = Math.abs(pos2.y - pos1.y)
    
    return {
      left: `${left}px`,
      top: `${top}px`,
      width: `${width}px`,
      height: `${height}px`
    }
  }
  
  // 获取标签样式
  const getLabelStyle = (_bbox: any) => {
    return {
      top: '-24px'
    }
  }
  
  // 获取调整大小控制点样式
  const getResizeHandleStyle = (bbox: any, handle: string) => {
    const pos1 = convertToDisplay(bbox.x1, bbox.y1)
    const pos2 = convertToDisplay(bbox.x2, bbox.y2)
    const width = Math.abs(pos2.x - pos1.x)
    const height = Math.abs(pos2.y - pos1.y)
    
    const positions: Record<string, { left: string; top: string }> = {
      nw: { left: '-4px', top: '-4px' },
      ne: { left: `${width - 4}px`, top: '-4px' },
      sw: { left: '-4px', top: `${height - 4}px` },
      se: { left: `${width - 4}px`, top: `${height - 4}px` },
      n: { left: `${width / 2 - 4}px`, top: '-4px' },
      s: { left: `${width / 2 - 4}px`, top: `${height - 4}px` },
      e: { left: `${width - 4}px`, top: `${height / 2 - 4}px` },
      w: { left: '-4px', top: `${height / 2 - 4}px` }
    }
    
    return positions[handle] || {}
  }
  
  // Bbox鼠标按下
  const handleBboxMouseDown = (e: MouseEvent, bboxId: string, index: number) => {
    e.preventDefault()
    e.stopPropagation()
    
    selectedBboxId.value = bboxId
    const bbox = bboxes.value[index]
    
    const imageRect = cameraImage.value?.getBoundingClientRect()
    if (!imageRect) return
    
    dragState.value = {
      type: 'move',
      bboxId: bboxId,
      startX: e.clientX,
      startY: e.clientY,
      startBbox: {
        x1: bbox.x1,
        y1: bbox.y1,
        x2: bbox.x2,
        y2: bbox.y2
      },
      resizeHandle: null
    }
  }
  
  // 调整大小鼠标按下
  const handleResizeMouseDown = (e: MouseEvent, bboxId: string, handle: string) => {
    e.preventDefault()
    e.stopPropagation()
    
    selectedBboxId.value = bboxId
    const bbox = bboxes.value.find(b => b.id === bboxId)
    if (!bbox) return
    
    dragState.value = {
      type: 'resize',
      bboxId: bboxId,
      startX: e.clientX,
      startY: e.clientY,
      startBbox: {
        x1: bbox.x1,
        y1: bbox.y1,
        x2: bbox.x2,
        y2: bbox.y2
      },
      resizeHandle: handle
    }
  }
  
  // 鼠标移动
  const handleMouseMove = (e: MouseEvent) => {
    if (!dragState.value.type || !dragState.value.bboxId) return
    
    const imageRect = cameraImage.value?.getBoundingClientRect()
    if (!imageRect) return
    
    const bbox = bboxes.value.find(b => b.id === dragState.value.bboxId)
    if (!bbox || !dragState.value.startBbox) return
    
    const deltaX = e.clientX - dragState.value.startX
    const deltaY = e.clientY - dragState.value.startY
    
    if (dragState.value.type === 'move') {
      // 移动bbox
      const startPos1 = convertFromDisplay(
        convertToDisplay(dragState.value.startBbox.x1, dragState.value.startBbox.y1).x,
        convertToDisplay(dragState.value.startBbox.x1, dragState.value.startBbox.y1).y
      )
      const startPos2 = convertFromDisplay(
        convertToDisplay(dragState.value.startBbox.x2, dragState.value.startBbox.y2).x,
        convertToDisplay(dragState.value.startBbox.x2, dragState.value.startBbox.y2).y
      )
      
      const scaleX = 1000 / imageDisplaySize.value.width
      const scaleY = 1000 / imageDisplaySize.value.height
      
      const newX1 = Math.max(0, Math.min(1000, startPos1.x + deltaX * scaleX))
      const newY1 = Math.max(0, Math.min(1000, startPos1.y + deltaY * scaleY))
      const newX2 = Math.max(0, Math.min(1000, startPos2.x + deltaX * scaleX))
      const newY2 = Math.max(0, Math.min(1000, startPos2.y + deltaY * scaleY))
      
      bbox.x1 = Math.round(newX1)
      bbox.y1 = Math.round(newY1)
      bbox.x2 = Math.round(newX2)
      bbox.y2 = Math.round(newY2)
    } else if (dragState.value.type === 'resize') {
      // 调整大小
      const scaleX = 1000 / imageDisplaySize.value.width
      const scaleY = 1000 / imageDisplaySize.value.height
      
      let newX1 = dragState.value.startBbox.x1
      let newY1 = dragState.value.startBbox.y1
      let newX2 = dragState.value.startBbox.x2
      let newY2 = dragState.value.startBbox.y2
      
      const handle = dragState.value.resizeHandle
      if (handle?.includes('w')) newX1 = Math.max(0, Math.min(1000, newX1 + deltaX * scaleX))
      if (handle?.includes('e')) newX2 = Math.max(0, Math.min(1000, newX2 + deltaX * scaleX))
      if (handle?.includes('n')) newY1 = Math.max(0, Math.min(1000, newY1 + deltaY * scaleY))
      if (handle?.includes('s')) newY2 = Math.max(0, Math.min(1000, newY2 + deltaY * scaleY))
      
      // 确保x2 > x1, y2 > y1
      if (newX2 <= newX1) {
        if (handle?.includes('w')) newX1 = newX2 - 1
        else newX2 = newX1 + 1
      }
      if (newY2 <= newY1) {
        if (handle?.includes('n')) newY1 = newY2 - 1
        else newY2 = newY1 + 1
      }
      
      bbox.x1 = Math.round(newX1)
      bbox.y1 = Math.round(newY1)
      bbox.x2 = Math.round(newX2)
      bbox.y2 = Math.round(newY2)
    }
  }
  
  // 鼠标释放
  const handleMouseUp = () => {
    dragState.value = {
      type: null,
      bboxId: null,
      startX: 0,
      startY: 0,
      startBbox: null,
      resizeHandle: null
    }
  }
  
  // 鼠标离开
  const handleMouseLeave = () => {
    handleMouseUp()
  }
  
  // 设置标签输入框的ref
  const setLabelInputRef = (el: any, bboxId: string) => {
    if (el) {
      labelInputRefs.value.set(bboxId, el)
    } else {
      labelInputRefs.value.delete(bboxId)
    }
  }
  
  // 编辑标签
  const handleEditLabel = (bboxId: string) => {
    const bbox = bboxes.value.find(b => b.id === bboxId)
    if (bbox) {
      bbox.editing = true
      nextTick(() => {
        const input = labelInputRefs.value.get(bboxId)
        if (input) {
          // Element Plus Input 组件，尝试多种方式获取焦点
          const inputComponent = input as any
          if (inputComponent.$el) {
            // Vue 组件实例，获取内部的 input 元素
            const inputEl = inputComponent.$el.querySelector('input')
            if (inputEl) {
              inputEl.focus()
              inputEl.select() // 选中所有文本，方便编辑
            }
          } else if (inputComponent.focus && typeof inputComponent.focus === 'function') {
            // 直接有 focus 方法
            inputComponent.focus()
          } else if (inputComponent instanceof HTMLElement) {
            // 直接是 DOM 元素
            inputComponent.focus()
          }
        }
      })
    }
  }
  
  // 标签失焦
  const handleLabelBlur = (bboxId: string) => {
    const bbox = bboxes.value.find(b => b.id === bboxId)
    if (bbox) {
      bbox.editing = false
    }
  }
  
  // 自动标注
  const handleAutoAnnotate = async () => {
    if (!frameSrc.value) {
      ElMessage.warning('没有可用的图片数据')
      return
    }
    
    isAnnotating.value = true
    const loading = ElLoading.service({
      lock: true,
      text: '正在自动标注...',
      background: 'rgba(0, 0, 0, 0.7)'
    })
    
    try {
      const base64Data = frameSrc.value.includes(',') 
        ? frameSrc.value.split(',')[1] 
        : frameSrc.value.replace(/^data:image\/\w+;base64,/, '')
      
      const response = await fetch(getApiUrl(API_ENDPOINTS.AUTO_ANNOTATE), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          image_base64: base64Data
        })
      })
      
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      
      const result = await response.json()
      loading.close()
      
      if (result.success) {
        // 设置页面名称和描述
        pageName.value = result.page_name || ''
        pageDescription.value = result.page_description || ''

        // 生成唯一ID并添加到bboxes，确保坐标为整数
        bboxes.value = result.bboxes.map((bbox: any, index: number) => ({
          x1: Math.round(bbox.x1),
          y1: Math.round(bbox.y1),
          x2: Math.round(bbox.x2),
          y2: Math.round(bbox.y2),
          component_name: bbox.component_name,
          id: `bbox-${Date.now()}-${index}`,
          editing: false
        }))
        
        ElMessage.success(`成功识别到 ${bboxes.value.length} 个可交互元素，页面：${pageName.value}`)
      } else {
        ElMessage.error(result.error || '自动标注失败')
      }
    } catch (error) {
      loading.close()
      const errorMessage = error instanceof Error ? error.message : '未知错误'
      ElMessage.error(`自动标注失败: ${errorMessage}`)
      console.error('自动标注失败:', error)
    } finally {
      isAnnotating.value = false
    }
  }
  
  // 保存标注
  const handleSaveAnnotation = async () => {
    if (bboxes.value.length === 0) {
      ElMessage.warning('没有可保存的标注')
      return
    }
    
    isSaving.value = true
    const loading = ElLoading.service({
      lock: true,
      text: '正在保存标注...',
      background: 'rgba(0, 0, 0, 0.7)'
    })
    
    try {
      const base64Data = frameSrc.value.includes(',') 
        ? frameSrc.value.split(',')[1] 
        : frameSrc.value.replace(/^data:image\/\w+;base64,/, '')
      
      const response = await fetch(getApiUrl(API_ENDPOINTS.SAVE_ANNOTATION), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          image_base64: base64Data,
          page_name: pageName.value || '未命名页面',
          page_description: pageDescription.value || '',
          bboxes: bboxes.value.map(bbox => ({
            x1: Math.round(bbox.x1),
            y1: Math.round(bbox.y1),
            x2: Math.round(bbox.x2),
            y2: Math.round(bbox.y2),
            component_name: bbox.component_name
          })),
          image_width: 1000,
          image_height: 1000,
          notes: null
        })
      })
      
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      
      const result = await response.json()
      loading.close()
      
      if (result.success) {
        ElMessage.success('标注保存成功')
        // 保存成功后返回列表
        handleBackToList()
      } else {
        ElMessage.error(result.error || '保存失败')
      }
    } catch (error) {
      loading.close()
      const errorMessage = error instanceof Error ? error.message : '未知错误'
      ElMessage.error(`保存标注失败: ${errorMessage}`)
      console.error('保存标注失败:', error)
    } finally {
      isSaving.value = false
    }
  }
  
  // 清除所有
  const handleClearAll = async () => {
    try {
      await ElMessageBox.confirm(
        '确定要清除所有标注吗？',
        '确认清除',
        {
          confirmButtonText: '确定',
          cancelButtonText: '取消',
          type: 'warning'
        }
      )
      bboxes.value = []
      selectedBboxId.value = null
      pageName.value = ''
      pageDescription.value = ''
      ElMessage.success('已清除所有标注')
    } catch {
      // 用户取消
    }
  }
  
  // 加载标注列表
  // 表格行类名
  const tableRowClassName = ({ rowIndex }: { rowIndex: number }) => {
    return rowIndex % 2 === 1 ? 'table-row-even' : 'table-row-odd'
  }
  
  const loadAnnotationList = async () => {
    isLoadingList.value = true
    try {
      const params = new URLSearchParams({
        page: currentPage.value.toString(),
        page_size: pageSize.value.toString()
      })

      const response = await fetch(getApiUrl(`${API_ENDPOINTS.LIST_ANNOTATIONS}?${params}`))
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      const result = await response.json()
      if (result.success) {
        annotationList.value = result.annotations || []
        if (result.pagination) {
          totalCount.value = result.pagination.total_count
          totalPages.value = result.pagination.total_pages
        }
      } else {
        ElMessage.error(result.error || '加载标注列表失败')
      }
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : '未知错误'
      ElMessage.error(`加载标注列表失败: ${errorMessage}`)
      console.error('加载标注列表失败:', error)
    } finally {
      isLoadingList.value = false
    }
  }

  // 分页变化处理
  const handlePageChange = (page: number) => {
    currentPage.value = page
    loadAnnotationList()
  }

  const handleSizeChange = (size: number) => {
    pageSize.value = size
    currentPage.value = 1 // 重置到第一页
    loadAnnotationList()
  }

  // 添加标注
  const handleAddAnnotation = () => {
    viewMode.value = 'editor'
    // 清空当前标注
    bboxes.value = []
    selectedBboxId.value = null
    pageName.value = ''
    pageDescription.value = ''
    // 连接WebSocket
    if (!ws.value || ws.value.readyState !== WebSocket.OPEN) {
      connect()
    }
    // 等待DOM更新后更新图片显示尺寸
    nextTick(() => {
      updateImageDisplaySize()
    })
  }
  
  // 返回列表
  const handleBackToList = () => {
    viewMode.value = 'list'
    // 断开WebSocket
    if (ws.value) {
      ws.value.close()
      ws.value = null
    }
    // 清空查看详情相关数据
    viewingAnnotation.value = null
    detailBboxes.value = []
    detailSelectedBboxId.value = null
    isAddingBbox.value = false
    creatingBbox.value = null
    creatingBboxStart.value = null
    // 重新加载列表
    loadAnnotationList()
  }
  
  // 查看标注详情
  const handleViewAnnotation = async (annotationId: number) => {
    try {
      const response = await fetch(getApiUrl(`${API_ENDPOINTS.GET_ANNOTATION}/${annotationId}`))
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      const result = await response.json()
      if (result.success) {
        viewingAnnotation.value = result.annotation
        
        // 确保bboxes是数组格式
        let bboxesArray: any[] = []
        if (result.annotation.bboxes) {
          if (Array.isArray(result.annotation.bboxes)) {
            bboxesArray = result.annotation.bboxes
          } else if (typeof result.annotation.bboxes === 'string') {
            // 如果是字符串，尝试解析
            try {
              bboxesArray = JSON.parse(result.annotation.bboxes)
            } catch (e) {
              console.error('无法解析bboxes字符串:', e)
              bboxesArray = []
            }
          } else {
            console.warn('bboxes不是数组或字符串格式:', typeof result.annotation.bboxes, result.annotation.bboxes)
            bboxesArray = []
          }
        }
        
        // 初始化详情bboxes，为每个bbox添加唯一ID
        detailBboxes.value = bboxesArray.map((bbox: any, index: number) => ({
          ...bbox,
          id: `detail-${index}-${Date.now()}`,
          editing: false
        }))
        detailSelectedBboxId.value = null
        isAddingBbox.value = false
        creatingBbox.value = null
        creatingBboxStart.value = null
        // 切换到查看视图
        viewMode.value = 'view'
        // 等待视图切换和图片加载后更新尺寸
        nextTick(() => {
          // 使用更长的延迟确保图片在iPad上也能完成渲染
          setTimeout(() => {
            updateDetailImageSize()
          }, 500)
        })
      } else {
        ElMessage.error(result.error || '获取标注详情失败')
      }
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : '未知错误'
      ElMessage.error(`获取标注详情失败: ${errorMessage}`)
      console.error('获取标注详情失败:', error)
    }
  }
  
  // 删除标注
  const handleDeleteAnnotation = async (annotationId: number) => {
    try {
      await ElMessageBox.confirm(
        '确定要删除这条标注记录吗？',
        '确认删除',
        {
          confirmButtonText: '确定',
          cancelButtonText: '取消',
          type: 'warning'
        }
      )
      
      const response = await fetch(getApiUrl(`${API_ENDPOINTS.DELETE_ANNOTATION}/${annotationId}`), {
        method: 'DELETE'
      })
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      const result = await response.json()
      if (result.success) {
        ElMessage.success('删除成功')
        // 重新加载列表
        loadAnnotationList()
      } else {
        ElMessage.error(result.error || '删除失败')
      }
    } catch (error) {
      if (error !== 'cancel') {
        const errorMessage = error instanceof Error ? error.message : '未知错误'
        ElMessage.error(`删除失败: ${errorMessage}`)
        console.error('删除失败:', error)
      }
    }
  }
  
  // 格式化日期
  const formatDate = (dateString: string | null) => {
    if (!dateString) return '-'
    const date = new Date(dateString)
    return date.toLocaleString('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    })
  }
  
  // 更新详情图片显示尺寸
  const updateDetailImageSize = () => {
    if (detailImage.value && imageContainer.value && viewMode.value === 'view') {
      // 使用requestAnimationFrame确保在浏览器渲染下一帧前获取尺寸
      requestAnimationFrame(() => {
        // 双重requestAnimationFrame确保图片已经完成布局
        requestAnimationFrame(() => {
          const containerRect = imageContainer.value!.getBoundingClientRect()

          // 检查 container 是否真的有尺寸
          if (containerRect.width === 0 || containerRect.height === 0) {
            setTimeout(() => {
              updateDetailImageSize()
            }, 100)
            return
          }

          // 获取原始图片的尺寸
          const naturalWidth = detailImage.value!.naturalWidth
          const naturalHeight = detailImage.value!.naturalHeight

          if (naturalWidth === 0 || naturalHeight === 0) {
            setTimeout(() => {
              updateDetailImageSize()
            }, 100)
            return
          }

          // 计算图片在容器中的显示尺寸（保持纵横比，适配容器）
          const containerAspect = containerRect.width / containerRect.height
          const imageAspect = naturalWidth / naturalHeight

          let displayWidth: number
          let displayHeight: number

          if (imageAspect > containerAspect) {
            // 图片更宽，以宽度为准
            displayWidth = containerRect.width
            displayHeight = containerRect.width / imageAspect
          } else {
            // 图片更高，以高度为准
            displayHeight = containerRect.height
            displayWidth = containerRect.height * imageAspect
          }

          detailImageSize.value = {
            width: displayWidth,
            height: displayHeight,
            offsetX: 0,
            offsetY: 0
          }

          console.log('Detail image size updated:', {
            naturalSize: { width: naturalWidth, height: naturalHeight },
            containerSize: { width: containerRect.width, height: containerRect.height },
            displaySize: { width: displayWidth, height: displayHeight },
            aspect: { container: containerAspect, image: imageAspect }
          })
        })
      })
    }
  }

  // 详情图片加载完成处理
  const handleDetailImageLoad = () => {
    console.log('Detail image loaded, updating size...')
    // 图片加载完成后，等待更长时间确保布局完成，特别是在iPad上
    setTimeout(() => {
      updateDetailImageSize()
      // 再次更新，确保在图片完全布局后获取正确尺寸
      setTimeout(() => {
        updateDetailImageSize()
      }, 200)
    }, 150)
  }
  
  // 将逻辑坐标转换为详情图片显示坐标
  const convertDetailToDisplay = (x: number, y: number) => {
    if (!viewingAnnotation.value || detailImageSize.value.width === 0 || detailImageSize.value.height === 0) {
      return { x: 0, y: 0 }
    }

    // 使用标注时保存的实际图像尺寸，而不是固定的1000x1000
    const logicalWidth = viewingAnnotation.value.image_width || 1000
    const logicalHeight = viewingAnnotation.value.image_height || 1000

    // 计算缩放比例：从逻辑坐标到显示坐标
    const scaleX = detailImageSize.value.width / logicalWidth
    const scaleY = detailImageSize.value.height / logicalHeight

    // 关键修复：bbox overlay 已经通过直接设置样式与图片重合
    // 所以这里只需要返回相对于图片左上角的坐标，不需要加 offset
    const displayX = x * scaleX
    const displayY = y * scaleY

    console.log('Converting coords:', {
      input: { x, y },
      logicalWidth, logicalHeight,
      imageDisplay: { width: detailImageSize.value.width, height: detailImageSize.value.height },
      scale: { scaleX, scaleY },
      output: { displayX, displayY }
    })

    return {
      x: displayX,
      y: displayY
    }
  }
  
  // 获取详情bbox样式
  const getDetailBboxStyle = (bbox: any) => {
    const pos1 = convertDetailToDisplay(bbox.x1, bbox.y1)
    const pos2 = convertDetailToDisplay(bbox.x2, bbox.y2)
    const left = Math.min(pos1.x, pos2.x)
    const top = Math.min(pos1.y, pos2.y)
    const width = Math.abs(pos2.x - pos1.x)
    const height = Math.abs(pos2.y - pos1.y)

    // 现在使用像素值，因为 bbox overlay 与图片尺寸完全一致
    const style = {
      left: `${left}px`,
      top: `${top}px`,
      width: `${width}px`,
      height: `${height}px`
    }

    console.log('Bbox style for', bbox.component_name, ':', {
      bboxCoords: { x1: bbox.x1, y1: bbox.y1, x2: bbox.x2, y2: bbox.y2 },
      displayCoords: { pos1, pos2 },
      finalStyle: style
    })

    return style
  }
  
  // 获取详情标签样式
  const getDetailLabelStyle = (_bbox: any) => {
    return {
      top: '-24px'
    }
  }
  
  // 获取详情resize handle样式（使用相对定位，与编辑器视图一致）
  const getDetailResizeHandleStyle = (bbox: any, handle: string) => {
    const pos1 = convertDetailToDisplay(bbox.x1, bbox.y1)
    const pos2 = convertDetailToDisplay(bbox.x2, bbox.y2)
    const width = Math.abs(pos2.x - pos1.x)
    const height = Math.abs(pos2.y - pos1.y)

    // 使用像素值
    const positions: Record<string, { left: string; top: string }> = {
      nw: { left: '-4px', top: '-4px' },
      ne: { left: `${width - 4}px`, top: '-4px' },
      sw: { left: '-4px', top: `${height - 4}px` },
      se: { left: `${width - 4}px`, top: `${height - 4}px` },
      n: { left: `${width / 2 - 4}px`, top: '-4px' },
      s: { left: `${width / 2 - 4}px`, top: `${height - 4}px` },
      e: { left: `${width - 4}px`, top: `${height / 2 - 4}px` },
      w: { left: '-4px', top: `${height / 2 - 4}px` }
    }

    return positions[handle] || {}
  }
  
  // 详情bbox鼠标按下
  const handleDetailBboxMouseDown = (e: MouseEvent, bboxId: string) => {
    e.preventDefault()
    e.stopPropagation()
    detailSelectedBboxId.value = bboxId
    const bbox = detailBboxes.value.find(b => b.id === bboxId)
    if (!bbox) return
    
    detailDragState.value = {
      type: 'move',
      bboxId: bboxId,
      startX: e.clientX,
      startY: e.clientY,
      startBbox: { x1: bbox.x1, y1: bbox.y1, x2: bbox.x2, y2: bbox.y2 },
      resizeHandle: null
    }
  }
  
  // 详情resize handle鼠标按下
  const handleDetailResizeMouseDown = (e: MouseEvent, bboxId: string, handle: string) => {
    e.preventDefault()
    e.stopPropagation()
    detailSelectedBboxId.value = bboxId
    const bbox = detailBboxes.value.find(b => b.id === bboxId)
    if (!bbox) return
    
    detailDragState.value = {
      type: 'resize',
      bboxId: bboxId,
      startX: e.clientX,
      startY: e.clientY,
      startBbox: { x1: bbox.x1, y1: bbox.y1, x2: bbox.x2, y2: bbox.y2 },
      resizeHandle: handle
    }
  }
  
  // 切换添加bbox模式
  const toggleAddBboxMode = () => {
    isAddingBbox.value = !isAddingBbox.value
    if (!isAddingBbox.value) {
      creatingBbox.value = null
      creatingBboxStart.value = null
      detailSelectedBboxId.value = null
    }
  }
  
  // 详情图片鼠标按下（用于创建新bbox）
  const handleDetailImageMouseDown = (e: MouseEvent) => {
    // 如果不在添加模式，或者点击的是已有bbox，不处理
    if (!isAddingBbox.value || detailDragState.value.type) return

    // 检查是否点击在图片区域内
    if (!detailImage.value) return

    const imageRect = detailImage.value.getBoundingClientRect()
    const clickX = e.clientX
    const clickY = e.clientY

    // 检查点击是否在图片范围内
    if (clickX < imageRect.left || clickX > imageRect.right ||
        clickY < imageRect.top || clickY > imageRect.bottom) {
      return
    }

    // 使用保存标注时的实际图像尺寸
    const logicalWidth = viewingAnnotation.value?.image_width || 1000
    const logicalHeight = viewingAnnotation.value?.image_height || 1000
    const scaleX = logicalWidth / detailImageSize.value.width
    const scaleY = logicalHeight / detailImageSize.value.height

    // 相对于图片左上角的坐标
    const logicalX = (clickX - imageRect.left) * scaleX
    const logicalY = (clickY - imageRect.top) * scaleY

    // 确保在有效范围内
    const x = Math.max(0, Math.min(logicalWidth, logicalX))
    const y = Math.max(0, Math.min(logicalHeight, logicalY))

    creatingBboxStart.value = { x, y }
    creatingBbox.value = {
      x1: x,
      y1: y,
      x2: x,
      y2: y
    }

    detailDragState.value = {
      type: 'resize', // 使用resize类型来处理创建
      bboxId: 'creating',
      startX: e.clientX,
      startY: e.clientY,
      startBbox: { x1: x, y1: y, x2: x, y2: y },
      resizeHandle: 'se' // 从起始点向右下角拖拽
    }
  }
  
  // 详情鼠标移动
  const handleDetailMouseMove = (e: MouseEvent) => {
    // 处理创建bbox的拖拽
    if (isAddingBbox.value && creatingBbox.value && creatingBboxStart.value && detailDragState.value.type === 'resize' && detailDragState.value.bboxId === 'creating') {
      if (!viewingAnnotation.value || detailImageSize.value.width === 0 || detailImageSize.value.height === 0) return

      // 使用保存标注时的实际图像尺寸
      const logicalWidth = viewingAnnotation.value.image_width || 1000
      const logicalHeight = viewingAnnotation.value.image_height || 1000
      const scaleX = logicalWidth / detailImageSize.value.width
      const scaleY = logicalHeight / detailImageSize.value.height

      const imageRect = detailImage.value!.getBoundingClientRect()
      // 相对于图片左上角的坐标
      const currentX = (e.clientX - imageRect.left) * scaleX
      const currentY = (e.clientY - imageRect.top) * scaleY

      creatingBbox.value = {
        x1: Math.max(0, Math.min(logicalWidth, Math.min(creatingBboxStart.value.x, currentX))),
        y1: Math.max(0, Math.min(logicalHeight, Math.min(creatingBboxStart.value.y, currentY))),
        x2: Math.max(0, Math.min(logicalWidth, Math.max(creatingBboxStart.value.x, currentX))),
        y2: Math.max(0, Math.min(logicalHeight, Math.max(creatingBboxStart.value.y, currentY)))
      }
      return
    }

    if (!detailDragState.value.type || !detailDragState.value.bboxId) return

    const bbox = detailBboxes.value.find(b => b.id === detailDragState.value.bboxId)
    if (!bbox || !detailDragState.value.startBbox) return

    const deltaX = e.clientX - detailDragState.value.startX
    const deltaY = e.clientY - detailDragState.value.startY

    if (!viewingAnnotation.value || detailImageSize.value.width === 0 || detailImageSize.value.height === 0) return

    // 使用保存标注时的实际图像尺寸
    const logicalWidth = viewingAnnotation.value.image_width || 1000
    const logicalHeight = viewingAnnotation.value.image_height || 1000
    // 计算缩放比例：从显示坐标到逻辑坐标（与convertDetailToDisplay相反）
    const scaleX = logicalWidth / detailImageSize.value.width
    const scaleY = logicalHeight / detailImageSize.value.height

    if (detailDragState.value.type === 'move') {
      // 移动bbox
      const newX1 = Math.max(0, Math.min(logicalWidth, detailDragState.value.startBbox.x1 + deltaX * scaleX))
      const newY1 = Math.max(0, Math.min(logicalHeight, detailDragState.value.startBbox.y1 + deltaY * scaleY))
      const newX2 = Math.max(0, Math.min(logicalWidth, detailDragState.value.startBbox.x2 + deltaX * scaleX))
      const newY2 = Math.max(0, Math.min(logicalHeight, detailDragState.value.startBbox.y2 + deltaY * scaleY))

      bbox.x1 = Math.round(newX1)
      bbox.y1 = Math.round(newY1)
      bbox.x2 = Math.round(newX2)
      bbox.y2 = Math.round(newY2)
    } else if (detailDragState.value.type === 'resize') {
      // 调整大小
      let newX1 = detailDragState.value.startBbox.x1
      let newY1 = detailDragState.value.startBbox.y1
      let newX2 = detailDragState.value.startBbox.x2
      let newY2 = detailDragState.value.startBbox.y2

      const handle = detailDragState.value.resizeHandle
      if (handle?.includes('w')) newX1 = Math.max(0, Math.min(logicalWidth, newX1 + deltaX * scaleX))
      if (handle?.includes('e')) newX2 = Math.max(0, Math.min(logicalWidth, newX2 + deltaX * scaleX))
      if (handle?.includes('n')) newY1 = Math.max(0, Math.min(logicalHeight, newY1 + deltaY * scaleY))
      if (handle?.includes('s')) newY2 = Math.max(0, Math.min(logicalHeight, newY2 + deltaY * scaleY))

      // 确保x2 > x1, y2 > y1
      if (newX2 <= newX1) {
        if (handle?.includes('w')) newX1 = newX2 - 1
        else newX2 = newX1 + 1
      }
      if (newY2 <= newY1) {
        if (handle?.includes('n')) newY1 = newY2 - 1
        else newY2 = newY1 + 1
      }

      bbox.x1 = Math.round(newX1)
      bbox.y1 = Math.round(newY1)
      bbox.x2 = Math.round(newX2)
      bbox.y2 = Math.round(newY2)
    }
  }
  
  // 详情鼠标释放
  const handleDetailMouseUp = () => {
    // 如果正在创建bbox，完成创建
    if (isAddingBbox.value && creatingBbox.value && detailDragState.value.bboxId === 'creating') {
      const bbox = creatingBbox.value
      // 确保bbox有最小尺寸
      const minSize = 20
      if (Math.abs(bbox.x2 - bbox.x1) < minSize || Math.abs(bbox.y2 - bbox.y1) < minSize) {
        // bbox太小，取消创建
        creatingBbox.value = null
        creatingBboxStart.value = null
        detailDragState.value = {
          type: null,
          bboxId: null,
          startX: 0,
          startY: 0,
          startBbox: null,
          resizeHandle: null
        }
        return
      }
      
      // 创建新bbox
      const newBbox = {
        id: `detail-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`,
        x1: Math.round(bbox.x1),
        y1: Math.round(bbox.y1),
        x2: Math.round(bbox.x2),
        y2: Math.round(bbox.y2),
        component_name: '新标注',
        editing: false
      }
      
      detailBboxes.value.push(newBbox)
      detailSelectedBboxId.value = newBbox.id
      
      // 清空创建状态
      creatingBbox.value = null
      creatingBboxStart.value = null
      
      // 自动进入编辑标签模式
      nextTick(() => {
        handleDetailEditLabel(newBbox.id)
      })
    }
    
    detailDragState.value = {
      type: null,
      bboxId: null,
      startX: 0,
      startY: 0,
      startBbox: null,
      resizeHandle: null
    }
  }
  
  // 详情鼠标离开
  const handleDetailMouseLeave = () => {
    handleDetailMouseUp()
  }
  
  // 设置详情标签输入框的ref
  const setDetailLabelInputRef = (el: any, bboxId: string) => {
    if (el) {
      detailLabelInputRefs.value.set(bboxId, el)
    } else {
      detailLabelInputRefs.value.delete(bboxId)
    }
  }
  
  // 详情编辑标签
  const handleDetailEditLabel = (bboxId: string) => {
    const bbox = detailBboxes.value.find(b => b.id === bboxId)
    if (bbox) {
      bbox.editing = true
      nextTick(() => {
        const inputRef = detailLabelInputRefs.value.get(bboxId)
        if (inputRef && inputRef.focus) {
          inputRef.focus()
        }
      })
    }
  }
  
  // 详情标签失焦
  const handleDetailLabelBlur = (bboxId: string) => {
    const bbox = detailBboxes.value.find(b => b.id === bboxId)
    if (bbox) {
      bbox.editing = false
    }
  }
  
  // 删除详情bbox
  const handleDeleteDetailBbox = () => {
    if (!detailSelectedBboxId.value) {
      ElMessage.warning('请先选择一个标注框')
      return
    }
    
    const index = detailBboxes.value.findIndex(b => b.id === detailSelectedBboxId.value)
    if (index !== -1) {
      detailBboxes.value.splice(index, 1)
      detailSelectedBboxId.value = null
      ElMessage.success('已删除标注框')
    }
  }
  
  // 保存详情标注
  const handleSaveDetailAnnotation = async () => {
    if (!viewingAnnotation.value) return
    
    isSavingDetail.value = true
    const loading = ElLoading.service({
      lock: true,
      text: '正在保存修改...',
      background: 'rgba(0, 0, 0, 0.7)'
    })
    
    try {
      const response = await fetch(
        getApiUrl(`${API_ENDPOINTS.UPDATE_ANNOTATION}/${viewingAnnotation.value.id}`),
        {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            page_name: viewingAnnotation.value.page_name,
            page_description: viewingAnnotation.value.page_description || '',
            bboxes: detailBboxes.value.map(bbox => ({
              x1: Math.round(bbox.x1),
              y1: Math.round(bbox.y1),
              x2: Math.round(bbox.x2),
              y2: Math.round(bbox.y2),
              component_name: bbox.component_name
            })),
            notes: viewingAnnotation.value.notes
          })
        }
      )
      
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      
      const result = await response.json()
      loading.close()
      
      if (result.success) {
        ElMessage.success('修改保存成功')
        // 更新当前查看的标注数据
        if (viewingAnnotation.value) {
          viewingAnnotation.value.page_name = result.annotation?.page_name || viewingAnnotation.value.page_name
        }
        // 重新加载列表
        loadAnnotationList()
      } else {
        ElMessage.error(result.error || '保存失败')
      }
    } catch (error) {
      loading.close()
      const errorMessage = error instanceof Error ? error.message : '未知错误'
      ElMessage.error(`保存修改失败: ${errorMessage}`)
      console.error('保存修改失败:', error)
    } finally {
      isSavingDetail.value = false
    }
  }
  
  // 监听视图模式变化，更新详情图片尺寸
  watch(viewMode, (newMode, oldMode) => {
    // 清理旧的 ResizeObserver
    if (oldMode === 'view' && resizeObserver) {
      resizeObserver.disconnect()
      resizeObserver = null
    }
    if (resizeObserverTimer) {
      clearTimeout(resizeObserverTimer)
      resizeObserverTimer = null
    }

    if (newMode === 'view') {
      nextTick(() => {
        // 使用更长的延迟确保图片在iPad上也能完成渲染
        setTimeout(() => {
          updateDetailImageSize()

          // 设置 ResizeObserver 监听容器大小变化（使用防抖）
          if (imageContainer.value && !resizeObserver) {
            resizeObserver = new ResizeObserver(() => {
              handleResizeObserverChange()
            })
            resizeObserver.observe(imageContainer.value)
          }
        }, 500)
      })
    }
  })
  
  // 生命周期
  onMounted(() => {
    // 默认加载列表
    loadAnnotationList()

    // 监听窗口大小变化
    window.addEventListener('resize', handleResize)

    // 监听图片加载（仅在编辑器模式下）
    if (cameraImage.value) {
      cameraImage.value.addEventListener('load', updateImageDisplaySize)
    }
  })

  onBeforeUnmount(() => {
    // 清理 WebSocket 连接
    disconnect()

    // 移除resize事件监听
    window.removeEventListener('resize', handleResize)
    if (cameraImage.value) {
      cameraImage.value.removeEventListener('load', updateImageDisplaySize)
    }
    // 清理 ResizeObserver
    if (resizeObserver) {
      resizeObserver.disconnect()
      resizeObserver = null
    }
    // 清理定时器
    if (resizeObserverTimer) {
      clearTimeout(resizeObserverTimer)
      resizeObserverTimer = null
    }
  })
  </script>
  
  <style scoped>
  /* 全局 box-sizing 设置 */
  *, *::before, *::after {
    box-sizing: border-box;
  }

  .auto-annotation-container {
    height: 100%;
    display: flex;
    flex-direction: column;
    background-color: #ffffff;
    box-sizing: border-box;
  }
  
  .annotation-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 20px;
    border-bottom: 1px solid #e0e0e0;
  }
  
  .header-left {
    display: flex;
    flex-direction: column;
    gap: 12px;
    flex: 1;
  }
  
  .annotation-header h2 {
    color: #2c3e50;
    font-size: 24px;
    font-weight: 600;
    margin: 0;
  }
  
  .annotation-info-bar {
    display: flex;
    align-items: center;
    gap: 24px;
    flex-wrap: wrap;
    padding: 12px 0;
  }
  
  .info-item {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
  }
  
  .info-label {
    color: #666;
    font-weight: 500;
    white-space: nowrap;
  }
  
  .info-value {
    color: #2c3e50;
    font-weight: 500;
  }
  
  .page-name-input {
    width: 200px;
  }

  .page-description-input {
    width: 300px;
  }

  .page-info-display {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .page-info-item {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 14px;
  }

  .header-controls {
    display: flex;
    gap: 12px;
  }
  
  .header-controls .el-button {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  
  .btn-icon {
    font-size: 16px;
    display: flex;
    align-items: center;
  }
  
  .btn-text {
    font-size: 14px;
  }
  
  .annotation-content {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    position: relative;
    overflow: hidden;
    padding: 20px;
    /* 使用 box-sizing 确保 padding 包含在高度计算内 */
    box-sizing: border-box;
    /* 防止 flexbox 子元素溢出 */
    min-height: 0;
    min-width: 0;
  }

  .camera-image-wrapper {
    position: relative;
    width: 100%;
    height: 100%;
    max-width: 100%;
    max-height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    user-select: none;
    -webkit-user-select: none;
    overflow: hidden; /* 防止图片溢出 */
    /* 防止 flexbox 子元素溢出 */
    min-height: 0;
    min-width: 0;
  }

  .image-container {
    position: relative;
    width: 100%;
    height: 100%;
    min-height: 0;
    min-width: 0;
  }

  .image-wrapper {
    position: absolute;
    /* 位置和尺寸由 Vue 的 computed 属性控制 */
  }

  .camera-image {
    /* 样式由 Vue 的 computed 属性控制 */
  }
  
  .no-video {
    color: #999;
    font-size: 18px;
    text-align: center;
  }
  
  .bbox-overlay {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
    z-index: 1000;
    /* overlay 现在覆盖 image-wrapper，与图片尺寸完全一致 */
  }
  
  .bbox-box {
    position: absolute;
    border: 2px solid #3498db;
    background-color: rgba(52, 152, 219, 0.1);
    pointer-events: auto;
    cursor: move;
    z-index: 1001;
    min-width: 20px;
    min-height: 20px;
  }
  
  .bbox-box.bbox-selected {
    border-color: #e74c3c;
    background-color: rgba(231, 76, 60, 0.15);
    box-shadow: 0 0 0 2px rgba(231, 76, 60, 0.3);
  }
  
  .bbox-label {
    position: absolute;
    top: -24px;
    left: 0;
    background-color: rgba(0, 0, 0, 0.8);
    color: white;
    padding: 2px 6px;
    font-size: 12px;
    font-weight: bold;
    border-radius: 2px;
    white-space: nowrap;
    pointer-events: auto;
    cursor: text;
    min-width: 50px;
  }
  
  .label-input {
    width: 150px;
  }
  
  .bbox-resize-handle {
    position: absolute;
    width: 8px;
    height: 8px;
    background-color: #e74c3c;
    border: 1px solid white;
    border-radius: 50%;
    pointer-events: auto;
    cursor: pointer;
    z-index: 1002;
  }
  
  .bbox-resize-handle.resize-nw {
    cursor: nw-resize;
  }
  
  .bbox-resize-handle.resize-ne {
    cursor: ne-resize;
  }
  
  .bbox-resize-handle.resize-sw {
    cursor: sw-resize;
  }
  
  .bbox-resize-handle.resize-se {
    cursor: se-resize;
  }
  
  .bbox-resize-handle.resize-n {
    cursor: n-resize;
  }
  
  .bbox-resize-handle.resize-s {
    cursor: s-resize;
  }
  
  .bbox-resize-handle.resize-e {
    cursor: e-resize;
  }
  
  .bbox-resize-handle.resize-w {
    cursor: w-resize;
  }
  
  /* 列表视图样式 */
  .annotation-list-view {
    height: 100%;
    display: flex;
    flex-direction: column;
    padding: var(--spacing-sm);
    background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
    min-height: 100vh;
  }
  
  .list-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;
    padding: 20px 24px;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    border-radius: 12px;
    box-shadow: 0 6px 20px rgba(102, 126, 234, 0.2);
  }
  
  .header-title-section {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  
  .header-icon {
    font-size: 28px;
    filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.2));
  }
  
  .list-header h2 {
    color: #ffffff;
    font-size: 24px;
    font-weight: 700;
    margin: 0;
    text-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
  }
  
  .record-count {
    color: #ffffff;
    font-size: 14px;
    font-weight: 600;
    padding: 6px 14px;
    background: rgba(0, 0, 0, 0.2);
    border-radius: 8px;
    backdrop-filter: blur(10px);
    border: 1px solid rgba(255, 255, 255, 0.2);
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
  }
  
  .add-btn {
    box-shadow: 0 4px 12px rgba(255, 255, 255, 0.3);
    font-weight: 600;
    transition: all 0.3s ease;
  }
  
  .add-btn:hover {
    transform: translateY(-2px);
    box-shadow: 0 6px 16px rgba(255, 255, 255, 0.4);
  }
  
  .list-content {
    flex: 1;
    overflow: auto;
    background: #ffffff;
    border-radius: 12px;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.08);
    padding: 0;
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }

  .pagination-container {
    display: flex;
    justify-content: center;
    align-items: center;
    padding: 20px;
    border-top: 1px solid #ebeef5;
    background-color: #fafafa;
  }

  /* 表格样式美化 */
  .annotation-table {
    border-radius: 12px;
    overflow: hidden;
  }
  
  .annotation-table :deep(.el-table__header) {
    background: linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%);
  }
  
  .annotation-table :deep(.el-table__header th) {
    background: transparent;
    color: #334155;
    font-weight: 600;
    font-size: 14px;
    padding: 16px 0;
    border-bottom: 2px solid #e2e8f0;
  }
  
  .annotation-table :deep(.el-table__body tr) {
    transition: all 0.2s ease;
  }
  
  .annotation-table :deep(.el-table__body tr:hover) {
    background-color: #f8fafc !important;
    transform: scale(1.01);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05);
  }
  
  .annotation-table :deep(.table-row-even) {
    background-color: #fafbfc;
  }
  
  .annotation-table :deep(.table-row-odd) {
    background-color: #ffffff;
  }
  
  .annotation-table :deep(.el-table__body td) {
    padding: 16px 0;
    border-bottom: 1px solid #f1f5f9;
  }
  
  /* ID 徽章样式 */
  .id-badge {
    display: inline-block;
    padding: 4px 10px;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    color: #ffffff;
    border-radius: 6px;
    font-weight: 600;
    font-size: 12px;
    min-width: 32px;
    text-align: center;
    box-shadow: 0 2px 4px rgba(102, 126, 234, 0.2);
  }
  
  /* 页面名称单元格样式 */
  .page-name-cell {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .page-icon {
    font-size: 16px;
  }

  .page-name-text {
    color: #334155;
    font-weight: 500;
    font-size: 14px;
  }

  /* 页面描述单元格样式 */
  .page-description-cell {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .description-icon {
    font-size: 16px;
  }

  .description-text {
    color: #64748b;
    font-weight: 400;
    font-size: 13px;
    line-height: 1.4;
  }

  /* 标注数量徽章样式 */
  .count-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    background: linear-gradient(135deg, #f0f9ff 0%, #e0f2fe 100%);
    border: 1px solid #bae6fd;
    border-radius: 8px;
    color: #0369a1;
    font-weight: 600;
  }
  
  .count-icon {
    font-size: 14px;
  }
  
  .count-value {
    font-size: 15px;
    font-weight: 700;
  }
  
  .count-unit {
    font-size: 12px;
    color: #0284c7;
  }
  
  /* 时间单元格样式 */
  .time-cell {
    display: flex;
    align-items: center;
    gap: 8px;
    color: #64748b;
    font-size: 13px;
  }
  
  .time-icon {
    font-size: 14px;
  }
  
  .time-text {
    font-weight: 500;
  }
  
  /* 操作按钮样式 */
  .action-buttons {
    display: flex;
    gap: 8px;
    justify-content: center;
  }
  
  .action-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-weight: 500;
    transition: all 0.2s ease;
  }
  
  .action-btn:hover {
    transform: translateY(-1px);
    box-shadow: 0 4px 8px rgba(0, 0, 0, 0.15);
  }
  
  .view-btn {
    background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
    border: none;
  }
  
  .delete-btn {
    background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
    border: none;
  }
  
  .action-btn .btn-icon {
    font-size: 14px;
  }
  
  /* 空状态样式 */
  .annotation-table :deep(.el-table__empty-block) {
    padding: 60px 20px;
    background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
  }
  
  .annotation-table :deep(.el-table__empty-text) {
    color: #64748b;
    font-size: 14px;
    font-weight: 500;
  }
  
  /* 查看详情视图样式 */
  .annotation-view-view {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
  
  .detail-info-section {
    padding: 15px 20px;
    background-color: #f5f5f5;
    border-bottom: 1px solid #e0e0e0;
  }
  
  .detail-info-section p {
    margin: 8px 0;
    font-size: 14px;
    color: #333;
  }
  
  .camera-image-wrapper.adding-bbox-mode {
    cursor: crosshair;
  }
  
  .camera-image-wrapper.adding-bbox-mode .camera-image {
    cursor: crosshair;
  }
  
  .bbox-box.creating-bbox {
    border-style: dashed;
    border-color: #2ecc71;
    background-color: rgba(46, 204, 113, 0.1);
  }
  </style>
