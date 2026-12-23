"""FastAPI应用主入口"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from config.settings import (CORS_ORIGINS, HOST, LOG_LEVEL, PORT, SSL_CERTFILE,
                             SSL_KEYFILE)
from database import close_database, get_db, init_database
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from uvicorn import Config, Server

# Managers
from managers import (ConnectionManager,
                      OperationManager, ScreenIdentificationManager,
                      TeachingManager)
from managers.teaching_task_manager import TeachingTaskManager
from managers.pressure_test_manager import PressureTestManager
from managers.random_test_manager import RandomTestManager
from managers.todo_list_manager import TodoListManager
from managers.robot_lock_manager import RobotLockManager

# Robot status decorator
from decorators.robot_status import set_manager

# Routers
from routers import (base_router, can_router,
                     operations_router, screen_router)
from routers.teaching_task import router as teaching_task_router
from routers.teaching_task import set_manager as set_teaching_task_manager
from routers.ai_test import router as ai_test_router
from routers.ai_test import set_managers as set_ai_test_managers
from routers.ai_test import set_uog_capture_manager
from routers.annotation import router as annotation_router
from routers.base import set_manager as set_base_manager
from routers.bus_protocol import router as bus_protocol_router
from routers.knowledge import router as knowledge_router
from routers.operations import set_managers as set_operations_managers, set_additional_managers as set_operations_additional_managers
from routers.pressure_test import router as pressure_test_router
from routers.pressure_test import set_manager as set_pressure_test_manager
from routers.random_test import router as random_test_router
from routers.random_test import set_manager as set_random_test_manager
from routers.self_learning import router as self_learning_router
from routers.self_learning import set_manager as set_self_learning_manager
from routers.settings import router as settings_router
from routers.prompt_templates import router as prompt_templates_router
from routers.todo_list import router as todo_list_router
from routers.todo_list import set_managers as set_todo_list_managers
from routers.tts import router as tts_router
from routers.tts import set_manager as set_tts_manager

# WebSocket
from websocket import handle_websocket
from websocket.handler import set_managers as set_ws_managers

# Agent factories
from agents.ai_test_tools import set_ai_test_tools_managers

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)


class IgnoreAsyncioWinError10054Filter(logging.Filter):
    """过滤掉 asyncio 记录的 WinError 10054 连接重置错误日志"""

    def filter(self, record: logging.LogRecord) -> bool:
        # 处理 asyncio 及其子 logger（如 asyncio.proactor_events）
        if record.name.startswith("asyncio"):
            msg = str(record.getMessage())
            # 这些日志一般分成多条：一条是 _call_connection_lost，另一条是 WinError 10054
            # 只要命中任意一个关键字，就认为是该类连接重置噪声，直接丢弃
            if "WinError 10054" in msg or "_ProactorBasePipeTransport._call_connection_lost" in msg:
                return False
        return True


class IgnoreWebsocketKeepalivePingFilter(logging.Filter):
    """过滤 websockets 库 keepalive ping 竞态条件的 ERROR 日志"""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = str(record.getMessage())
        # websockets 库在连接断开时的 keepalive ping 竞态 bug
        # https://github.com/aaugustin/websockets/issues/1423
        if "keepalive ping failed" in msg or "keepalive ping timeout" in msg:
            return False
        return True


logger = logging.getLogger(__name__)
asyncio_logger = logging.getLogger("asyncio")
asyncio_logger.addFilter(IgnoreAsyncioWinError10054Filter())

# 过滤 websockets 库内部的 keepalive ping 噪声日志
websockets_logger = logging.getLogger("websockets")
websockets_logger.addFilter(IgnoreWebsocketKeepalivePingFilter())
websockets_protocol_logger = logging.getLogger("websockets.protocol")
websockets_protocol_logger.addFilter(IgnoreWebsocketKeepalivePingFilter())

# 创建全局管理器实例
manager = ConnectionManager()
operation_manager = OperationManager()
teaching_manager = TeachingManager()
screen_identification_manager = ScreenIdentificationManager(teaching_manager)
robot_lock_manager = RobotLockManager(manager)
pressure_test_manager = PressureTestManager(manager, operation_manager, robot_lock_manager)
teaching_task_manager = TeachingTaskManager(teaching_manager, pressure_test_manager)
random_test_manager = RandomTestManager(manager, operation_manager, robot_lock_manager)
todo_list_manager = TodoListManager(manager, operation_manager)
# 应用生命周期管理
@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时执行

    # 使用 SQLAlchemy 统一初始化所有数据库表
    logger.info("初始化数据库表...")
    await init_database()
    logger.info("数据库表初始化完成")

    screen_identification_manager.start_worker()

    # 初始化默认提示词模板
    from managers.prompt_template_manager import get_prompt_template_manager
    template_manager = get_prompt_template_manager()
    await template_manager.initialize_defaults()
    await template_manager._refresh_cache()
    logger.info("提示词模板管理器初始化完成")

    # 初始化 AI 测试工具的管理器
    set_ai_test_tools_managers(manager, operation_manager)
    logger.info("AI 测试工具管理器初始化完成")

    # 初始化 UI-TARS 测试管理器（B1/B3/B4/B5/B6）
    # Phase 3+ 集成：可选注入 PSE、UOGContextInjector、CVExplorer
    from managers.uitars_test_manager import UITARSTestManager, set_uitars_test_manager
    global uitars_test_manager

    # 尝试初始化 PSE（如果依赖可用）
    page_state_estimator = None
    uog_context_injector = None
    cv_explorer = None
    try:
        from agents.page_state_estimator import (
            PageStateEstimator,
            CandidateGenerator,
            BeliefUpdater,
            StateMemory,
            RAW_VISUAL_CONFIDENCE_THRESHOLD,
        )
        from agents.hybrid_observation_evaluator import HybridObservationEvaluator
        from agents.cv_page_matcher import CVPageMatcher
        from agents.page_feature_store import PageFeatureStore
        from agents.score_calibrator import ScoreCalibrator

        feature_store = PageFeatureStore(get_db)
        cv_matcher = CVPageMatcher(feature_store)
        hybrid_evaluator = HybridObservationEvaluator(
            cv_matcher=cv_matcher,
            llm_evaluator=None,  # LLM fallback 可选
            confidence_threshold=RAW_VISUAL_CONFIDENCE_THRESHOLD,
        )
        score_calibrator = ScoreCalibrator(method="softmax", temperature=0.1)

        # 从数据库加载 UOG 转移关系
        from sqlalchemy import select
        from database.models.knowledge import KnowledgeTransition, KnowledgePage
        async with get_db() as db:
            transitions_result = await db.execute(
                select(
                    KnowledgeTransition.source_page_id,
                    KnowledgeTransition.action,
                    KnowledgeTransition.target_page_id,
                )
            )
            transitions_map = {}
            all_pages = set()
            for src, act, tgt in transitions_result.all():
                key = (src, act)
                if key not in transitions_map:
                    transitions_map[key] = []
                transitions_map[key].append(tgt)
                all_pages.add(src)
                all_pages.add(tgt)

            # 补充所有已知页面（孤立页面）
            pages_result = await db.execute(
                select(KnowledgePage.page_id, KnowledgePage.page_name)
            )
            page_names = {}
            for pid, page_name in pages_result.all():
                all_pages.add(pid)
                page_names[pid] = page_name or pid

        candidate_generator = CandidateGenerator(
            transitions_map,
            all_pages,
            page_names=page_names,
        )
        belief_updater = BeliefUpdater(transitions_map)
        state_memory = StateMemory()

        page_state_estimator = PageStateEstimator(
            candidate_generator=candidate_generator,
            observation_evaluator=hybrid_evaluator.evaluate,
            score_calibrator=score_calibrator.calibrate,
            belief_updater=belief_updater,
            state_memory=state_memory,
        )
        logger.info("[PSE] PageStateEstimator 已初始化")
    except Exception as e:
        logger.warning(f"[PSE] 初始化失败（可能依赖未就绪）: {e}")
        page_state_estimator = None

    # 初始化 UOGContextInjector
    try:
        from agents.uog_context_injector import UOGContextInjector
        uog_context_injector = UOGContextInjector(get_db)
        logger.info("[UOGContextInjector] 已初始化")
    except Exception as e:
        logger.warning(f"[UOGContextInjector] 初始化失败: {e}")
        uog_context_injector = None

    uitars_test_manager = UITARSTestManager(
        connection_manager=manager,
        operation_manager=operation_manager,
        todo_list_manager=todo_list_manager,
        db_session_factory=get_db,
        page_state_estimator=page_state_estimator,
        uog_context_injector=uog_context_injector,
        cv_explorer=cv_explorer,
    )
    set_uitars_test_manager(uitars_test_manager)
    logger.info("UI-TARS 测试管理器初始化完成")

    # 初始化 RoboTest 测试管理器（B-Robo baseline, ICSE 2024 reproduction,
    # exploration-only physical baseline.
    from managers.robotest_test_manager import (
        RoboTestTestManager,
        set_robotest_test_manager,
    )
    global robotest_test_manager
    robotest_test_manager = RoboTestTestManager(
        connection_manager=manager,
        operation_manager=operation_manager,
        todo_list_manager=todo_list_manager,
        db_session_factory=get_db,
    )
    set_robotest_test_manager(robotest_test_manager)

    # AppAgent external baseline: official reasoning/reflection flow with
    # external-camera perception and physical click execution only.
    from managers.appagent_test_manager import AppAgentTestManager, set_appagent_test_manager
    appagent_test_manager = AppAgentTestManager(
        connection_manager=manager,
        operation_manager=operation_manager,
        todo_list_manager=todo_list_manager,
        db_session_factory=get_db,
    )
    set_appagent_test_manager(appagent_test_manager)
    logger.info("AppAgent physical baseline manager initialized")
    logger.info("RoboTest 测试管理器初始化完成")

    # 初始化 CVExplorer（如果依赖可用）
    try:
        from agents.cv_explorer import CVExplorer
        from agents.uog_recorder import UOGRecorder
        from agents.topology_prompt_builder import TopologyPromptBuilder

        uog_recorder = UOGRecorder(get_db, device_id="default")
        topology_prompt_builder = TopologyPromptBuilder(get_db)

        cv_explorer = CVExplorer(
            uitars_test_manager=uitars_test_manager,
            page_state_estimator=page_state_estimator,
            uog_recorder=uog_recorder,
            topology_prompt_builder=topology_prompt_builder,
            db_session_factory=get_db,
        )
        # 将 CVExplorer 回注到 UITARSTestManager
        uitars_test_manager.cv_explorer = cv_explorer
        logger.info("[CVExplorer] 已初始化")
    except Exception as e:
        logger.warning(f"[CVExplorer] 初始化失败（可能依赖未就绪）: {e}")
        cv_explorer = None

    # 初始化自主学习（UOG探索）管理器
    from managers.self_learning_manager import SelfLearningManager
    global self_learning_manager
    self_learning_manager = SelfLearningManager(
        connection_manager=manager,
        operation_manager=operation_manager,
        db_session_factory=get_db,
        robot_lock_manager=robot_lock_manager,
        uitars_test_manager=uitars_test_manager,
        cv_explorer=cv_explorer,
    )
    set_self_learning_manager(self_learning_manager)
    logger.info("自主学习管理器初始化完成")

    # 初始化 AI 测试中的 UOG 单步人工采集链路。
    from managers.uog_capture_manager import UOGCaptureManager

    uog_capture_manager = UOGCaptureManager(
        connection_manager=manager,
        operation_manager=operation_manager,
        db_session_factory=get_db,
        robot_lock_manager=robot_lock_manager,
        uitars_test_manager=uitars_test_manager,
        page_state_estimator=page_state_estimator,
    )
    set_uog_capture_manager(uog_capture_manager)
    logger.info("AI 测试 UOG 单步采集管理器初始化完成")

    # 清理过期的机器人锁
    await robot_lock_manager.cleanup_stale_locks()
    logger.info("Robot lock manager initialized")

    # Set manager for robot status decorator
    set_manager(manager)
    logger.info("Robot status decorator manager initialized")

    # 启用运行时性能计时收集（论文用数据）
    enable_timing = os.getenv("ENABLE_TIMING", "false").lower() == "true"
    if enable_timing:
        # 惰性导入：避免触发 utils/__init__.py 的级联导入
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location(
            "_timing_collector",
            os.path.join(os.path.dirname(__file__), "utils", "timing_collector.py"),
        )
        _timing_collector = importlib.util.module_from_spec(spec)
        sys.modules["_timing_collector"] = _timing_collector  # 注册到 sys.modules，@dataclass 需要
        spec.loader.exec_module(_timing_collector)
        _timing_collector.patch_all()
        _timing_collector.TimingCollector.get().clear()
        logger.info("[Timing] 性能计时收集器已启用")

    yield

    # 关闭时执行
    if enable_timing:
        collector = _timing_collector.TimingCollector.get()
        collector.export_csv("timing_raw.csv")
        collector.export_summary_json("timing_summary.json")
        collector.print_summary()
        logger.info("[Timing] 性能数据已导出")

    screen_identification_manager.stop_worker()

    # 关闭数据库连接
    await close_database()
    logger.info("数据库连接已关闭")


# 创建 FastAPI 应用
app = FastAPI(
    title="Probe Testing Backend",
    version="1.0.0",
    lifespan=lifespan
)

# 配置 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 设置路由中的管理器实例
set_base_manager(manager)
set_operations_managers(manager, operation_manager)
set_operations_additional_managers(
    pressure_test_manager,
    random_test_manager,
    teaching_task_manager,
    todo_list_manager
)
set_teaching_task_manager(teaching_task_manager)
set_pressure_test_manager(pressure_test_manager)
set_random_test_manager(random_test_manager)
set_tts_manager(manager)
set_ws_managers(manager, operation_manager)
set_ai_test_managers(manager, operation_manager, todo_list_manager)
set_todo_list_managers(todo_list_manager, manager, operation_manager)
logger.info("测试执行代理管理器初始化完成")

# Set robot lock manager in routers
from routers.base import set_robot_lock_manager
set_robot_lock_manager(robot_lock_manager)

# 注册路由
app.include_router(base_router)
app.include_router(operations_router)
app.include_router(screen_router)
app.include_router(teaching_task_router)
app.include_router(knowledge_router)
app.include_router(tts_router)
app.include_router(can_router)
app.include_router(pressure_test_router)
app.include_router(random_test_router)
app.include_router(settings_router)
app.include_router(prompt_templates_router)
app.include_router(ai_test_router)
app.include_router(bus_protocol_router)
app.include_router(annotation_router)
app.include_router(todo_list_router)
app.include_router(self_learning_router)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket 端点，处理客户端连接和消息"""
    await handle_websocket(websocket)


if __name__ == "__main__":
    # 为 Windows Proactor 循环设置自定义异常处理，过滤掉常见的连接重置噪声（WinError 10054）
    def ignore_connection_reset_error(loop, context):
        exc = context.get("exception")
        if isinstance(exc, ConnectionResetError) and getattr(exc, "winerror", None) == 10054:
            # 前端页面切换 / 浏览器关闭 等场景下，远端强制关闭连接是预期行为，降级为 debug 日志
            logger.debug("忽略 WinError 10054 连接重置错误（远端主动关闭连接）: %s", exc)
            return
        loop.default_exception_handler(context)

    # 获取或创建事件循环（兼容 Python 3.10+）
    try:
        # 尝试获取正在运行的事件循环
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # 如果没有运行的事件循环，创建新的
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    loop.set_exception_handler(ignore_connection_reset_error)

    # 配置 uvicorn，设置较长的 WebSocket 超时时间，防止主动关闭连接
    config_params = {
        "app": app,
        "host": HOST,
        "port": PORT,
        "log_level": LOG_LEVEL,
    }

    # 只有在证书文件存在时才启用 SSL
    if SSL_KEYFILE and SSL_CERTFILE:
        config_params["ssl_keyfile"] = str(SSL_KEYFILE)
        config_params["ssl_certfile"] = str(SSL_CERTFILE)
        logger.info(f"✓ SSL 已启用: {SSL_KEYFILE.name}, {SSL_CERTFILE.name}")
    else:
        logger.info("ℹ 使用 HTTP 模式启动服务器")

    config = Config(**config_params)
    server = Server(config)
    server.run()
