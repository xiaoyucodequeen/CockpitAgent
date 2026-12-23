<template>
  <div class="session-selector">
    <el-dropdown trigger="click" @command="handleCommand" popper-class="session-dropdown">
      <span class="session-title">
        <span class="title-text">{{ currentTitle }}</span>
        <el-icon class="dropdown-icon"><ArrowDown /></el-icon>
      </span>
      <template #dropdown>
        <el-dropdown-menu class="session-menu">
          <el-dropdown-item
            v-for="session in sessions"
            :key="session.session_id"
            :command="session.session_id"
            :class="{ active: session.session_id === currentSessionId }"
            class="session-item"
          >
            <!-- 正在编辑时显示输入框 -->
            <template v-if="editingSessionId === session.session_id">
              <el-input
                v-model="editingTitle"
                size="small"
                ref="renameInput"
                @click.stop
                @keydown.enter="confirmRename"
                @keydown.escape="cancelRename"
                @blur="confirmRename"
                class="rename-input"
              />
            </template>
            <template v-else>
              <span class="session-name" @click.stop="$emit('select', session.session_id)">
                {{ session.title }}
              </span>
              <span class="session-actions">
                <el-icon
                  class="action-icon rename-icon"
                  @click.stop="startRename(session)"
                  title="重命名"
                >
                  <Edit />
                </el-icon>
                <el-icon
                  class="action-icon delete-icon"
                  @click.stop="handleDelete(session.session_id)"
                  title="删除"
                >
                  <Delete />
                </el-icon>
              </span>
            </template>
          </el-dropdown-item>
          <el-dropdown-item divided command="__new__" class="new-session-item">
            <el-icon><Plus /></el-icon>
            <span>新建会话</span>
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <button class="btn-new-session" @click="handleCreate" title="新建会话">
      <el-icon><Plus /></el-icon>
    </button>
  </div>
</template>

<script>
import { ArrowDown, Plus, Delete, Edit } from '@element-plus/icons-vue'

export default {
  name: 'ChatSessionSelector',
  components: {
    ArrowDown,
    Plus,
    Delete,
    Edit
  },
  props: {
    sessions: {
      type: Array,
      default: () => []
    },
    currentSessionId: {
      type: String,
      default: null
    }
  },
  emits: ['select', 'create', 'delete', 'rename'],
  data() {
    return {
      editingSessionId: null,
      editingTitle: ''
    }
  },
  computed: {
    currentTitle() {
      const session = this.sessions.find(s => s.session_id === this.currentSessionId)
      return session?.title || 'AI测试'
    }
  },
  methods: {
    handleCommand(command) {
      if (command === '__new__') {
        this.$emit('create')
      } else {
        this.$emit('select', command)
      }
    },
    handleCreate() {
      this.$emit('create')
    },
    handleDelete(sessionId) {
      this.$emit('delete', sessionId)
    },
    startRename(session) {
      this.editingSessionId = session.session_id
      this.editingTitle = session.title
      this.$nextTick(() => {
        const inputs = this.$refs.renameInput
        if (inputs && inputs.length > 0) {
          inputs[0].focus()
          inputs[0].select()
        }
      })
    },
    confirmRename() {
      if (!this.editingSessionId) return
      const newTitle = this.editingTitle.trim()
      if (newTitle) {
        this.$emit('rename', this.editingSessionId, newTitle)
      }
      this.editingSessionId = null
      this.editingTitle = ''
    },
    cancelRename() {
      this.editingSessionId = null
      this.editingTitle = ''
    }
  }
}
</script>

<style scoped>
.session-selector {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
}

.session-title {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.2s;
  max-width: 200px;
}

.session-title:hover {
  background: #f1f5f9;
}

.title-text {
  font-size: 15px;
  font-weight: 600;
  color: #1e293b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dropdown-icon {
  color: #94a3b8;
  font-size: 12px;
}

.btn-new-session {
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: #f1f5f9;
  color: #64748b;
  cursor: pointer;
  border-radius: 6px;
  transition: all 0.2s;
}

.btn-new-session:hover {
  background: #e2e8f0;
  color: #334155;
}
</style>

<style>
.session-dropdown .session-menu {
  min-width: 240px;
}

.session-dropdown .session-item {
  display: flex;
  align-items: center;
  padding: 8px 12px;
}

.session-dropdown .session-item.active {
  background: #eff6ff;
  color: #3b82f6;
  font-weight: 500;
}

.session-dropdown .session-name {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-right: 8px;
  cursor: pointer;
}

.session-dropdown .session-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.session-dropdown .action-icon {
  opacity: 0;
  color: #94a3b8;
  transition: opacity 0.2s, color 0.2s, background 0.2s;
  font-size: 14px;
  padding: 4px;
  border-radius: 4px;
  cursor: pointer;
}

.session-dropdown .session-item:hover .action-icon {
  opacity: 1;
}

.session-dropdown .rename-icon:hover {
  color: #3b82f6;
  background: #eff6ff;
}

.session-dropdown .delete-icon:hover {
  color: #ef4444;
  background: #fef2f2;
}

.session-dropdown .rename-input {
  flex: 1;
}

.session-dropdown .rename-input .el-input__wrapper {
  padding: 0 8px;
}

.session-dropdown .new-session-item {
  color: #3b82f6;
  font-weight: 500;
}

.session-dropdown .new-session-item .el-icon {
  margin-right: 6px;
}
</style>
