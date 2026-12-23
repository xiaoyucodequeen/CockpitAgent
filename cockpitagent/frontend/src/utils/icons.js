// Element Plus Icons 统一导出和注册
import * as ElementPlusIconsVue from '@element-plus/icons-vue'

// 导出所有图标，方便在其他组件中使用
export const Icons = ElementPlusIconsVue

// 图标名称映射表 - emoji 图标到 Element Plus 图标的映射
export const IconMap = {
  // 页面/菜单图标
  '⚡': 'Lightning',        // 示教压力测试/压力测试
  '📋': 'List',             // AI测试
  '🏷️': 'PriceTag',         // 自动标注
  '🔄': 'Refresh',          // OTA升级测试
  '🔌': 'Connection',       // 总线压力测试/总线协议
  '🧠': 'MagicStick',       // 知识库
  '📚': 'Reading',          // 自主学习
  '⚙️': 'Setting',          // 设置
  '📷': 'Camera',           // 摄像头画面（已隐藏）
  '📸': 'Camera',           // 截图

  // 操作图标
  '🔍': 'Search',           // 搜索/识别
  '🖱️': 'Mouse',            // 点击
  '📦': 'Box',              // 组件
  '📥': 'Download',         // 下载/导入
  '🗑️': 'Delete',           // 删除
  '←': 'ArrowLeft',         // 返回/收起
  '→': 'ArrowRight',        // 展开箭头
  '➕': 'Plus',              // 添加
  '▶': 'CaretRight',        // 播放/展开

  // 状态图标
  '🤖': 'Robot',            // AI/机器人
  '⏹️': 'VideoPause',       // 停止
  '🎲': 'Dice',             // 随机测试
  '⏱️': 'Timer',            // 计时
  '✅': 'CircleCheck',      // 成功
  '❌': 'CircleClose',      // 失败
  '⚠️': 'Warning',          // 警告
  '🛑': 'CircleClose',      // 停止/错误退出
  '🐛': 'Bug',              // 调试模式
  '🧪': 'Operation',        // 测试/验证

  // 其他图标
  '📂': 'Folder',           // 文件夹
  '📄': 'Document',         // 文档
  '💾': 'Download',         // 保存
  '📝': 'Edit',             // 编辑
  '🔧': 'Tools',            // 工具
  '📌': 'Notification',     // 通知
  '🎯': 'Aim',              // 目标
  '📊': 'DataAnalysis',     // 数据分析
  '📈': 'TrendCharts',      // 图表
  '🎨': 'Brush',            // 样式
  '🔒': 'Lock',             // 锁定
  '🔓': 'Unlock',           // 解锁
  '👁️': 'View',             // 查看
  '✏️': 'Edit',             // 编辑
  '📢': 'Bell',             // 通知
  '🖥️': 'Monitor',          // 屏幕
}

/**
 * 根据 emoji 获取对应的 Element Plus 图标组件名
 * @param {string} emoji - emoji 图标
 * @returns {string|null} - Element Plus 图标组件名
 */
export function getIconName(emoji) {
  return IconMap[emoji] || null
}

/**
 * 获取图标组件
 * @param {string} emoji - emoji 图标
 * @returns {object|null} - Element Plus 图标组件
 */
export function getIconComponent(emoji) {
  const iconName = getIconName(emoji)
  return iconName ? ElementPlusIconsVue[iconName] : null
}

/**
 * 注册所有 Element Plus 图标到 Vue 应用
 * @param {object} app - Vue 应用实例
 */
export function registerIcons(app) {
  for (const [name, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(name, component)
  }
}
