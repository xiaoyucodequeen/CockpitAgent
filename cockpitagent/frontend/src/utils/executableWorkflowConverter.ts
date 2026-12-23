/**
 * 可执行工作流转换器
 *
 * 将可视化流程图数据（FlowData）转换为可执行的工作流定义（ExecutableWorkflow）
 */
import { FlowData } from '@/types/flow'
import { ExecutableWorkflow, ExecutableNode, NodeType } from '@/types/executableWorkflow'

/**
 * 将 FlowData 转换为 ExecutableWorkflow
 *
 * 核心逻辑：
 * 1. 从 FlowData 的 nodes 和 edges 中提取节点和连接信息
 * 2. 为每个节点计算其下一个节点ID（根据 edges）
 * 3. 构建可执行的工作流定义
 */
export function flowToExecutableWorkflow(flowData: FlowData, metadata?: {
  name?: string
  description?: string
  category?: string
  tags?: string[]
}): ExecutableWorkflow {
  const { nodes, edges } = flowData

  // 找到开始节点
  const startNode = nodes.find(n => n.data?.type === 'start')
  if (!startNode) {
    throw new Error('FlowData must contain a start node')
  }

  // 构建节点ID到节点的映射
  const nodeMap = new Map(nodes.map(n => [n.id, n]))

  // 构建邻接表（出边映射）
  const outgoingEdges = new Map<string, typeof edges>()
  for (const edge of edges) {
    if (!outgoingEdges.has(edge.source)) {
      outgoingEdges.set(edge.source, [])
    }
    outgoingEdges.get(edge.source)!.push(edge)
  }

  // 转换每个节点，添加 nextNodeId 信息
  const executableNodes: ExecutableNode[] = []

  for (const node of nodes) {
    const nodeData = node.data || {}
    const nodeType = nodeData.type as NodeType

    // 跳过分组节点（它们只是可视化的容器），但需要保留它们用于可视化
    if (nodeType === NodeType.GROUP) {
      // 仍然将 GROUP 节点添加到列表中，但不处理它们的 nextNodeId
      const groupNodeStyle = (node as any).style ? { ...(node as any).style } : {}

      // 转换数字类型的宽高为字符串（带 px 单位）
      if (groupNodeStyle.width && typeof groupNodeStyle.width === 'number') {
        groupNodeStyle.width = `${groupNodeStyle.width}px`
      }
      if (groupNodeStyle.height && typeof groupNodeStyle.height === 'number') {
        groupNodeStyle.height = `${groupNodeStyle.height}px`
      }

      const groupNode: ExecutableNode = {
        id: node.id,
        type: NodeType.GROUP,
        data: {
          description: nodeData.description || nodeData.label || '',
          label: nodeData.label || '分组',
          groupDescription: nodeData.description
        },
        position: node.position,
        style: groupNodeStyle
      }
      executableNodes.push(groupNode)
      continue
    }

    const executableNode: ExecutableNode = {
      id: node.id,
      type: nodeType || NodeType.ACTION,
      data: {
        description: nodeData.description || nodeData.label || '',
        actionType: nodeData.actionType,
        targetComponent: nodeData.targetComponent,
        swipeDirection: nodeData.swipeDirection,
        coordinates: nodeData.coordinates,
        swipeCoordinates: nodeData.swipeCoordinates,
        duration: nodeData.duration,
        waitTime: nodeData.waitTime,
        screenState: nodeData.screenState,
        verification: nodeData.verification,
        label: nodeData.label,
        parentNode: node.parentNode,
        groupDescription: nodeData.description
      },
      position: node.position,
      style: node.style
    }

    // 根据节点类型设置 nextNodeId
    if (nodeType === NodeType.CONDITION) {
      // 条件节点：设置成功和失败分支的下一个节点ID
      const outEdges = outgoingEdges.get(node.id) || []

      // 找到成功分支边（conditionValue = true）
      const successEdge = outEdges.find(e => e.data?.conditionValue === true)
      if (successEdge) {
        executableNode.nextNodeIdOnSuccess = successEdge.target
        // 保存成功分支的 sourceHandle
        ;(executableNode.data as any).successSourceHandle = (successEdge as any).sourceHandle || 'condition-right'
      }

      // 找到失败分支边（conditionValue = false）
      const failureEdge = outEdges.find(e => e.data?.conditionValue === false)
      if (failureEdge) {
        executableNode.nextNodeIdOnFailure = failureEdge.target
        // 保存失败分支的 sourceHandle
        ;(executableNode.data as any).failureSourceHandle = (failureEdge as any).sourceHandle || 'condition-left'
      }

      // 条件节点也可能有默认的下一个节点（通过 condition-bottom 连接）
      const defaultEdge = outEdges.find(e => e.sourceHandle === 'condition-bottom')
      if (defaultEdge && !executableNode.nextNodeIdOnSuccess) {
        executableNode.nextNodeIdOnSuccess = defaultEdge.target
        ;(executableNode.data as any).successSourceHandle = 'condition-bottom'
      }
    } else if (nodeType !== NodeType.END) {
      // 非条件节点、非结束节点：设置下一个节点ID
      const outEdges = outgoingEdges.get(node.id) || []

      // 找到第一个非条件分支的边
      const nextEdge = outEdges.find(e => !e.data?.hasOwnProperty('conditionValue'))
      if (nextEdge) {
        executableNode.nextNodeId = nextEdge.target
      }
    }

    // 添加条件表达式（条件节点特有）
    if (nodeType === NodeType.CONDITION) {
      executableNode.data.condition = nodeData.description || ''
    }

    executableNodes.push(executableNode)
  }

  // 构建布局信息（用于可视化编辑器）
  const layout = {
    nodePositions: {} as { [nodeId: string]: { x: number; y: number } },
    nodeStyles: {} as { [nodeId: string]: any },
    edgeStyles: {} as { [edgeId: string]: any }
  }

  for (const node of nodes) {
    if (node.position) {
      layout.nodePositions[node.id] = node.position
    }
    // 保存节点的 style（特别是 GROUP 节点的宽高）
    if ((node as any).style) {
      layout.nodeStyles[node.id] = { ...(node as any).style }
    }
  }

  for (const edge of edges) {
    layout.edgeStyles[edge.id] = {
      source: edge.source,
      target: edge.target,
      sourceHandle: (edge as any).sourceHandle,
      label: edge.label,
      labelStyle: (edge as any).labelStyle,
      labelBgStyle: (edge as any).labelBgStyle,
      labelShowBg: (edge as any).labelShowBg,
      style: (edge as any).style,
      data: edge.data
    }
  }

  return {
    version: '3.0',
    name: metadata?.name || '未命名测试用例',
    description: metadata?.description || '',
    category: metadata?.category || '自定义',
    tags: metadata?.tags || [],
    startNodeId: startNode.id,
    nodes: executableNodes,
    layout,
    metadata: {
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString()
    }
  }
}

/**
 * 将 ExecutableWorkflow 转换为 FlowData
 *
 * 用于在可视化编辑器中显示可执行工作流
 */
export function executableWorkflowToFlow(workflow: ExecutableWorkflow): FlowData {
  const nodes: any[] = []
  const edges: any[] = []

  // 构建节点ID集合，用于验证父节点是否存在
  const nodeIdSet = new Set(workflow.nodes.map(n => n.id))

  // 收集所有需要的父节点ID
  const requiredParentIds = new Set<string>()

  // 第一遍：收集所有需要的父节点ID
  for (const execNode of workflow.nodes) {
    if (execNode.data.parentNode && !nodeIdSet.has(execNode.data.parentNode)) {
      requiredParentIds.add(execNode.data.parentNode)
    }
  }

  // 第二遍：创建缺失的父节点（GROUP节点）
  const createdParentNodes = new Set<string>()
  for (const parentId of requiredParentIds) {
    if (!nodeIdSet.has(parentId)) {
      // 创建一个占位的 GROUP 节点
      // 尝试从子节点的位置推断父节点位置
      const childNodes = workflow.nodes.filter(n => n.data.parentNode === parentId)

      // 计算边界框（确保容器完全包裹子节点，并留出边距）
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
      for (const child of childNodes) {
        const pos = child.position || { x: 0, y: 0 }
        minX = Math.min(minX, pos.x - 20)  // 左侧留出 20px margin
        minY = Math.min(minY, pos.y - 20)  // 顶部留出 20px margin
        maxX = Math.max(maxX, pos.x + 140) // 右侧留出 140px margin（动作节点约120px + 20px）
        maxY = Math.max(maxY, pos.y + 60)  // 底部留出 60px margin
      }

      // 如果没有子节点，使用默认位置
      if (minX === Infinity) {
        minX = minY = 0
        maxX = 250  // 默认宽度
        maxY = 180  // 默认高度
      }

      // 创建 GROUP 节点
      const groupNode: any = {
        id: parentId,
        type: 'custom',
        position: { x: minX, y: minY },
        data: {
          id: parentId,
          type: NodeType.GROUP,
          label: '分组',
          description: `自动生成的分组容器 (${parentId})`,
        },
        style: {
          width: `${maxX - minX}px`,
          height: `${maxY - minY}px`
        },
        // 分组节点支持调整大小
        resizable: true,
        // 添加 CSS class 以应用样式
        class: 'custom-group-node'
      }

      nodes.push(groupNode)
      nodeIdSet.add(parentId)
      createdParentNodes.add(parentId)
    }
  }

  // 第三遍：构建所有节点（跳过已经在第二遍中创建的 GROUP 节点）
  for (const execNode of workflow.nodes) {
    // 跳过已经在第二遍中创建的 GROUP 节点
    if (createdParentNodes.has(execNode.id)) {
      continue
    }

    // 直接使用保存的位置（Vue Flow 会自动处理相对/绝对位置）
    // 子节点：相对位置（相对于 parentNode）
    // GROUP 节点：绝对位置
    const nodePosition = execNode.position || { x: 0, y: 0 }

    // 从 layout 中恢复节点的 style（优先级高于 execNode.style）
    let nodeStyle = execNode.style ? { ...execNode.style } : {}
    if (workflow.layout?.nodeStyles && workflow.layout.nodeStyles[execNode.id]) {
      nodeStyle = { ...workflow.layout.nodeStyles[execNode.id] }
    }

    const node: any = {
      id: execNode.id,
      type: 'custom',
      position: nodePosition,
      data: {
        id: execNode.id,
        type: execNode.type,
        label: execNode.data.label || getNodeLabel(execNode.type),
        description: execNode.data.description,
        actionType: execNode.data.actionType,
        targetComponent: execNode.data.targetComponent,
        swipeDirection: execNode.data.swipeDirection,
        coordinates: execNode.data.coordinates,
        swipeCoordinates: execNode.data.swipeCoordinates,
        duration: execNode.data.duration,
        waitTime: execNode.data.waitTime,
        screenState: execNode.data.screenState,
        verification: execNode.data.verification,
        condition: execNode.data.condition,
        parentNode: execNode.data.parentNode
      },
      style: nodeStyle
    }

    // 为 GROUP 节点添加 resizable 属性和尺寸
    if (execNode.type === NodeType.GROUP) {
      node.resizable = true
      node.class = 'custom-group-node'

      // 确保 GROUP 节点有 style 对象
      if (!node.style) {
        node.style = {}
      }

      // 确保有明确的宽度和高度（这是 NodeResizer 工作的关键）
      // 如果没有保存的尺寸，使用默认值
      if (!node.style.width) {
        node.style.width = '200px'
      } else if (typeof node.style.width === 'number') {
        node.style.width = `${node.style.width}px`
      }

      if (!node.style.height) {
        node.style.height = '200px'
      } else if (typeof node.style.height === 'number') {
        node.style.height = `${node.style.height}px`
      }
    }

    if (execNode.data.parentNode) {
      node.parentNode = execNode.data.parentNode
      node.extent = 'parent'
      node.expandParent = true
    }

    nodes.push(node)
  }

  // 构建边（根据 nextNodeId 信息）
  for (const execNode of workflow.nodes) {
    if (execNode.type === NodeType.CONDITION) {
      // 条件节点：创建成功和失败分支的边
      if (execNode.nextNodeIdOnSuccess && nodeIdSet.has(execNode.nextNodeIdOnSuccess)) {
        // 从节点数据中获取保存的 sourceHandle，如果没有则使用默认值
        const successSourceHandle = (execNode.data as any).successSourceHandle || 'condition-right'

        edges.push({
          id: `edge_${execNode.id}_${execNode.nextNodeIdOnSuccess}_true`,
          source: execNode.id,
          target: execNode.nextNodeIdOnSuccess,
          sourceHandle: successSourceHandle,
          label: '成功',
          labelStyle: { fontSize: '12px', fontWeight: '500', fill: '#67c23a' },
          labelBgStyle: { fill: '#fff', fillOpacity: 1 },
          labelShowBg: true,
          style: { stroke: '#67c23a' },
          data: { conditionValue: true, condition: '成功' },
          type: 'step'
        })
      }

      if (execNode.nextNodeIdOnFailure && nodeIdSet.has(execNode.nextNodeIdOnFailure)) {
        // 从节点数据中获取保存的 sourceHandle，如果没有则使用默认值
        const failureSourceHandle = (execNode.data as any).failureSourceHandle || 'condition-left'

        edges.push({
          id: `edge_${execNode.id}_${execNode.nextNodeIdOnFailure}_false`,
          source: execNode.id,
          target: execNode.nextNodeIdOnFailure,
          sourceHandle: failureSourceHandle,
          label: '失败',
          labelStyle: { fontSize: '12px', fontWeight: '500', fill: '#f56c6c' },
          labelBgStyle: { fill: '#fff', fillOpacity: 1 },
          labelShowBg: true,
          style: { stroke: '#f56c6c' },
          data: { conditionValue: false, condition: '失败' },
          type: 'step'
        })
      }
    } else if (execNode.nextNodeId && nodeIdSet.has(execNode.nextNodeId)) {
      // 非条件节点：创建普通的边
      edges.push({
        id: `edge_${execNode.id}_${execNode.nextNodeId}`,
        source: execNode.id,
        target: execNode.nextNodeId,
        type: 'step'
      })
    }
  }

  // 应用布局信息（边样式）
  // 使用更灵活的匹配方式：通过 source + target + sourceHandle 来查找边样式
  if (workflow.layout?.edgeStyles) {
    const savedEdgeStyles: Record<string, any> = workflow.layout.edgeStyles

    for (const edge of edges) {
      // 首先尝试直接通过 ID 匹配
      let edgeStyle = savedEdgeStyles[edge.id]

      // 如果直接匹配失败，尝试通过 source + target + sourceHandle 匹配
      if (!edgeStyle) {
        // 遍历所有保存的边样式，找到匹配的
        for (const [, savedStyle] of Object.entries(savedEdgeStyles)) {
          if (savedStyle.source === edge.source &&
              savedStyle.target === edge.target &&
              (!(edge as any).sourceHandle || savedStyle.sourceHandle === (edge as any).sourceHandle)) {
            edgeStyle = savedStyle
            break
          }
        }
      }

      // 应用找到的样式
      if (edgeStyle) {
        // 应用所有样式相关字段，包括 sourceHandle（连接点位置）
        const { sourceHandle, label, labelStyle, labelBgStyle, labelShowBg, style, data } = edgeStyle

        // sourceHandle 是布局信息的一部分，需要恢复
        if (sourceHandle !== undefined) (edge as any).sourceHandle = sourceHandle
        if (label !== undefined) (edge as any).label = label
        if (labelStyle) (edge as any).labelStyle = { ...labelStyle }
        if (labelBgStyle) (edge as any).labelBgStyle = { ...labelBgStyle }
        if (labelShowBg !== undefined) (edge as any).labelShowBg = labelShowBg
        if (style) (edge as any).style = { ...style }
        if (data) edge.data = { ...edge.data, ...data }
      }
    }
  }

  return { nodes, edges }
}

/**
 * 获取节点的默认标签
 */
function getNodeLabel(type: NodeType): string {
  switch (type) {
    case NodeType.START:
      return '开始'
    case NodeType.END:
      return '结束'
    case NodeType.ACTION:
      return '动作'
    case NodeType.CONDITION:
      return '条件判断'
    case NodeType.GROUP:
      return '分组'
    default:
      return '节点'
  }
}
