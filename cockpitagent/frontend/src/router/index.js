import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useRobotLockStore } from '@/stores/robotLock'
import AITest from '../views/AITest.vue'
import CameraView from '../views/CameraView.vue'
import PressureTest from '../views/PressureTest.vue'
import Settings from '../views/Settings.vue'
import Knowledge from '../views/Knowledge.vue'
import BusProtocol from '../views/BusProtocol.vue'
import AutoAnnotation from '../views/AutoAnnotation.vue'
import SelfLearning from '../views/SelfLearning.vue'

// 示教任务管理相关页面
import TeachingList from '../views/teaching/TeachingList.vue'
import TeachingRecord from '../views/teaching/TeachingRecord.vue'
import TeachingDetail from '../views/teaching/TeachingDetail.vue'

// 随机压力测试相关页面
import RandomPressureTest from '../views/RandomPressureTest.vue'
import RandomPressureTestDetail from '../views/RandomPressureTestDetail.vue'

const routes = [
  {
    path: '/',
    redirect: '/aitest'
  },
  {
    path: '/aitest',
    name: 'AITest',
    component: AITest
  },
  {
    path: '/self-learning',
    name: 'SelfLearning',
    component: SelfLearning
  },
  {
    path: '/camera',
    name: 'CameraView',
    component: CameraView
  },
  {
    path: '/pressure',
    name: 'PressureTest',
    component: PressureTest
  },
  {
    path: '/settings',
    name: 'Settings',
    component: Settings
  },
  {
    path: '/knowledge',
    name: 'Knowledge',
    component: Knowledge
  },
  {
    path: '/bus-protocol',
    name: 'BusProtocol',
    component: BusProtocol
  },
  {
    path: '/auto-annotation',
    name: 'AutoAnnotation',
    component: AutoAnnotation
  },
  // 示教任务管理相关路由
  {
    path: '/teaching',
    name: 'TeachingList',
    component: TeachingList
  },
  {
    path: '/teaching/record',
    name: 'TeachingRecord',
    component: TeachingRecord
  },
  {
    path: '/teaching/:id',
    name: 'TeachingDetail',
    component: TeachingDetail
  },
  // 随机压力测试相关路由
  {
    path: '/random-pressure-test',
    name: 'RandomPressureTest',
    component: RandomPressureTest
  },
  {
    path: '/random-pressure-test/:id',
    name: 'RandomPressureTestDetail',
    component: RandomPressureTestDetail
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// Navigation guard to prevent access to locked pages
router.beforeEach((to, from, next) => {
  const robotLockStore = useRobotLockStore()

  // Check if the target path is locked using the store's isPathLocked method
  if (robotLockStore.isPathLocked(to.path)) {
    const info = robotLockStore.taskInfo
    const message = `机械臂正忙：${info?.name || '未知任务'} (${info?.page || '未知页面'})`
    ElMessage.warning(message)
    next(false) // Cancel the navigation
    return
  }

  next()
})

export default router
