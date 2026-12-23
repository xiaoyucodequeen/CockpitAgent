// 页面图标映射 - 与侧边栏菜单保持一致
import {
  Lightning,
  List,
  PriceTag,
  Connection,
  MagicStick,
  Setting
} from '@element-plus/icons-vue'

// 页面路径到图标的映射
export const PageIcons = {
  '/pressure': Lightning,
  '/aitest': List,
  '/auto-annotation': PriceTag,
  '/knowledge': MagicStick,
  '/bus-protocol': Connection,
  '/settings': Setting
}

// 页面标题映射
export const PageTitles = {
  '/pressure': '远程操作',
  '/aitest': 'AI测试',
  '/auto-annotation': '自动标注',
  '/knowledge': '知识库',
  '/bus-protocol': '总线协议',
  '/settings': '设置'
}

/**
 * 根据路由路径获取页面图标
 * @param {string} path - 路由路径
 * @returns {object} - Element Plus 图标组件
 */
export function getPageIcon(path) {
  return PageIcons[path] || List
}

/**
 * 根据路由路径获取页面标题
 * @param {string} path - 路由路径
 * @returns {string} - 页面标题
 */
export function getPageTitle(path) {
  return PageTitles[path] || '页面'
}
