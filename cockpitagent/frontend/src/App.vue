<template>
  <div class="app-container">
    <Sidebar />
    <main class="main-content">
      <router-view />
    </main>
  </div>
</template>

<script>
import Sidebar from './components/Sidebar.vue'

export default {
  name: 'App',
  components: {
    Sidebar
  }
}
</script>

<style>
* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  overflow: hidden;
}

.app-container {
  display: flex;
  height: 100vh;
  width: 100vw;
}

.main-content {
  flex: 1;
  background-color: #ffffff;
  /* overflow-y: auto; */
  overflow-x: hidden;
  min-height: 0;
  min-width: 0;
  /* scroll-padding-bottom: 150px; */
  -webkit-overflow-scrolling: touch;
  /* 确保在移动设备上滚动流畅 */
  overscroll-behavior-y: contain;
  position: relative;
}
</style>
