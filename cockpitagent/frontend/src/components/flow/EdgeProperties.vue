<template>
  <el-form :model="formData" label-width="100px" label-position="left">
    <!-- 基础属性 -->
    <el-divider content-position="left">连线属性</el-divider>

    <el-form-item label="源节点">
      <el-tag>{{ getSourceNodeLabel(edge.source) }}</el-tag>
    </el-form-item>

    <el-form-item label="目标节点">
      <el-tag>{{ getTargetNodeLabel(edge.target) }}</el-tag>
    </el-form-item>

    <!-- 条件节点的连线属性 -->
    <template v-if="isConditionEdge">
      <el-divider content-position="left">条件属性</el-divider>

      <el-form-item label="条件结果">
        <el-radio-group v-model="formData.conditionValue" @change="handleChange('conditionValue', formData.conditionValue)">
          <el-radio :label="true">成功</el-radio>
          <el-radio :label="false">失败</el-radio>
        </el-radio-group>
      </el-form-item>

      <el-form-item label="条件标签">
        <el-input
          v-model="formData.condition"
          placeholder="例如：成功、失败"
          @change="handleChange('condition', formData.condition)"
        />
      </el-form-item>
    </template>
  </el-form>
</template>

<script setup lang="ts">
import { reactive, watch, computed } from 'vue'
import { EdgeData } from '@/types/flow'

// Props
interface Props {
  edge: {
    id: string
    source: string
    target: string
    label?: string
    data?: EdgeData
  }
  sourceNode?: {
    id: string
    data: any
  }
  targetNode?: {
    id: string
    data: any
  }
}

const props = defineProps<Props>()

// Emits
const emit = defineEmits<{
  update: [edgeId: string, key: string, value: any]
}>()

// 表单数据
const formData = reactive<Record<string, any>>({
  condition: '',
  conditionValue: true
})

// 判断是否是条件节点的连线
const isConditionEdge = computed(() => {
  return props.sourceNode?.data?.type === 'condition'
})

// 初始化表单数据
function initFormData() {
  if (props.edge.data) {
    formData.condition = props.edge.data.condition || ''
    formData.conditionValue = props.edge.data.conditionValue !== undefined ? props.edge.data.conditionValue : true
  } else {
    formData.condition = props.edge.label || ''
    formData.conditionValue = true
  }
}

// 监听边变化，重新初始化表单数据
watch(() => props.edge, () => {
  initFormData()
}, { immediate: true })

// 处理属性变化
function handleChange(key: string, value: any) {
  emit('update', props.edge.id, key, value)

  // 如果修改了条件值，同步更新标签
  if (key === 'conditionValue') {
    formData.condition = value ? '成功' : '失败'
    emit('update', props.edge.id, 'condition', formData.condition)
  }
}

// 获取源节点标签
function getSourceNodeLabel(sourceId: string): string {
  if (props.sourceNode) {
    return props.sourceNode.data.description || props.sourceNode.data.label || sourceId
  }
  return sourceId
}

// 获取目标节点标签
function getTargetNodeLabel(targetId: string): string {
  if (props.targetNode) {
    return props.targetNode.data.description || props.targetNode.data.label || targetId
  }
  return targetId
}
</script>

<style scoped>
:deep(.el-divider__text) {
  font-weight: 500;
  color: #409eff;
}

:deep(.el-form-item) {
  margin-bottom: 16px;
}

:deep(.el-form-item__label) {
  font-size: 13px;
  color: #666;
}
</style>
