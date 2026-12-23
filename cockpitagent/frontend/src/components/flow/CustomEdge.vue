<template>
  <BaseEdge
    :id="id"
    :source="source"
    :target="target"
    :source-handle-id="sourceHandleId"
    :target-handle-id="targetHandleId"
    :style="style"
    :data="data"
    :label="labelText"
    :label-style="edgeLabelStyle"
    :label-show-bg="true"
    :label-bg-style="labelBgStyle"
  />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { BaseEdge } from '@vue-flow/core'

interface EdgeData {
  condition?: string
  conditionValue?: boolean
}

// 定义 props
const props = withDefaults(defineProps<{
  id?: string
  source?: string
  target?: string
  sourceHandleId?: string | null
  targetHandleId?: string | null
  label?: string
  data?: EdgeData
  style?: any
}>(), {
  data: () => ({})
})

// 计算标签文本（只在有 conditionValue 时才显示标签）
const labelText = computed(() => {
  // 只有当边有明确的 conditionValue 时才显示标签（条件节点的边）
  // 使用 'conditionValue' in data 来检查属性是否存在，包括继承的属性
  const hasConditionValue = props.data && Object.prototype.hasOwnProperty.call(props.data, 'conditionValue')

  if (hasConditionValue) {
    return props.data?.condition || props.label || ''
  }
  // 非条件节点的边不显示标签
  return ''
})

// 边标签文本样式（只在有条件值时应用颜色）
const edgeLabelStyle = computed(() => {
  const hasConditionValue = props.data && Object.prototype.hasOwnProperty.call(props.data, 'conditionValue')

  if (!hasConditionValue) {
    return {}
  }

  return {
    fontSize: '12px',
    fontWeight: '500',
    fill: props.data?.conditionValue ? '#67c23a' : '#f56c6c'
  }
})

// 标签背景样式
const labelBgStyle = computed(() => ({
  fill: '#fff',
  fillOpacity: 1
}))
</script>

<style scoped>
/* 不需要额外的样式 */
</style>
