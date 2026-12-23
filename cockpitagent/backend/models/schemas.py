"""Pydantic数据模型定义"""
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field


class ElementTypeEnum(str, Enum):
    """元素类型枚举"""
    button = "button"
    text = "text"
    image = "image"
    input = "input"
    switch = "switch"
    slider = "slider"


class Element(BaseModel):
    """屏幕元素模型"""
    name: str = Field(..., description="元素名称")
    type: ElementTypeEnum = Field(..., description="元素类型, button, text, image, input, switch, slider")


class ElementPoint(BaseModel):
    """元素坐标点模型"""
    name: str = Field(..., description="元素名称")
    x: int = Field(..., description="元素中心点x坐标")
    y: int = Field(..., description="元素中心点y坐标")


class ScreenContent(BaseModel):
    """屏幕内容模型"""
    name: str = Field(..., description="屏幕内容概述")
    elements: List[Element] = Field(..., description="屏幕元素列表")


# HTTP请求数据模型
class ClickRequest(BaseModel):
    """点击请求模型"""
    x: float = Field(..., description="点击X坐标")
    y: float = Field(..., description="点击Y坐标")


class DoubleClickRequest(BaseModel):
    """双击请求模型"""
    x: float = Field(..., description="双击X坐标")
    y: float = Field(..., description="双击Y坐标")


class SwipeRequest(BaseModel):
    """滑动请求模型"""
    x1: float = Field(..., description="滑动起始X坐标")
    y1: float = Field(..., description="滑动起始Y坐标")
    x2: float = Field(..., description="滑动结束X坐标")
    y2: float = Field(..., description="滑动结束Y坐标")


class ClickMultiRequest(BaseModel):
    """批量点击请求模型"""
    coordinates: List[List[float]] = Field(..., description="批量点击坐标列表，每个元素为[x, y]")


class ClickComponentRequest(BaseModel):
    """点击组件请求模型"""
    component_name: str = Field(..., description="组件名称")
    image_base64: str = Field(..., description="屏幕截图的base64编码")


class SerialCommandRequest(BaseModel):
    """串口命令请求模型"""
    command: str = Field(..., description="串口命令名称")


class IdentifyScreenRequest(BaseModel):
    """识别屏幕请求模型"""
    image_base64: str = Field(..., description="屏幕截图的base64编码")


class CheckBlackScreenRequest(BaseModel):
    """检查黑屏请求模型"""
    image_base64: str = Field(..., description="屏幕截图的base64编码")


class VerifyScreenStateRequest(BaseModel):
    """验证屏幕状态请求模型"""
    image_base64: str = Field(..., description="屏幕截图的base64编码")
    expected_screen_state: dict = Field(..., description="期望的屏幕状态")


# 示教录制相关数据模型
class StartTeachingRequest(BaseModel):
    """开始示教录制请求模型"""
    initial_screen_state: Optional[dict] = Field(None, description="初始屏幕状态")


class BusVerificationConfig(BaseModel):
    """总线验证配置模型"""
    enabled: bool = Field(default=False, description="是否启用总线验证")
    message_id: Optional[int] = Field(None, description="消息ID")
    signal_id: Optional[int] = Field(None, description="信号ID（消息信息号字段）")
    operator: Optional[str] = Field(None, description="比较运算符：gt(大于), eq(等于), lt(小于), gte(大于等于), lte(小于等于)")
    value: Optional[float] = Field(None, description="比较值（可以是小数）")


class SaveTeachingStepRequest(BaseModel):
    """保存示教步骤请求模型"""
    session_id: str = Field(..., description="录制会话ID")
    step_type: str = Field(..., description="操作类型")
    timestamp: int = Field(..., description="时间戳")
    coordinates: dict = Field(..., description="坐标信息")
    screen_state: Optional[dict] = Field(None, description="屏幕状态")
    bus_verification: Optional[BusVerificationConfig] = Field(
        None, description="总线验证配置"
    )


class StopTeachingRequest(BaseModel):
    """停止示教录制请求模型"""
    session_id: str = Field(..., description="录制会话ID")


class UpdateTeachingStepRequest(BaseModel):
    """更新示教步骤请求模型"""
    session_id: str = Field(..., description="录制会话ID")
    step_index: int = Field(..., description="步骤索引（从0开始）")
    screen_state: Optional[dict] = Field(None, description="屏幕状态")


class UpdateInitialScreenStateRequest(BaseModel):
    """更新初始屏幕状态请求模型"""
    session_id: str = Field(..., description="录制会话ID")
    initial_screen_state: Optional[dict] = Field(None, description="初始屏幕状态")


class UpdateTeachingStepBusVerificationRequest(BaseModel):
    """更新示教步骤总线验证配置请求模型"""
    session_id: str = Field(..., description="录制会话ID")
    step_index: int = Field(..., description="步骤索引（从0开始）")
    bus_verification: Optional[BusVerificationConfig] = Field(None, description="总线验证配置")


# 操作响应模型
class OperationResponse(BaseModel):
    """操作响应模型"""
    success: bool = Field(..., description="操作是否成功")
    message: str = Field(..., description="响应消息")
    operation_id: Optional[str] = Field(None, description="操作ID")
    duration_ms: Optional[int] = Field(None, description="操作耗时（毫秒）")


class HistoryOperation(BaseModel):
    """历史操作记录模型"""
    page_name: str = Field(..., description="屏幕名称")
    element_name: str = Field(..., description="元素名称")
    step_type: str = Field(..., description="操作步骤类型")
    coordinates: dict = Field(..., description="坐标信息")
    timestamp: int = Field(..., description="操作时间")

class RandomTestScreenRequest(BaseModel):
    """随机测试屏幕请求模型"""
    image_base64: str = Field(..., description="屏幕截图的base64编码")
    history_operations: List[HistoryOperation] = Field(..., description="历史操作记录")


# 屏幕Bbox相关数据模型
class ScreenBboxRequest(BaseModel):
    """保存屏幕Bbox请求模型"""
    x_960: int = Field(..., description="960×720分辨率下的x坐标")
    y_720: int = Field(..., description="960×720分辨率下的y坐标")
    width_960: int = Field(..., description="960×720分辨率下的宽度")
    height_720: int = Field(..., description="960×720分辨率下的高度")
    x_4000: int = Field(..., description="4000×3000分辨率下的x坐标")
    y_3000: int = Field(..., description="4000×3000分辨率下的y坐标")
    width_4000: int = Field(..., description="4000×3000分辨率下的宽度")
    height_3000: int = Field(..., description="4000×3000分辨率下的高度")


class ScreenBboxResponse(BaseModel):
    """屏幕Bbox响应模型"""
    id: int
    x_960: int
    y_720: int
    width_960: int
    height_720: int
    x_4000: int
    y_3000: int
    width_4000: int
    height_3000: int
    created_at: str


# 标注相关数据模型
class BboxItem(BaseModel):
    """单个Bbox项"""
    x1: int = Field(..., description="左上角x坐标")
    y1: int = Field(..., description="左上角y坐标")
    x2: int = Field(..., description="右下角x坐标")
    y2: int = Field(..., description="右下角y坐标")
    component_name: str = Field(..., description="组件名称")


class AutoAnnotateRequest(BaseModel):
    """自动标注请求模型"""
    image_base64: str = Field(..., description="图片的base64编码")


class SaveAnnotationRequest(BaseModel):
    """保存标注请求模型"""
    image_base64: str = Field(..., description="图片的base64编码")
    page_name: str = Field(..., description="页面名称")
    page_description: Optional[str] = Field(None, description="页面特征描述（不超过100个字）")
    bboxes: List[BboxItem] = Field(..., description="bbox标注列表")
    image_width: int = Field(default=1280, description="图片宽度")
    image_height: int = Field(default=960, description="图片高度")
    notes: Optional[str] = Field(None, description="备注信息")
    environment: Optional[str] = Field(None, description="环境标识: dev 或 prod，默认使用当前环境")


class UpdateAnnotationRequest(BaseModel):
    """更新标注请求模型"""
    page_name: Optional[str] = Field(None, description="页面名称")
    page_description: Optional[str] = Field(None, description="页面特征描述（不超过100个字）")
    bboxes: List[BboxItem] = Field(..., description="bbox标注列表")
    notes: Optional[str] = Field(None, description="备注信息")


class AnnotationResponse(BaseModel):
    """标注响应模型"""
    id: int
    page_name: str
    page_description: Optional[str]
    bboxes: List[BboxItem]
    image_width: int
    image_height: int
    notes: Optional[str]
    created_at: str
    updated_at: str


# 知识库相关数据模型
class KnowledgePageRequest(BaseModel):
    """知识库页面请求模型"""
    page_id: str = Field(..., description="页面ID")
    device_id: str = Field(default="default", description="设备ID")
    page_name: str = Field(..., description="页面名称")
    description: str = Field(..., description="页面描述")


class KnowledgePageResponse(BaseModel):
    """知识库页面响应模型"""
    id: int
    device_id: str = "default"
    page_id: str
    page_name: str
    description: str
    created_at: str
    updated_at: str


class KnowledgeElementRequest(BaseModel):
    """知识库元素请求模型"""
    element_id: str = Field(..., description="元素ID")
    device_id: str = Field(default="default", description="设备ID")
    page_id: str = Field(..., description="所属页面ID")
    type: str = Field(..., description="元素类型")
    display_text: str = Field(..., description="显示文本")
    position: str = Field(..., description="位置描述")
    function: str = Field(..., description="功能描述")


class KnowledgeElementResponse(BaseModel):
    """知识库元素响应模型"""
    id: int
    element_id: str
    device_id: str = "default"
    page_id: str
    type: str
    display_text: str
    position: str
    function: str
    created_at: str
    updated_at: str


class KnowledgeTransitionRequest(BaseModel):
    """知识库转换请求模型"""
    transition_id: str = Field(..., description="转换ID")
    device_id: str = Field(default="default", description="设备ID")
    source_page_id: str = Field(default="", description="源页面ID")
    trigger_element_id: str = Field(..., description="触发元素ID")
    action: str = Field(..., description="操作类型")
    target_page_id: str = Field(..., description="目标页面ID")
    condition: str = Field(default="", description="条件")
    feedback: str = Field(..., description="反馈信息")


class KnowledgeTransitionResponse(BaseModel):
    """知识库转换响应模型"""
    id: int
    transition_id: str
    device_id: str = "default"
    source_page_id: str = ""
    trigger_element_id: str
    action: str
    target_page_id: str
    condition: str
    feedback: str
    created_at: str
    updated_at: str


class KnowledgeSystemInfoRequest(BaseModel):
    """知识库系统信息请求模型"""
    system_name: str = Field(..., description="系统名称")
    version: str = Field(..., description="版本号")
    description: str = Field(..., description="系统描述")


class KnowledgeSystemInfoResponse(BaseModel):
    """知识库系统信息响应模型"""
    id: int
    system_name: str
    version: str
    description: str
    created_at: str
    updated_at: str


class CanConfigRequest(BaseModel):
    """CAN 配置保存请求模型"""
    name: str = Field(..., description="配置名称，一般为文件名")
    description: str = Field(default="", description="配置说明，可选")
    data: dict = Field(..., description="CAN 数据库 JSON 内容")


# 压力测试任务相关数据模型
class PressureTestTaskRequest(BaseModel):
    """压力测试任务请求模型"""
    session_id: str = Field(..., description="示教文件session_id")
    loop_count: int = Field(..., description="循环次数")
    verification_strategy: str = Field(..., description="验证策略: per_operation, per_loop")


class PressureTestTaskResponse(BaseModel):
    """压力测试任务响应模型"""
    success: bool = Field(..., description="操作是否成功")
    task_id: str = Field(..., description="任务ID")
    status: str = Field(..., description="任务状态: pending, running, completed, failed, cancelled")
    message: str = Field(..., description="响应消息")


class PressureTestTaskStatus(BaseModel):
    """压力测试任务状态模型"""
    task_id: str
    status: str = Field(..., description="任务状态: pending, running, completed, failed, cancelled")
    current_loop: int = Field(default=0, description="当前循环数")
    total_loops: int = Field(..., description="总循环数")
    current_step: int = Field(default=0, description="当前步骤数")
    total_steps: int = Field(..., description="总步骤数")
    started_at: Optional[str] = Field(None, description="开始时间")
    completed_at: Optional[str] = Field(None, description="完成时间")
    error_message: Optional[str] = Field(None, description="错误信息")


class PressureTestLogEntry(BaseModel):
    """压力测试日志条目模型"""
    id: int
    task_id: str
    log_level: str = Field(..., description="日志级别: info, success, warning, error")
    message: str = Field(..., description="日志消息")
    created_at: str = Field(..., description="创建时间")


# 随机测试任务相关数据模型
class RandomTestTaskRequest(BaseModel):
    """随机测试任务请求模型"""
    mode: str = Field(..., description="测试模式: duration, steps")
    duration: Optional[int] = Field(None, description="持续时间（分钟），mode为duration时必填")
    steps: Optional[int] = Field(None, description="测试步数，mode为steps时必填")
    black_screen_check_interval: int = Field(..., description="黑屏检测间隔")


class RandomTestTaskResponse(BaseModel):
    """随机测试任务响应模型"""
    success: bool = Field(..., description="操作是否成功")
    task_id: str = Field(..., description="任务ID")
    status: str = Field(..., description="任务状态: pending, running, completed, failed, cancelled")
    message: str = Field(..., description="响应消息")


class RandomTestTaskStatus(BaseModel):
    """随机测试任务状态模型"""
    task_id: str
    status: str = Field(..., description="任务状态: pending, running, completed, failed, cancelled")
    current_steps: int = Field(default=0, description="当前步数")
    total_steps: Optional[int] = Field(None, description="总步数（steps模式）")
    started_at: Optional[str] = Field(None, description="开始时间")
    completed_at: Optional[str] = Field(None, description="完成时间")
    error_message: Optional[str] = Field(None, description="错误信息")


class RandomTestLogEntry(BaseModel):
    """随机测试日志条目模型"""
    id: int
    task_id: str
    log_level: str = Field(..., description="日志级别: info, success, warning, error")
    message: str = Field(..., description="日志消息")
    created_at: str = Field(..., description="创建时间")


# 随机压力测试任务管理相关数据模型
class CreateRandomTestTaskRequest(BaseModel):
    """创建随机测试任务请求模型"""
    mode: str = Field(..., description="测试模式: duration, steps")
    duration: Optional[int] = Field(None, description="持续时间（分钟），mode为duration时必填")
    steps: Optional[int] = Field(None, description="测试步数，mode为steps时必填")
    black_screen_check_interval: int = Field(..., description="黑屏检测间隔")
    description: Optional[str] = Field(None, description="任务描述（可选）")


class RandomTestTaskListItem(BaseModel):
    """随机测试任务列表项模型"""
    task_id: str
    name: str
    description: Optional[str]
    mode: str
    duration: Optional[int]
    steps: Optional[int]
    black_screen_check_interval: int
    status: str  # saved, pending, running, completed, failed, cancelled
    total_executions: int
    current_steps: int
    last_execution_at: Optional[str]
    created_at: str


class RandomTestTaskDetail(BaseModel):
    """随机测试任务详情模型"""
    task_id: str
    name: str
    description: Optional[str]
    mode: str
    duration: Optional[int]
    steps: Optional[int]
    black_screen_check_interval: int
    status: str
    total_executions: int
    current_steps: int
    started_at: Optional[str]
    completed_at: Optional[str]
    last_execution_at: Optional[str]
    last_execution_steps: Optional[list]
    error_message: Optional[str]
    created_at: str
    updated_at: str
    replay_status: Optional[str]  # 复现状态：idle, running
    replay_current_step: Optional[int]  # 当前复现到第几步
    replay_total_steps: Optional[int]  # 复现总步数


class ReplayRequest(BaseModel):
    """复现请求模型"""
    from_step: Optional[int] = Field(0, description="从第几步开始复现（从0开始）")
    stop_on_error: bool = Field(False, description="遇到错误是否停止执行")


# 测试设置相关数据模型
class TestSettingsRequest(BaseModel):
    """测试设置请求模型"""
    exit_on_error: bool = Field(
        ...,
        description="遇到错误是否退出测试，True表示退出，False表示继续执行",
    )
    debug_mode: bool = Field(
        default=False,
        description="调试模式，True表示开启，False表示关闭",
    )
    bus_verification_on_teaching: bool = Field(
        default=False,
        description="示教录制每一步操作后是否弹出总线验证配置框，True表示弹出，False表示不弹出",
    )
    brake_duration: int = Field(
        default=3,
        description="刹车持续时间，单位为秒，默认3秒",
        ge=1,
        le=60,
    )
    check_black_screen_each_step: bool = Field(
        default=False,
        description="工作流执行过程中每个节点前是否检查黑屏，True表示检查，False表示不检查",
    )
    use_roi_for_ai_test: bool = Field(
        default=True,
        description="AI自主测试是否使用ROI裁剪，True表示使用，False表示使用完整帧",
    )


class TestSettingsResponse(BaseModel):
    """测试设置响应模型"""
    success: bool = Field(..., description="操作是否成功")
    exit_on_error: bool = Field(
        ...,
        description="遇到错误是否退出测试，True表示退出，False表示继续执行",
    )
    debug_mode: bool = Field(
        default=False,
        description="调试模式，True表示开启，False表示关闭",
    )
    bus_verification_on_teaching: bool = Field(
        default=False,
        description="示教录制每一步操作后是否弹出总线验证配置框，True表示弹出，False表示不弹出",
    )
    brake_duration: int = Field(
        default=3,
        description="刹车持续时间，单位为秒，默认3秒",
        ge=1,
        le=60,
    )
    check_black_screen_each_step: bool = Field(
        default=False,
        description="工作流执行过程中每个节点前是否检查黑屏，True表示检查，False表示不检查",
    )
    use_roi_for_ai_test: bool = Field(
        default=True,
        description="AI自主测试是否使用ROI裁剪，True表示使用，False表示使用完整帧",
    )
    message: Optional[str] = Field(None, description="响应消息")


# 总线协议相关数据模型
class BusMessageRequest(BaseModel):
    """总线消息请求模型"""
    id: int = Field(..., description="消息ID")
    is_extended_frame: bool = Field(default=False, description="是否为扩展帧")
    is_fd: bool = Field(default=False, description="是否为FD帧")
    name: str = Field(..., description="消息名称")
    description: str = Field(default="", description="消息描述")


class BusMessageResponse(BaseModel):
    """总线消息响应模型"""
    id: int
    is_extended_frame: bool
    is_fd: bool
    name: str
    description: str
    created_at: str
    updated_at: str


class BusSignalRequest(BaseModel):
    """总线信号请求模型"""
    message_id: int = Field(..., description="所属消息ID")
    bit_length: int = Field(..., description="位长度")
    factor: str = Field(..., description="因子")
    is_big_endian: bool = Field(default=False, description="是否大端序")
    is_float: bool = Field(default=False, description="是否为浮点数")
    is_signed: bool = Field(default=False, description="是否为有符号数")
    name: str = Field(..., description="信号名称")
    offset: str = Field(..., description="偏移量")
    start_bit: int = Field(..., description="起始位")
    description: str = Field(default="", description="信号描述")


class BusSignalResponse(BaseModel):
    """总线信号响应模型"""
    id: int
    message_id: int
    bit_length: int
    factor: str
    is_big_endian: bool
    is_float: bool
    is_signed: bool
    name: str
    offset: str
    start_bit: int
    description: str
    created_at: str
    updated_at: str


class PaginatedMessageResponse(BaseModel):
    """分页消息响应模型"""
    items: List[BusMessageResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class PaginatedSignalResponse(BaseModel):
    """分页信号响应模型"""
    items: List[BusSignalResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


# TODO LIST相关数据模型
class TodoListStepDetails(BaseModel):
    """TODO LIST步骤详细信息模型"""
    component_name: Optional[str] = Field(None, description="要点击的组件名称")
    target_page: Optional[str] = Field(None, description="目标页面名称")
    verification_criteria: Optional[dict] = Field(None, description="验证条件")


class CreateTodoListRequest(BaseModel):
    """创建TODO LIST请求模型"""
    user_instruction: str = Field(..., description="用户指令")


class TodoListStepResponse(BaseModel):
    """TODO LIST步骤响应模型"""
    id: int
    step_id: str
    step_order: int
    step_type: str
    description: str
    details: Optional[dict] = None
    sub_steps: Optional[List[dict]] = None  # 子步骤列表
    status: str
    result: Optional[str] = None
    error_message: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    created_at: str
    updated_at: str


class TodoListSessionResponse(BaseModel):
    """TODO LIST会话响应模型"""
    id: int
    session_id: str
    user_instruction: str
    current_page: Optional[str] = None
    status: str
    current_step_index: int
    total_steps: int
    error_message: Optional[str] = None
    created_at: str
    updated_at: str
    completed_at: Optional[str] = None
    steps: List[TodoListStepResponse] = []


class TodoListStatusResponse(BaseModel):
    """TODO LIST状态响应模型"""
    session_id: str
    status: str
    current_step_index: int
    total_steps: int
    current_step: Optional[TodoListStepResponse] = None


class PageRecognitionResult(BaseModel):
    """页面识别结果模型"""
    page_name: str = Field(..., description="识别的页面名称")
    page_features: List[str] = Field(..., description="页面特征列表")
    confidence: float = Field(default=1.0, description="置信度")


class TodoListPlanResult(BaseModel):
    """TODO LIST规划结果模型"""
    steps: List[dict] = Field(..., description="TODO LIST步骤列表")
    reasoning: str = Field(..., description="规划推理过程")


# ========== 示教任务管理相关数据模型 ==========

class CreateTeachingTaskRequest(BaseModel):
    """创建示教任务请求模型"""
    name: str = Field(..., min_length=1, max_length=255, description="任务名称")
    description: Optional[str] = Field(None, description="任务描述")


class UpdateTeachingTaskRequest(BaseModel):
    """更新示教任务请求模型"""
    name: Optional[str] = Field(None, min_length=1, max_length=255, description="任务名称")
    description: Optional[str] = Field(None, description="任务描述")


class StartTeachingTaskRecordingRequest(BaseModel):
    """开始示教任务录制请求模型"""
    initial_screen_state: Optional[dict] = Field(None, description="初始屏幕状态")


class AddTeachingTaskStepRequest(BaseModel):
    """添加示教任务步骤请求模型"""
    step_type: str = Field(..., description="操作类型")
    timestamp: int = Field(..., description="时间戳")
    coordinates: dict = Field(..., description="坐标信息")
    screen_state: Optional[dict] = Field(None, description="屏幕状态")
    bus_verification: Optional[BusVerificationConfig] = Field(None, description="总线验证配置")


class StopTeachingTaskRecordingRequest(BaseModel):
    """停止示教任务录制请求模型"""
    session_id: str = Field(..., description="录制会话ID")


class ExecuteTeachingTaskRequest(BaseModel):
    """执行示教任务请求模型"""
    loop_count: int = Field(default=10, ge=1, le=1000, description="循环次数")
    verification_strategy: str = Field(
        default="per_operation",
        description="验证策略: per_operation(每次操作), per_loop(每轮循环)"
    )


# ========== AI测试多会话聊天数据模型 ==========

class ChatSessionCreate(BaseModel):
    """创建聊天会话请求"""
    title: Optional[str] = Field(None, description="会话标题")


class ChatSessionResponse(BaseModel):
    """聊天会话响应"""
    id: int
    session_id: str
    title: str
    status: str
    test_session_id: Optional[str] = None
    created_at: str
    updated_at: str


class ChatMessageResponse(BaseModel):
    """聊天消息响应"""
    id: int
    message_id: str
    session_id: str
    role: str
    content: str
    message_type: str
    msg_metadata: Optional[dict] = None
    test_session_id: Optional[str] = None
    created_at: str


class ChatHistoryResponse(BaseModel):
    """聊天历史响应"""
    session: ChatSessionResponse
    messages: List[ChatMessageResponse]
