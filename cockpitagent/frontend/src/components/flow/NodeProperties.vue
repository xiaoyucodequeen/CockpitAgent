<template>
  <el-form :model="formData" label-width="100px" label-position="left">
    <!-- 基础属性 -->
    <el-divider content-position="left">基础属性</el-divider>

    <el-form-item label="节点类型">
      <el-tag>{{ getNodeTypeLabel(node.data.type) }}</el-tag>
    </el-form-item>

    <el-form-item label="所属分组" v-if="canHaveParentNode">
      <el-select
        v-model="formData.parentNode"
        placeholder="请选择分组"
        :disabled="isOnlyNodeInGroup || !isActionOrConditionNode"
        @change="handleChange('parentNode', formData.parentNode)"
      >
        <el-option
          v-for="groupNode in groupNodes"
          :key="groupNode.id"
          :label="groupNode.data.description || groupNode.data.label"
          :value="groupNode.id"
        />
      </el-select>
      <div v-if="isOnlyNodeInGroup" style="color: #909399; font-size: 12px; margin-top: 4px;">
        该分组内至少需要保留一个动作或条件组件
      </div>
      <div v-if="!formData.parentNode && isActionOrConditionNode" style="color: #f56c6c; font-size: 12px; margin-top: 4px;">
        动作和条件节点必须关联到一个分组
      </div>
    </el-form-item>

    <el-form-item label="描述">
      <el-input
        v-model="formData.description"
        type="textarea"
        :rows="3"
        placeholder="请输入步骤描述"
        @change="handleChange('description', formData.description)"
      />
      <div v-if="node.data.type === NodeType.ACTION" style="color: #909399; font-size: 12px; margin-top: 4px;">
        描述此动作节点的具体操作内容
      </div>
    </el-form-item>

    <!-- 条件节点只需要描述，不需要其他属性 -->
  </el-form>
</template>

<script setup lang="ts">
import { reactive, watch, computed } from 'vue'
import { NodeType, NodeData } from '@/types/flow'

// Props
interface Props {
  node: {
    id: string
    data: NodeData
    parentNode?: string
  }
  template: any
  groupNodes?: Array<{
    id: string
    data: NodeData
  }>
  allNodes?: Array<{
    id: string
    data: NodeData
    parentNode?: string
  }>
}

const props = defineProps<Props>()

// 判断节点是否可以拥有父节点（排除开始、结束和分组节点）
const canHaveParentNode = computed(() => {
  return props.node.data.type !== NodeType.START &&
         props.node.data.type !== NodeType.END &&
         props.node.data.type !== NodeType.GROUP
})

// 判断节点是否为动作或条件节点
const isActionOrConditionNode = computed(() => {
  return props.node.data.type === NodeType.ACTION ||
         props.node.data.type === NodeType.CONDITION
})

// 判断节点是否是其所属分组内唯一的动作/条件节点
const isOnlyNodeInGroup = computed(() => {
  // 如果节点没有父节点，不适用此限制
  if (!props.node.parentNode) {
    return false
  }

  // 获取所有属于同一分组的动作/条件节点
  const siblings = props.allNodes?.filter(n =>
    n.parentNode === props.node.parentNode &&
    (n.data.type === NodeType.ACTION || n.data.type === NodeType.CONDITION)
  ) || []

  // 如果只有当前节点，则是唯一节点
  return siblings.length === 1
})

// Emits
const emit = defineEmits<{
  update: [nodeId: string, key: string, value: any]
}>()

// 表单数据 - 只保留描述和父节点
const formData = reactive<Record<string, any>>({
  description: '',
  parentNode: ''
})

// 初始化表单数据
function initFormData() {
  Object.assign(formData, {
    description: props.node.data.description || '',
    parentNode: props.node.data.parentNode || ''
  })
}

// 监听节点变化，重新初始化表单数据
watch(() => props.node, () => {
  initFormData()
}, { immediate: true })

// 处理属性变化
function handleChange(key: string, value: any) {
  emit('update', props.node.id, key, value)
}

// 获取节点类型标签
function getNodeTypeLabel(type: NodeType): string {
  const labelMap: Record<NodeType, string> = {
    [NodeType.START]: '开始',
    [NodeType.ACTION]: '动作',
    [NodeType.CONDITION]: '条件判断',
    [NodeType.END]: '结束',
    [NodeType.GROUP]: '分组'
  }
  return labelMap[type] || type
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

:deep(.el-input-number) {
  width: 100%;
}
</style>
