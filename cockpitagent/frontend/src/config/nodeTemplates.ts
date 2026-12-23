/**
 * 节点模板配置
 */
import { NodeType, ActionType, SwipeDirection, NodeTemplate } from '@/types/flow'

export const NODE_TEMPLATES: Record<NodeType, NodeTemplate> = {
  [NodeType.START]: {
    type: NodeType.START,
    label: '开始',
    description: '测试流程的起始点',
    icon: 'Check',
    defaultData: {
      type: NodeType.START,
      label: '开始',
      description: '测试开始'
    },
    configurableFields: []
  },

  [NodeType.ACTION]: {
    type: NodeType.ACTION,
    label: '动作',
    description: '执行操作动作（点击、滑动、等待、循环等）',
    icon: 'Tools',
    defaultData: {
      type: NodeType.ACTION,
      label: '动作',
      description: '点击主页',
      actionType: ActionType.CLICK
    },
    configurableFields: [
      {
        key: 'actionType',
        label: '动作类型',
        type: 'select',
        required: true,
        options: [
          { label: '点击', value: ActionType.CLICK },
          { label: '双击', value: ActionType.DOUBLE_CLICK },
          { label: '滑动', value: ActionType.SWIPE },
          { label: '急踩刹车', value: ActionType.HARD_BRAKE },
          { label: '缓踩刹车', value: ActionType.SOFT_BRAKE },
          { label: '左转向灯', value: ActionType.TURN_LEFT_SIGNAL },
          { label: '右转向灯', value: ActionType.TURN_RIGHT_SIGNAL },
          { label: '开启雨刷', value: ActionType.WIPERS_ON },
          { label: '等待', value: ActionType.WAIT }
        ]
      },
      {
        key: 'targetComponent',
        label: '目标组件',
        type: 'text',
        required: false
      },
      {
        key: 'duration',
        label: '持续时间（秒）',
        type: 'number',
        required: false
      },
      {
        key: 'swipeDirection',
        label: '滑动方向',
        type: 'select',
        required: false,
        showWhen: (data: any) => data.actionType === ActionType.SWIPE,
        options: [
          { label: '向左', value: SwipeDirection.LEFT },
          { label: '向右', value: SwipeDirection.RIGHT }
        ]
      },
      {
        key: 'waitTime',
        label: '等待时间（秒）',
        type: 'number',
        required: false,
        showWhen: (data: any) => data.actionType === ActionType.WAIT
      }
    ]
  },

  [NodeType.CONDITION]: {
    type: NodeType.CONDITION,
    label: '条件判断',
    description: '判断条件是否满足，支持分支流程',
    icon: 'QuestionFilled',
    defaultData: {
      type: NodeType.CONDITION,
      label: '条件判断',
      description: ''
    },
    configurableFields: [
      {
        key: 'description',
        label: '判断描述',
        type: 'text',
        required: true
      }
    ]
  },

  [NodeType.END]: {
    type: NodeType.END,
    label: '结束',
    description: '测试流程的结束点',
    icon: 'CircleCheck',
    defaultData: {
      type: NodeType.END,
      label: '结束',
      description: '测试结束'
    },
    configurableFields: []
  },

  [NodeType.GROUP]: {
    type: NodeType.GROUP,
    label: '分组',
    description: '将多个节点组织在一起的容器',
    icon: 'FolderOpened',
    defaultData: {
      type: NodeType.GROUP,
      label: '分组',
      description: '节点分组'
    },
    configurableFields: [
      {
        key: 'label',
        label: '分组名称',
        type: 'text',
        required: true
      },
      {
        key: 'description',
        label: '分组描述',
        type: 'text',
        required: false
      }
    ]
  }
}

// 获取节点模板
export function getNodeTemplate(type: NodeType): NodeTemplate {
  return NODE_TEMPLATES[type]
}

// 获取所有可用节点类型
export function getAvailableNodeTypes(): Array<NodeType> {
  return Object.values(NodeType)
}
