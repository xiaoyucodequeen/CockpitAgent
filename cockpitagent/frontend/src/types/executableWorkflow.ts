/**
 * 可执行工作流数据结构定义
 *
 * 核心思想：每个节点显式存储下一个节点ID，执行时只需链式追踪
 * 支持条件分支：条件节点存储成功/失败分支的下一个节点ID
 */

// 步骤执行类型
export enum StepType {
  CLICK = 'click',
  DOUBLE_CLICK = 'doubleClick',
  SWIPE = 'swipe',
  HARD_BRAKE = 'hardBrake',
  SOFT_BRAKE = 'softBrake',
  TURN_LEFT_SIGNAL = 'turnLeftSignal',
  TURN_RIGHT_SIGNAL = 'turnRightSignal',
  WIPERS_ON = 'wipersOn',
  WAIT = 'wait'
}

// 节点类型
export enum NodeType {
  START = 'start',           // 开始节点
  END = 'end',               // 结束节点
  ACTION = 'action',         // 动作节点
  CONDITION = 'condition',   // 条件判断节点
  GROUP = 'group'            // 分组节点（仅用于可视化，不影响执行）
}

/**
 * 可执行节点接口
 *
 * 每个节点包含：
 * - id: 唯一标识
 * - type: 节点类型
 * - nextNodeId: 下一个要执行的节点ID（条件节点有两个nextNodeId）
 * - data: 节点数据（描述、动作类型等）
 */
export interface ExecutableNode {
  id: string                         // 唯一标识
  type: NodeType                    // 节点类型

  // 执行链路信息
  nextNodeId?: string                // 下一个节点ID（非条件节点使用）
  nextNodeIdOnSuccess?: string       // 条件满足时的下一个节点ID（条件节点使用）
  nextNodeIdOnFailure?: string       // 条件不满足时的下一个节点ID（条件节点使用）

  // 节点数据
  data: {
    description: string              // 节点描述
    // 动作节点特有字段
    actionType?: StepType           // 动作类型（ACTION类型使用）
    targetComponent?: string        // 目标组件
    swipeDirection?: 'left' | 'right'
    coordinates?: { x: number; y: number }
    swipeCoordinates?: { x1: number; y1: number; x2: number; y2: number }
    duration?: number
    waitTime?: number
    screenState?: any
    verification?: any
    // 条件节点特有字段
    condition?: string               // 条件表达式（CONDITION类型使用）
    // 可视化相关字段（不影响执行）
    label?: string
    parentNode?: string              // 所属分组ID
    groupDescription?: string        // 分组描述（GROUP类型使用）
  }

  // 可视化相关字段（不影响执行）
  position?: { x: number; y: number }
  style?: any
}

/**
 * 可执行工作流定义
 *
 * 执行逻辑：
 * 1. 从 startNodeId 开始
 * 2. 执行当前节点
 * 3. 根据节点类型获取下一个节点：
 *    - ACTION节点：使用 nextNodeId
 *    - CONDITION节点：根据条件结果使用 nextNodeIdOnSuccess 或 nextNodeIdOnFailure
 *    - END节点：停止执行
 * 4. 重复步骤2-3，直到遇到END节点或nextNodeId为空
 */
export interface ExecutableWorkflow {
  version: string                    // 版本号：'3.0'（可执行格式）
  name: string
  description: string
  category: string
  tags: string[]

  // 执行相关
  startNodeId: string                // 开始节点ID

  // 节点集合（使用Map或数组存储所有节点）
  nodes: ExecutableNode[]            // 所有节点列表

  // 可视化相关（可选）
  layout?: {
    // 节点位置信息（用于可视化编辑器）
    nodePositions?: {
      [nodeId: string]: { x: number; y: number }
    }
    // 节点样式信息（用于可视化编辑器，特别是 GROUP 节点的宽高）
    nodeStyles?: {
      [nodeId: string]: {
        width?: string | number
        height?: string | number
        [key: string]: any
      }
    }
    // 边的样式信息（用于可视化编辑器）
    edgeStyles?: {
      [edgeId: string]: {
        source?: string
        target?: string
        sourceHandle?: string
        label?: string
        labelStyle?: any
        labelBgStyle?: any
        labelShowBg?: boolean
        style?: any
        data?: any
      }
    }
  }

  // 元数据
  metadata?: {
    createdAt?: string
    updatedAt?: string
    author?: string
  }
}

/**
 * 执行状态接口
 *
 * 用于记录执行过程中的状态
 */
export interface ExecutionState {
  currentNodeId: string              // 当前执行的节点ID
  completedNodeIds: Set<string>      // 已完成的节点ID集合
  loopCount: number                  // 循环次数
  currentLoop: number                // 当前循环索引
  executionLogs: ExecutionLog[]      // 执行日志
}

/**
 * 执行日志接口
 */
export interface ExecutionLog {
  loop: number
  step: number
  nodeId: string
  nodeDescription: string
  logLevel: 'info' | 'success' | 'warning' | 'error'
  message: string
  timestamp: string
}
