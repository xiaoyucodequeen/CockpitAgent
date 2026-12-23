<template>
  <el-dialog
    :model-value="modelValue"
    @update:model-value="$emit('update:modelValue', $event)"
    title="执行示教任务"
    width="600px"
    :close-on-click-modal="false"
  >
    <div v-if="task">
      <el-form :model="form" label-width="120px">
        <el-form-item label="任务名称">
          <span>{{ task.name }}</span>
        </el-form-item>
        <el-form-item label="任务描述">
          <span>{{ task.description || '暂无描述' }}</span>
        </el-form-item>
        <el-form-item label="步骤总数">
          <el-tag>{{ task.total_steps }}</el-tag>
        </el-form-item>

        <el-divider />

        <el-form-item label="循环次数">
          <el-input-number
            v-model="form.loop_count"
            :min="1"
            :max="1000"
            :precision="0"
            style="width: 100%"
          />
          <div class="form-tip">范围：1-1000 次</div>
        </el-form-item>

        <el-form-item label="验证策略">
          <el-radio-group v-model="form.verification_strategy" class="vertical-radio-group">
            <el-radio value="per_operation">每完成一次操作进行屏幕异常验证</el-radio>
            <el-radio value="per_loop">每完成一轮循环进行屏幕异常验证</el-radio>
          </el-radio-group>
          <div class="form-tip">
            <div>• 每次操作：每执行一次操作后验证屏幕异常（默认）</div>
            <div>• 每轮循环：每完成一轮所有操作后验证屏幕异常</div>
          </div>
        </el-form-item>
      </el-form>
    </div>

    <template #footer>
      <el-button @click="handleCancel">取消</el-button>
      <el-button type="primary" @click="handleConfirm" :disabled="!task || task.total_steps === 0">
        开始执行
      </el-button>
    </template>
  </el-dialog>
</template>

<script>
import { ref, watch } from 'vue'

export default {
  name: 'ExecutionDialog',
  props: {
    modelValue: {
      type: Boolean,
      required: true
    },
    task: {
      type: Object,
      default: null
    }
  },
  emits: ['update:modelValue', 'execute'],
  setup(props, { emit }) {
    const form = ref({
      loop_count: 10,
      verification_strategy: 'per_operation'
    })

    // 当对话框打开时，重置表单
    watch(() => props.modelValue, (newVal) => {
      if (newVal) {
        form.value = {
          loop_count: 10,
          verification_strategy: 'per_operation'
        }
      }
    })

    const handleCancel = () => {
      emit('update:modelValue', false)
    }

    const handleConfirm = () => {
      emit('execute', {
        loop_count: form.value.loop_count,
        verification_strategy: form.value.verification_strategy
      })
    }

    return {
      form,
      handleCancel,
      handleConfirm
    }
  }
}
</script>

<style scoped>
.vertical-radio-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.vertical-radio-group :deep(.el-radio) {
  margin-right: 0;
  margin-bottom: 8px;
  white-space: normal;
  height: auto;
  line-height: 1.5;
}

.form-tip {
  margin-top: 8px;
  font-size: 12px;
  color: #909399;
  line-height: 1.6;
}

.form-tip div {
  margin-bottom: 4px;
}

.el-divider {
  margin: 20px 0;
}
</style>
