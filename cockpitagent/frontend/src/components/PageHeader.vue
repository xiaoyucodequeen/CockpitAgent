<template>
  <div class="page-header">
    <div class="header-left">
      <slot name="icon">
        <el-icon v-if="icon" :size="24" color="#ffffff">
          <component :is="icon" />
        </el-icon>
      </slot>
      <h2>{{ title }}</h2>
    </div>
    <div class="header-right" v-if="$slots.default">
      <slot></slot>
    </div>
  </div>
</template>

<script>
import { ElIcon } from 'element-plus'

export default {
  name: 'PageHeader',
  components: {
    ElIcon
  },
  props: {
    title: {
      type: String,
      required: true
    },
    icon: {
      type: Object,
      required: false
    }
  }
}
</script>

<style scoped>
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: var(--header-padding);
  background: var(--header-bg);
  border-radius: var(--radius-lg);
  box-shadow: 0 6px 20px rgba(102, 126, 234, 0.2);
  margin-bottom: var(--spacing-sm);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.page-header h2 {
  font-size: var(--font-size-2xl);
  font-weight: var(--font-weight-bold);
  color: #ffffff;
  margin: 0;
  text-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
}

.header-right {
  display: flex;
  align-items: center;
  gap: var(--spacing-md);
}
</style>
