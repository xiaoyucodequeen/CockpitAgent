/**
 * 测试用例流程图节点类型定义
 */

// 节点类型枚举
export enum NodeType {
  START = 'start',           // 开始节点
  ACTION = 'action',         // 动作节点（点击、滑动、等待、循环等）
  CONDITION = 'condition',   // 条件判断节点
  END = 'end',               // 结束节点
  GROUP = 'group'            // 分组节点
}

// 动作类型枚举
export enum ActionType {
  CLICK = 'click',
  DOUBLE_CLICK = 'doubleClick',
  SWIPE = 'swipe',
  HARD_BRAKE = 'hardBrake',
  SOFT_BRAKE = 'softBrake',
  TURN_LEFT_SIGNAL = 'turnLeftSignal',
  TURN_RIGHT_SIGNAL = 'turnRightSignal',
  WIPERS_ON = 'wipersOn',
  WAIT = 'wait'              // 等待
}

// 滑动方向枚举
export enum SwipeDirection {
  LEFT = 'left',
  RIGHT = 'right'
}

// 节点数据接口
export interface NodeData {
  id: string
  type: NodeType
  label: string
  description?: string

  // 父节点ID（用于分组）
  parentNode?: string

  // 执行状态（用于显示动画）
  executionStatus?: 'pending' | 'running' | 'completed' | 'failed' | null

  // 动作节点特有属性
  actionType?: ActionType
  targetComponent?: string
  swipeDirection?: SwipeDirection  // 滑动方向
  coordinates?: {
    x: number
    y: number
  }
  swipeCoordinates?: {
    x1: number
    y1: number
    x2: number
    y2: number
  }
  duration?: number // 秒

  // 条件节点特有属性
  condition?: string
  expectedValue?: any

  // 等待节点特有属性
  waitTime?: number // 秒

  // 验证条件
  verification?: {
    type: 'screen_state' | 'condition' | 'manual'
    condition?: string
    expectedState?: string
  }

  // 屏幕状态
  screenState?: {
    pageName?: string
    elements?: Array<{
      name: string
      type: string
      state?: string
    }>
  }

  // 其他元数据
  metadata?: Record<string, any>
}

// 边（连接）数据接口
export interface EdgeData {
  id: string
  source: string
  target: string
  label?: string

  // 条件边的条件（用于条件节点的不同分支）
  condition?: string
  conditionValue?: any
}

// 流程图数据接口
export interface FlowData {
  nodes: Array<{
    id: string
    type: string
    position: {
      x: number
      y: number
    }
    data: NodeData
  }>
  edges: Array<{
    id: string
    source: string
    target: string
    label?: string
    data?: EdgeData
  }>
}

// 节点模板接口
export interface NodeTemplate {
  type: NodeType
  label: string
  description: string
  icon: string
  defaultData: Partial<NodeData>
  configurableFields: Array<{
    key: string
    label: string
    type: 'text' | 'number' | 'select' | 'coordinates' | 'condition'
    required?: boolean
    options?: Array<{ label: string; value: any }>
  }>
}
