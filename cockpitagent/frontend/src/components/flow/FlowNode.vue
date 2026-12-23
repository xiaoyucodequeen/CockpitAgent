<template>
  <div class="flow-node-wrapper" :class="[`node-wrapper-${data.type}`, className]">
    <!-- 删除按钮 - 放在包装器外部 -->
    <div
      class="node-actions"
      v-if="data.type !== NodeType.START && data.type !== NodeType.END"
    >
      <el-button
        :icon="Delete"
        type="danger"
        size="small"
        circle
        @click.stop="handleDelete"
      />
    </div>

    <!-- 节点主体 -->
    <div
      :class="['flow-node', `node-${data.type}`, { selected }, `execution-${currentExecutionStatus}`]"
      @click="handleClick"
    >
      <!-- 分组节点：双击层 -->
      <template v-if="data.type === NodeType.GROUP">
        <div class="group-double-click-layer" @dblclick.stop="handleDoubleClick"></div>
      </template>

      <!-- 分组节点：标题在边框外侧左上角 -->
      <template v-if="data.type === NodeType.GROUP">
        <div class="group-node-label" @dblclick.stop="handleDoubleClick">
          <el-icon :size="16" :color="iconColor" class="label-icon">
            <component :is="iconComponent" />
          </el-icon>
          <span class="label-text">{{ data.description || data.label || data.type }}</span>
        </div>
      </template>

      <!-- 其他节点：内容在节点内部 -->
      <template v-else>
        <!-- 节点内容 -->
        <div class="node-content">
          <!-- 执行状态图标 -->
          <div v-if="currentExecutionStatus === 'running'" class="execution-indicator">
            <el-icon class="is-loading">
              <Loading />
            </el-icon>
          </div>
          <div v-else-if="currentExecutionStatus === 'completed'" class="execution-indicator success">
            <el-icon>
              <SuccessFilled />
            </el-icon>
          </div>
          <div v-else-if="currentExecutionStatus === 'failed'" class="execution-indicator error">
            <el-icon>
              <CircleCloseFilled />
            </el-icon>
          </div>

          <el-icon :size="20" :color="iconColor" class="node-icon">
            <component :is="iconComponent" />
          </el-icon>
          <span class="node-label">{{ data.description || data.label || data.type }}</span>
        </div>
      </template>

      <!-- Handle（连接点） - 所有节点改为上下连接 -->
      <!-- 开始节点：只有输出连接点（底部） -->
      <template v-if="data.type === NodeType.START">
        <Handle
          type="source"
          :position="Position.Bottom"
        />
      </template>

      <!-- 结束节点：只有输入连接点（顶部） -->
      <template v-else-if="data.type === NodeType.END">
        <Handle
          type="target"
          :position="Position.Top"
        />
      </template>

      <!-- 动作节点：顶部输入，底部输出 -->
      <template v-else-if="data.type === NodeType.ACTION">
        <Handle type="target" :position="Position.Top" />
        <Handle type="source" :position="Position.Bottom" />
      </template>

      <!-- 条件节点的 Handle - 顶部输入，底部和左右输出 -->
      <template v-if="data.type === NodeType.CONDITION">
        <!-- 顶部顶点 (50%, 0%) - 输入连接点 -->
        <Handle
          id="condition-top"
          type="target"
          :position="Position.Top"
        />
        <!-- 右侧顶点 (100%, 50%) - 输出连接点 -->
        <Handle
          id="condition-right"
          type="source"
          :position="Position.Right"
        />
        <!-- 底部顶点 (50%, 100%) - 输出连接点 -->
        <Handle
          id="condition-bottom"
          type="source"
          :position="Position.Bottom"
        />
        <!-- 左侧顶点 (0%, 50%) - 输出连接点 -->
        <Handle
          id="condition-left"
          type="source"
          :position="Position.Left"
        />
      </template>

      <!-- 分组节点 - 无连接点，用于视觉分组 -->
      <template v-if="data.type === NodeType.GROUP">
        <!-- 调整大小手柄，使用绿色 -->
        <NodeResizer :min-width="200" :min-height="150" color="#10b981" />
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { Handle, Position } from '@vue-flow/core'
import { NodeResizer } from '@vue-flow/node-resizer'
import '@vue-flow/node-resizer/dist/style.css'
import {
  Delete,
  Check,
  Tools,
  QuestionFilled,
  CircleCheck,
  FolderOpened,
  Loading,
  SuccessFilled,
  CircleCloseFilled
} from '@element-plus/icons-vue'
import {
  NodeType,
  NodeData
} from '@/types/flow'

// Props - Vue Flow 会自动传递这些属性
const props = defineProps<{
  id: string
  data: NodeData
  selected?: boolean
  type?: string
  executionStatus?: 'pending' | 'running' | 'completed' | 'failed' | null
  className?: string
}>()

// 获取图标组件
const iconComponent = computed(() => {
  const iconMap: Record<NodeType, any> = {
    [NodeType.START]: Check,
    [NodeType.ACTION]: Tools,
    [NodeType.CONDITION]: QuestionFilled,
    [NodeType.END]: CircleCheck,
    [NodeType.GROUP]: FolderOpened
  }
  return iconMap[props.data.type] || Tools
})

// 获取图标颜色
const iconColor = computed(() => {
  const colorMap: Record<NodeType, string> = {
    [NodeType.START]: '#67c23a',
    [NodeType.ACTION]: '#409eff',
    [NodeType.CONDITION]: '#e6a23c',
    [NodeType.END]: '#f56c6c',
    [NodeType.GROUP]: '#909399'
  }
  return colorMap[props.data.type] || '#409eff'
})

// 获取执行状态（优先从节点的 data 中获取，其次从 props 中获取）
const currentExecutionStatus = computed(() => {
  // 优先使用节点数据中存储的执行状态
  if (props.data.executionStatus) {
    return props.data.executionStatus
  }
  // 如果节点数据中没有，则使用 props 传入的 executionStatus
  return props.executionStatus || null
})

// 处理点击
function handleClick() {
  // 点击事件由父组件处理
}

// 处理双击 - GROUP 节点自动调整大小
function handleDoubleClick(event: MouseEvent) {
  console.log('[FlowNode] 双击节点:', props.id, '类型:', props.data.type)
  if (props.data.type === NodeType.GROUP) {
    event.stopPropagation()
    console.log('[FlowNode] 触发 GROUP 节点双击事件')
    // 触发自定义事件到父组件（FlowDesigner）
    const customEvent = new CustomEvent('node-double-click', {
      detail: { nodeId: props.id },
      bubbles: true
    })
    window.dispatchEvent(customEvent)
  }
}

// 处理删除
function handleDelete() {
  // 触发自定义事件到父组件
  const event = new CustomEvent('node-delete-request', {
    detail: { nodeId: props.id },
    bubbles: true
  })
  window.dispatchEvent(event)
}
</script>

<style scoped>
/* 包装器 - 用于放置删除按钮 */
.flow-node-wrapper {
  position: relative;
}

.flow-node {
  min-width: 100%;
  min-height: 100%;
  background: #fff;
  transition: all 0.2s;
  position: relative;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}

.flow-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
}

.flow-node.selected {
  box-shadow: 0 0 0 2px rgba(64, 158, 255, 0.3);
}

/* 执行状态样式 */
.flow-node.execution-running {
  animation: pulse-running 1.5s ease-in-out infinite;
  box-shadow: 0 0 0 3px rgba(64, 158, 255, 0.4);
  /* 闪烁边框动画 */
  animation: border-blink 0.8s ease-in-out infinite alternate;
}

.flow-node.execution-pending {
  border-color: #e6a23c !important;
  background: linear-gradient(135deg, #fff7e6 0%, #fff 100%);
}

.flow-node.execution-completed {
  background: linear-gradient(135deg, #f0f9ff 0%, #e6f7e6 100%);
  border-color: #67c23a !important;
}

.flow-node.execution-failed {
  background: linear-gradient(135deg, #fef0f0 0%, #fff 100%);
  border-color: #f56c6c !important;
}

@keyframes pulse-running {
  0%, 100% {
    box-shadow: 0 0 0 3px rgba(64, 158, 255, 0.4);
  }
  50% {
    box-shadow: 0 0 0 6px rgba(64, 158, 255, 0.2);
  }
}

/* 边框闪烁动画 - 用于正在执行的节点 */
@keyframes border-blink {
  0% {
    border-color: #409eff;
    box-shadow: 0 0 0 0 rgba(64, 158, 255, 0.7);
  }
  50% {
    border-color: #66b1ff;
    box-shadow: 0 0 0 8px rgba(64, 158, 255, 0);
  }
  100% {
    border-color: #409eff;
    box-shadow: 0 0 0 0 rgba(64, 158, 255, 0.7);
  }
}

/* 开始节点 - 圆角矩形 */
.node-start {
  border: 2px solid #67c23a;
  border-radius: 25px;
  background: linear-gradient(135deg, #f0f9ff 0%, #fff 100%);
}

.node-start .node-content {
  padding: 12px;
}

/* 结束节点 - 圆角矩形（红色边框） */
.node-end {
  border: 2px solid #f56c6c;
  border-radius: 25px;
  background: linear-gradient(135deg, #fef0f0 0%, #fff 100%);
}

.node-end .node-content {
  padding: 12px;
}

/* 动作节点 - 矩形 */
.node-action {
  border: 2px solid #409eff;
  border-radius: 4px;
  background: linear-gradient(135deg, #f0f9ff 0%, #fff 100%);
  min-width: 100px;  /* 设置最小宽度，便于居中计算 */
}

.node-action .node-content {
  padding: 12px;
}

/* 条件判断节点 - 改为矩形 */
.node-condition {
  position: relative;
  min-width: 100px;  /* 设置最小宽度，便于居中计算，与动作节点保持一致 */
  background: linear-gradient(135deg, #fff7e6 0%, #fff 100%);
  border: 2px solid #e6a23c;
  border-radius: 4px;
  transition: all 0.2s;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}

.node-condition:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
}

.node-condition .node-content {
  padding: 12px;
}

/* 等待节点 - 矩形 */
.node-wait {
  border: 2px solid #909399;
  border-radius: 4px;
  background: linear-gradient(135deg, #f5f7fa 0%, #fff 100%);
}

.node-wait .node-content {
  padding: 12px;
}

/* 分组节点 - 虚线边框矩形 */
.node-group {
  border: 2px dashed #10b981;
  border-radius: 4px;
  background: rgba(16, 185, 129, 0.1);
  position: relative;
  min-height: 100%;
  min-width: 100%;
}

/* 分组节点双击层 - 覆盖整个节点 */
.group-double-click-layer {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 1;
  cursor: pointer;
}

/* 分组节点标签 - 位于边框外侧左上角 */
.group-node-label {
  position: absolute;
  top: -24px;
  left: 0;
  display: flex;
  align-items: center;
  gap: 4px;
  background: rgba(16, 185, 129, 0.9);
  color: white;
  padding: 2px 8px;
  border-radius: 4px 4px 0 0;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  z-index: 10;
}

.group-node-label .label-icon {
  flex-shrink: 0;
}

.group-node-label .label-text {
  line-height: 1;
}

/* 禁用分组节点的默认边框和样式 */
/* .flow-node-wrapper.node-wrapper-group .flow-node {
  border: none !important;
  box-shadow: none !important;
  outline: none !important;
} */

/* 选中时也不添加边框和阴影 */
/* .flow-node-wrapper.node-wrapper-group .flow-node.selected {
  border: none !important;
  box-shadow: none !important;
  outline: none !important;
} */

/* 分组节点内容 */
.node-group .node-content {
  padding: 12px;
}

/* 分组节点选中时不显示任何选中效果 */
/* .flow-node.selected .node-group {
  border: none !important;
  box-shadow: none !important;
  outline: none !important;
} */

/* 彻底移除分组节点包装器的所有边框效果 */
/* .flow-node-wrapper.node-wrapper-group {
  outline: none !important;
}

.flow-node-wrapper.node-wrapper-group * {
  outline: none !important;
} */

.node-content {
  display: flex;
  align-items: center;
  gap: 8px;
}

.node-icon {
  flex-shrink: 0;
}

.node-actions {
  position: absolute;
  top: -12px;
  right: -12px;
  display: none;
  z-index: 1000;
}

/* 当悬停在包装器上时显示删除按钮 */
.flow-node-wrapper:hover .node-actions {
  display: block;
}

/* 选中状态增强 */
.flow-node.selected .node-start {
  border-color: #67c23a;
  box-shadow: 0 0 0 3px rgba(103, 194, 58, 0.2);
}

.flow-node.selected .node-end {
  border-color: #f56c6c;
  box-shadow: 0 0 0 3px rgba(245, 108, 108, 0.2);
}

.flow-node.selected .node-action {
  border-color: #409eff;
  box-shadow: 0 0 0 3px rgba(64, 158, 255, 0.2);
}

.flow-node.selected .node-condition {
  border-color: #e6a23c;
  box-shadow: 0 0 0 3px rgba(230, 162, 60, 0.2);
}

.flow-node.selected .node-wait {
  border-color: #909399;
  box-shadow: 0 0 0 3px rgba(144, 147, 153, 0.2);
}

/* Handle（连接点）样式 - 增大可点击区域 */
:deep(.vue-flow__handle) {
  width: 16px;
  height: 16px;
  background: #fff;
  border: 2px solid #b1b1b7;
  border-radius: 50%;
  transition: all 0.2s;
}

/* 连接点悬停效果 - 当悬停在节点或包装器上时 */
.flow-node-wrapper:hover :deep(.vue-flow__handle) {
  width: 20px;
  height: 20px;
  border-color: #409eff;
  background: #e6f7ff;
}

/* 连接点连接时的样式 */
:deep(.vue-flow__handle.connecting) {
  background: #409eff;
  border-color: #409eff;
  transform: scale(1.2);
}

/* 分组节点的 NodeResizer 样式覆盖 - 确保绿色主题 */
.flow-node-wrapper.node-wrapper-group :deep(.vue-flow__resize-control.handle) {
  background-color: #10b981;
  border-color: #10b981;
}

.flow-node-wrapper.node-wrapper-group :deep(.vue-flow__resize-control.line) {
  border-color: #10b981;
}
.vue-flow__node.vue-flow__node-custom.nopan.draggable.selected.selectable .selected{
  z-index: -1 !important;
}

/* 执行状态图标样式 */
.execution-indicator {
  position: absolute;
  top: -8px;
  right: -8px;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 10;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
}

.execution-indicator.success {
  background: #67c23a;
  color: #fff;
}

.execution-indicator.error {
  background: #f56c6c;
  color: #fff;
}

.execution-indicator .el-icon {
  font-size: 16px;
}

/* 正在执行时的旋转动画 */
.execution-indicator .el-icon.is-loading {
  animation: rotate 1s linear infinite;
}

@keyframes rotate {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

/* 节点内容添加右侧padding以容纳状态图标 */
.flow-node.execution-running .node-content,
.flow-node.execution-completed .node-content,
.flow-node.execution-failed .node-content {
  padding-right: 30px;
}
</style>
