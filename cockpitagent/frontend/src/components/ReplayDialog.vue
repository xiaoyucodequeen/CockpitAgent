<template>
  <el-dialog
    v-model="visible"
    title="复现执行步骤"
    width="400px"
    :close-on-click-modal="false"
    @close="handleClose"
  >
    <div class="replay-info">
      <p>确认复现历史执行步骤？</p>
      <p class="step-count">共 <strong>{{ totalSteps }}</strong> 步</p>
      <p class="form-tip">将从第 1 步执行到第 {{ totalSteps }} 步</p>
    </div>

    <template #footer>
      <span class="dialog-footer">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" @click="handleReplay">开始复现</el-button>
      </span>
    </template>
  </el-dialog>
</template>

<script>
import { ref, computed } from 'vue'

export default {
  name: 'ReplayDialog',
  props: {
    modelValue: {
      type: Boolean,
      default: false
    },
    totalSteps: {
      type: Number,
      default: 0
    }
  },
  emits: ['update:modelValue', 'replay'],
  setup(props, { emit }) {
    const visible = computed({
      get: () => props.modelValue,
      set: (val) => emit('update:modelValue', val)
    })

    const handleClose = () => {
      // 对话框关闭时不需要做任何处理
    }

    const handleReplay = async () => {
      // 直接传递固定参数：从第0步开始，不遇到错误停止
      emit('replay', {
        fromStep: 0,
        stopOnError: false
      })

      visible.value = false
    }

    return {
      visible,
      handleClose,
      handleReplay
    }
  }
}
</script>

<style scoped>
.replay-info {
  text-align: center;
  padding: 20px 0;
}

.replay-info p {
  margin: 10px 0;
  font-size: 14px;
  color: var(--text-primary);
}

.step-count {
  font-size: 18px;
  color: var(--primary-color);
}

.form-tip {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 10px;
}

.dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
