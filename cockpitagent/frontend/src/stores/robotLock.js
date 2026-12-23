import { defineStore } from 'pinia'
import { ref, computed } from 'vue'

export const useRobotLockStore = defineStore('robotLock', () => {
  const locked = ref(false)
  const lockHolder = ref(null)
  const lockType = ref(null)
  const lockAcquiredAt = ref(null)
  const taskInfo = ref(null)

  const lockStatusText = computed(() => {
    if (!locked.value) return null
    return `${taskInfo.value?.page || '未知页面'}任务正在执行中`
  })

  const lockedPaths = computed(() => {
    if (!locked.value) return []

    // 随机测试任务不锁定 /random-pressure-test 页面
    const isRandomTestTask = lockType.value === 'random_test' || lockType.value === 'random_test_replay'
    const isSelfLearningTask = lockType.value === 'self_learning'

    const paths = ['/teaching', '/pressure', '/aitest']
    if (!isRandomTestTask) {
      paths.push('/random-pressure-test')
    }
    if (!isSelfLearningTask) {
      paths.push('/self-learning')
    }
    return paths
  })

  const isPathLocked = computed(() => (path) => {
    if (!locked.value) return false

    // 随机测试任务不锁定 /random-pressure-test 页面
    const isRandomTestTask = lockType.value === 'random_test' || lockType.value === 'random_test_replay'
    if (isRandomTestTask && path === '/random-pressure-test') {
      return false
    }

    return lockedPaths.value.includes(path)
  })

  function updateLockStatus(status) {
    locked.value = status.locked
    lockHolder.value = status.lock_holder
    lockType.value = status.lock_type
    lockAcquiredAt.value = status.lock_acquired_at
    taskInfo.value = status.task_info
  }

  function resetLock() {
    locked.value = false
    lockHolder.value = null
    lockType.value = null
    lockAcquiredAt.value = null
    taskInfo.value = null
  }

  return {
    locked, lockHolder, lockType, lockAcquiredAt, taskInfo,
    lockStatusText, lockedPaths, isPathLocked,
    updateLockStatus, resetLock
  }
})
