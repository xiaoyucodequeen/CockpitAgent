<template>
  <aside class="sidebar" :class="{ collapsed: isCollapsed }">
    <div class="logo">
      <h1 v-show="!isCollapsed">智驾测试平台</h1>
      <button class="toggle-btn" @click="toggleSidebar" :title="isCollapsed ? '展开' : '收起'">
        <el-icon :size="18">
          <ArrowLeft v-if="!isCollapsed" />
          <ArrowRight v-else />
        </el-icon>
      </button>
    </div>
    <nav class="nav-menu">
      <router-link
        v-for="item in menuItems"
        :key="item.path"
        :to="item.path"
        class="nav-item"
        :class="{ active: $route.path === item.path, locked: isItemLocked(item.path) }"
        :title="isCollapsed ? item.label : ''"
        @click.native="handleMenuClick(item, $event)"
      >
        <el-icon :size="20">
          <component :is="item.icon" />
        </el-icon>
        <span class="nav-text" v-show="!isCollapsed">{{ item.label }}</span>
        <el-icon v-if="isItemLocked(item.path)" :size="16" class="lock-icon">
          <Lock />
        </el-icon>
      </router-link>
    </nav>
  </aside>
</template>

<script>
import { API_ENDPOINTS, getApiUrl } from '../config/api'
import { markRaw, computed } from 'vue'
import {
  Lightning,
  List,
  PriceTag,
  Connection,
  MagicStick,
  Setting,
  ArrowLeft,
  ArrowRight,
  Management,
  VideoCamera,
  Operation,
  Reading,
  Lock
} from '@element-plus/icons-vue'
import { useRobotLockStore } from '@/stores/robotLock'
import { ElMessage } from 'element-plus'

// 导出图标映射供其他组件使用
export const MenuIconMap = {
  '/pressure': markRaw(Lightning),
  '/teaching': markRaw(VideoCamera),
  '/random-pressure-test': markRaw(Operation),
  '/aitest': markRaw(List),
  '/self-learning': markRaw(Reading),
  '/auto-annotation': markRaw(PriceTag),
  '/knowledge': markRaw(MagicStick),
  '/bus-protocol': markRaw(Connection),
  '/settings': markRaw(Setting)
}

export default {
  name: 'Sidebar',
  components: {
    Lightning,
    List,
    PriceTag,
    Connection,
    MagicStick,
    Setting,
    ArrowLeft,
    ArrowRight,
    Management,
    VideoCamera,
    Operation,
    Reading,
    Lock
  },
  setup() {
    const robotLockStore = useRobotLockStore()
    const isItemLocked = computed(() => (path) => robotLockStore.isPathLocked(path))
    const lockTooltip = computed(() => {
      if (!robotLockStore.locked) return ''
      const info = robotLockStore.taskInfo
      return `机械臂正忙：${info?.name || '未知任务'} (${info?.page || '未知页面'})`
    })
    return {
      isItemLocked,
      lockTooltip
    }
  },
  data() {
    return {
      isCollapsed: false,
      debugMode: false,
      allMenuItems: [
        { path: '/pressure', label: '远程操作', icon: markRaw(Lightning), alwaysShow: true },
        { path: '/teaching', label: '示教压力测试', icon: markRaw(VideoCamera), alwaysShow: true },
        { path: '/random-pressure-test', label: '随机压力测试', icon: markRaw(Operation), alwaysShow: true },
        { path: '/aitest', label: 'AI测试', icon: markRaw(List), alwaysShow: true },
        { path: '/self-learning', label: '自动探索', icon: markRaw(Reading), alwaysShow: true },
        { path: '/auto-annotation', label: '自动标注', icon: markRaw(PriceTag), debugOnly: true },
        { path: '/knowledge', label: '知识库', icon: markRaw(MagicStick), debugOnly: true },
        { path: '/bus-protocol', label: '总线协议', icon: markRaw(Connection), alwaysShow: true },
        { path: '/settings', label: '设置', icon: markRaw(Setting), alwaysShow: true }
      ]
    }
  },
  computed: {
    menuItems() {
      return this.allMenuItems.filter(item => {
        if (item.alwaysShow) {
          return true
        }
        if (item.debugOnly) {
          return this.debugMode
        }
        return true
      })
    }
  },
  methods: {
    handleMenuClick(item, event) {
      if (this.isItemLocked(item.path)) {
        event.preventDefault()
        ElMessage.warning(this.lockTooltip)
        return false
      }
    },
    toggleSidebar() {
      this.isCollapsed = !this.isCollapsed
    },
    async loadDebugMode() {
      try {
        const response = await fetch(getApiUrl(API_ENDPOINTS.SETTINGS_GET_TEST))
        if (!response.ok) {
          throw new Error(`HTTP error! status: ${response.status}`)
        }
        const data = await response.json()
        if (data.success) {
          this.debugMode = data.debug_mode ?? false
        }
      } catch (error) {
        console.error('加载调试模式设置失败:', error)
        this.debugMode = false
      }
    },
    handleDebugModeChanged(event) {
      this.debugMode = event.detail
    }
  },
  mounted() {
    this.loadDebugMode()
    window.addEventListener('debugModeChanged', this.handleDebugModeChanged)
  },
  beforeUnmount() {
    window.removeEventListener('debugModeChanged', this.handleDebugModeChanged)
  }
}
</script>

<style scoped>
.sidebar {
  width: var(--sidebar-width);
  background-color: var(--sidebar-bg);
  color: var(--sidebar-text);
  display: flex;
  flex-direction: column;
  height: 100vh;
  transition: width var(--transition-slow);
  position: relative;
  overflow: hidden;
  z-index: 1000;
  flex-shrink: 0;
}

.sidebar.collapsed {
  width: var(--sidebar-collapsed-width);
}

.logo {
  padding: var(--spacing-xl);
  border-bottom: 1px solid #34495e;
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 60px;
}

.logo h1 {
  font-size: var(--font-size-lg);
  font-weight: var(--font-weight-semibold);
  color: var(--sidebar-text);
  white-space: nowrap;
  transition: opacity var(--transition-slow);
}

.toggle-btn {
  background-color: #34495e;
  border: none;
  color: var(--sidebar-text);
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all var(--transition-slow);
  flex-shrink: 0;
}

.toggle-btn:hover {
  background-color: #3498db;
  color: #ffffff;
}

.sidebar.collapsed .toggle-btn {
  margin: 0 auto;
}

.nav-menu {
  flex: 1;
  padding: 10px 0;
  overflow-y: auto;
}

.nav-item {
  display: flex;
  align-items: center;
  padding: 15px 20px;
  color: var(--sidebar-text-secondary);
  text-decoration: none;
  transition: all var(--transition-slow);
  cursor: pointer;
  position: relative;
  gap: var(--spacing-md);
}

.sidebar.collapsed .nav-item {
  padding: 15px;
  justify-content: center;
}

.nav-item:hover {
  background-color: var(--sidebar-hover-bg);
  color: var(--sidebar-text);
}

.nav-item.active {
  background-color: var(--sidebar-active-bg);
  color: #ffffff;
}

.nav-item .el-icon {
  flex-shrink: 0;
}

.nav-text {
  font-size: var(--font-size-base);
  white-space: nowrap;
  transition: opacity var(--transition-slow);
}

.nav-item.locked {
  opacity: 0.5;
  cursor: not-allowed;
  pointer-events: none;
}

.nav-item.locked:hover {
  background-color: transparent;
  color: var(--sidebar-text-secondary);
}

.nav-item .lock-icon {
  margin-left: auto;
  color: var(--warning-color);
}

</style>
