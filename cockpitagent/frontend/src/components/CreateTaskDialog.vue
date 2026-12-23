<template>
  <el-dialog
    v-model="visible"
    title="创建随机压力测试任务"
    width="550px"
    :close-on-click-modal="false"
    @close="handleClose"
  >
    <el-form :model="form" :rules="rules" ref="formRef" label-width="140px" label-position="left">
      <el-form-item label="测试模式" prop="mode">
        <el-radio-group v-model="form.mode">
          <el-radio value="duration">按持续时间</el-radio>
          <el-radio value="steps">按测试步数</el-radio>
        </el-radio-group>
      </el-form-item>

      <el-form-item
        :label="form.mode === 'duration' ? '持续时间（分钟）' : '测试步数'"
        :prop="form.mode === 'duration' ? 'duration' : 'steps'"
      >
        <el-input-number
          v-if="form.mode === 'duration'"
          v-model="form.duration"
          :min="1"
          :max="1440"
          :precision="0"
          placeholder="请输入持续时间（分钟）"
          style="width: 100%"
        />
        <el-input-number
          v-else
          v-model="form.steps"
          :min="1"
          :max="100000"
          :precision="0"
          placeholder="请输入测试步数"
          style="width: 100%"
        />
      </el-form-item>

      <el-form-item label="黑屏检测间隔" prop="blackScreenCheckInterval">
        <el-input-number
          v-model="form.blackScreenCheckInterval"
          :min="1"
          :max="1000"
          :precision="0"
          :placeholder="form.mode === 'duration' ? '每隔X分钟检测黑屏' : '每隔X步检测黑屏'"
          style="width: 100%"
        />
        <div class="form-tip">
          {{ form.mode === 'duration' ? '每隔多少分钟验证一次是否黑屏' : '每隔多少步验证一次是否黑屏' }}
        </div>
      </el-form-item>

      <el-form-item label="任务描述" prop="description">
        <el-input
          v-model="form.description"
          type="textarea"
          :rows="3"
          placeholder="请输入任务描述（可选）"
          maxlength="500"
          show-word-limit
        />
      </el-form-item>
    </el-form>

    <template #footer>
      <span class="dialog-footer">
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" @click="handleSave" :disabled="!isFormValid">
          仅保存
        </el-button>
        <el-button type="success" @click="handleSaveAndExecute" :disabled="!isFormValid">
          保存并执行
        </el-button>
      </span>
    </template>
  </el-dialog>
</template>

<script>
import { ref, computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { API_ENDPOINTS, getApiUrl } from '../config/api'
import { useTaskExecutionSingleton } from '../composables/useTaskExecution'

export default {
  name: 'CreateTaskDialog',
  props: {
    modelValue: {
      type: Boolean,
      default: false
    }
  },
  emits: ['update:modelValue', 'created', 'execute'],
  setup(props, { emit }) {
    const formRef = ref(null)
    const { hasRunningTask } = useTaskExecutionSingleton()

    const form = ref({
      mode: 'steps',
      duration: null,
      steps: 1000,
      blackScreenCheckInterval: 50,
      description: ''
    })

    const rules = {
      mode: [{ required: true, message: '请选择测试模式', trigger: 'change' }],
      duration: [
        { required: true, message: '请输入持续时间', trigger: 'blur' },
        { type: 'number', min: 1, max: 1440, message: '持续时间为1-1440分钟', trigger: 'blur' }
      ],
      steps: [
        { required: true, message: '请输入测试步数', trigger: 'blur' },
        { type: 'number', min: 1, max: 100000, message: '测试步数为1-100000步', trigger: 'blur' }
      ],
      blackScreenCheckInterval: [
        { required: true, message: '请输入黑屏检测间隔', trigger: 'blur' },
        { type: 'number', min: 1, max: 1000, message: '间隔为1-1000', trigger: 'blur' }
      ]
    }

    const visible = computed({
      get: () => props.modelValue,
      set: (val) => emit('update:modelValue', val)
    })

    const isFormValid = computed(() => {
      if (form.value.mode === 'duration') {
        return form.value.duration && form.value.blackScreenCheckInterval
      } else {
        return form.value.steps && form.value.blackScreenCheckInterval
      }
    })

    // 重置表单
    const resetForm = () => {
      form.value = {
        mode: 'steps',
        duration: null,
        steps: 1000,
        blackScreenCheckInterval: 50,
        description: ''
      }
      formRef.value?.clearValidate()
    }

    // 关闭对话框
    const handleClose = () => {
      resetForm()
    }

    // 保存任务
    const handleSave = async () => {
      try {
        const valid = await formRef.value?.validate()
        if (!valid) return

        const response = await fetch(getApiUrl(API_ENDPOINTS.RANDOM_TEST_TASKS), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            mode: form.value.mode,
            duration: form.value.mode === 'duration' ? form.value.duration : null,
            steps: form.value.mode === 'steps' ? form.value.steps : null,
            black_screen_check_interval: form.value.blackScreenCheckInterval,
            description: form.value.description || null
          })
        })

        if (!response.ok) {
          const error = await response.json()
          throw new Error(error.detail || '创建失败')
        }

        emit('created')
        visible.value = false
        resetForm()
      } catch (error) {
        ElMessage.error(error.message || '创建任务失败')
      }
    }

    // 保存并执行任务
    const handleSaveAndExecute = async () => {
      try {
        const valid = await formRef.value?.validate()
        if (!valid) return

        if (hasRunningTask.value) {
          ElMessage.warning('有任务正在执行中，请等待完成后再试')
          return
        }

        // 先创建任务
        const createResponse = await fetch(getApiUrl(API_ENDPOINTS.RANDOM_TEST_TASKS), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            mode: form.value.mode,
            duration: form.value.mode === 'duration' ? form.value.duration : null,
            steps: form.value.mode === 'steps' ? form.value.steps : null,
            black_screen_check_interval: form.value.blackScreenCheckInterval,
            description: form.value.description || null
          })
        })

        if (!createResponse.ok) {
          const error = await createResponse.json()
          throw new Error(error.detail || '创建失败')
        }

        const createData = await createResponse.json()
        const taskId = createData.task_id

        // 执行任务
        const executeResponse = await fetch(
          getApiUrl(`${API_ENDPOINTS.RANDOM_TEST_EXECUTE}/${taskId}/execute`),
          { method: 'POST' }
        )

        if (!executeResponse.ok) {
          const error = await executeResponse.json()
          throw new Error(error.detail || '执行失败')
        }

        emit('execute')
        visible.value = false
        resetForm()
      } catch (error) {
        ElMessage.error(error.message || '操作失败')
      }
    }

    return {
      formRef,
      form,
      rules,
      visible,
      isFormValid,
      handleClose,
      handleSave,
      handleSaveAndExecute
    }
  }
}
</script>

<style scoped>
.form-tip {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 4px;
}

.dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
