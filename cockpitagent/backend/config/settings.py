"""应用配置"""
import os
from pathlib import Path

# 项目根目录（backend/）
BASE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE_DIR.parents[1]

# 加载项目根目录 .env 文件（必须在 os.getenv 调用之前）
try:
    from dotenv import load_dotenv
    _env_path = REPO_ROOT / ".env"
    if _env_path.exists():
        load_dotenv(_env_path)
except ImportError:
    pass  # python-dotenv 未安装时静默跳过

# 数据库配置（必填，禁止在代码中写死密码）
DATABASE_URL = os.getenv("DATABASE_URL")

# 目录配置
TEACHING_DIR = BASE_DIR / "teaching_files"
VERIFICATION_IMAGES_DIR = BASE_DIR / "verification_images"
CONTEXT_FILE = Path(os.getenv("CONTEXT_FILE", str(BASE_DIR / "resources" / "context.json")))
CONTEXT_TEXT_FILE = Path(os.getenv("CONTEXT_TEXT_FILE", str(BASE_DIR / "resources" / "context.md")))
ELEMENTS_TEXT_FILE = Path(os.getenv("ELEMENTS_TEXT_FILE", str(BASE_DIR / "resources" / "elements.txt")))
# 确保目录存在
TEACHING_DIR.mkdir(exist_ok=True)
VERIFICATION_IMAGES_DIR.mkdir(exist_ok=True)

# 环境配置
ENV = os.getenv("ENV", "prod").lower()

# ENV = "dev"  # 强制开发环境（测试用）

# 模型配置 - 根据环境选择不同的默认值
if ENV == "prod":
    # 生产环境：使用 Doubao 模型服务
    _default_base_url = "https://ark.cn-beijing.volces.com/api/v3"
    _default_model_id = "doubao-seed-1-6-vision-250815"
else:
    # 开发环境：使用本地 Qwen
    _default_base_url = "http://localhost:8001/v1"
    _default_model_id = "Qwen/Qwen3.5-35B-A3B-FP8"

# 模型配置（统一配置，用于所有 AI 任务）
# 环境变量支持: MODEL_*（推荐）、VISION_*（向后兼容）
MODEL_BASE_URL = os.getenv("MODEL_BASE_URL", _default_base_url)
MODEL_ID = os.getenv("MODEL_ID", _default_model_id)
MODEL_API_KEY = os.getenv("MODEL_API_KEY")

# AppAgent external baseline. These default to the shared multimodal endpoint
# but remain independently configurable for reproducible baseline runs.
APPAGENT_BASE_URL = os.getenv("APPAGENT_BASE_URL") or MODEL_BASE_URL
APPAGENT_MODEL_ID = os.getenv("APPAGENT_MODEL_ID") or MODEL_ID
APPAGENT_API_KEY = os.getenv("APPAGENT_API_KEY") or MODEL_API_KEY or ""
APPAGENT_MAX_TOKENS = int(os.getenv("APPAGENT_MAX_TOKENS", "512"))
APPAGENT_TEMPERATURE = float(os.getenv("APPAGENT_TEMPERATURE", "0.0"))
APPAGENT_MODEL_TIMEOUT = float(os.getenv("APPAGENT_MODEL_TIMEOUT", "90"))
APPAGENT_FRAME_TIMEOUT = float(os.getenv("APPAGENT_FRAME_TIMEOUT", "8"))
APPAGENT_STABLE_FRAME_COUNT = int(os.getenv("APPAGENT_STABLE_FRAME_COUNT", "2"))
APPAGENT_STABLE_DIFF_THRESHOLD = float(os.getenv("APPAGENT_STABLE_DIFF_THRESHOLD", "2.0"))
APPAGENT_PERCEPTION_MAX_TOKENS = int(os.getenv("APPAGENT_PERCEPTION_MAX_TOKENS", "2048"))
APPAGENT_PERCEPTION_THINKING = (
    os.getenv("APPAGENT_PERCEPTION_THINKING", "").strip().lower() or None
)

# UI-TARS 模型配置（用于 Worker 层视觉定位）
# 默认使用本地部署的 UI-TARS-1.5-7B (端口 8002) 和 UI-TARS-2B-SFT (端口 8004)
UITARS_BASE_URL = os.getenv("UITARS_BASE_URL", "http://localhost:8002/v1")
UITARS_MODEL_ID = os.getenv("UITARS_MODEL_ID", "UI-TARS-1.5-7B")

# Credentials are supplied through environment variables.
UITARS_API_KEY = os.getenv("UITARS_API_KEY", "")


# 服务器配置
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", 8081))
LOG_LEVEL = os.getenv("LOG_LEVEL", "warning")

# SSL 证书配置
_ssl_keyfile_path = os.getenv("SSL_KEYFILE", str(REPO_ROOT / "cert" / "localhost-key.pem"))
_ssl_certfile_path = os.getenv("SSL_CERTFILE", str(REPO_ROOT / "cert" / "localhost.pem"))

# 检查证书文件是否存在
_ssl_keyfile = Path(_ssl_keyfile_path)
_ssl_certfile = Path(_ssl_certfile_path)

if _ssl_keyfile.exists() and _ssl_certfile.exists():
    SSL_KEYFILE = _ssl_keyfile
    SSL_CERTFILE = _ssl_certfile
else:
    SSL_KEYFILE = None
    SSL_CERTFILE = None
    if not _ssl_keyfile.exists():
        print(f" SSL密钥文件未找到: {_ssl_keyfile}")
    if not _ssl_certfile.exists():
        print(f" SSL证书文件未找到: {_ssl_certfile}")
    print(" 将使用 HTTP 模式启动服务器")

# CORS 配置
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")

# Robot Lock Settings
ENABLE_ROBOT_LOCK = os.getenv("ENABLE_ROBOT_LOCK", "true").lower() == "true"
ROBOT_LOCK_TIMEOUT_MINUTES = int(os.getenv("ROBOT_LOCK_TIMEOUT_MINUTES", "5"))

# CLIP UI State Recognition Service
CLIP_SERVER_URL = os.getenv("CLIP_SERVER_URL", "http://localhost:8010")

# ===== Phase 0: UOG/PSE removal + context.md + thin manager switches =====
ENABLE_UOG = os.getenv("ENABLE_UOG", "false").lower() == "true"
EXPERIMENTAL_DIRECT_WORKER = os.getenv("EXPERIMENTAL_DIRECT_WORKER", "false").lower() == "true"
# Legacy boolean selector for the fine-tuned distilled_c model.  Explicit
# model_size="2B" always means the official UI-TARS-2B-SFT model.
USE_DISTILLED_MODEL = os.getenv("USE_DISTILLED_MODEL", "false").lower() == "true"
ENABLE_FRAME_RESIZE = os.getenv("ENABLE_FRAME_RESIZE", "false").lower() == "true"

# Official UI-TARS-2B-SFT endpoint.  The old DISTILLED_UITARS_* names are
# retained as fallbacks because earlier deployments used them for this model.
UITARS_2B_BASE_URL = os.getenv(
    "UITARS_2B_BASE_URL",
    os.getenv("DISTILLED_UITARS_BASE_URL", "http://localhost:8004/v1"),
)
UITARS_2B_MODEL_ID = os.getenv(
    "UITARS_2B_MODEL_ID",
    os.getenv("DISTILLED_UITARS_MODEL_ID", "UI-TARS-2B-SFT"),
)

# Deprecated compatibility aliases; new code should use UITARS_2B_*.
DISTILLED_UITARS_BASE_URL = UITARS_2B_BASE_URL
DISTILLED_UITARS_MODEL_ID = UITARS_2B_MODEL_ID

# C 组硬标签蒸馏 LoRA 服务，与 7B-AWQ 一样直接访问服务器端口。
DISTILLED_C_UITARS_BASE_URL = os.getenv(
    "DISTILLED_C_UITARS_BASE_URL", "http://localhost:8765/v1"
)
DISTILLED_C_UITARS_MODEL_ID = os.getenv(
    "DISTILLED_C_UITARS_MODEL_ID", "/model"
)
DISTILLED_C_UITARS_API_KEY = os.getenv(
    "DISTILLED_C_UITARS_API_KEY", UITARS_API_KEY
)
UITARS_2B_CLICK_DONE_BASE_URL = os.getenv(
    "UITARS_2B_CLICK_DONE_BASE_URL", "http://localhost:8766/v1"
)
UITARS_2B_CLICK_DONE_MODEL_ID = os.getenv(
    "UITARS_2B_CLICK_DONE_MODEL_ID", "/model"
)
UITARS_2B_CLICK_DONE_API_KEY = os.getenv(
    "UITARS_2B_CLICK_DONE_API_KEY", UITARS_API_KEY
)

# UI-TARS generation settings
# max_tokens: 2B-SFT 容易重复/截断，可单独调大；官方示例用 128
UITARS_MAX_TOKENS = int(os.getenv("UITARS_MAX_TOKENS", "256"))
UITARS_2B_MAX_TOKENS = int(
    os.getenv(
        "UITARS_2B_MAX_TOKENS",
        os.getenv("DISTILLED_UITARS_MAX_TOKENS", "256"),
    )
)
DISTILLED_UITARS_MAX_TOKENS = UITARS_2B_MAX_TOKENS
DISTILLED_C_UITARS_MAX_TOKENS = int(
    os.getenv("DISTILLED_C_UITARS_MAX_TOKENS", "64")
)
UITARS_2B_CLICK_DONE_MAX_TOKENS = int(
    os.getenv("UITARS_2B_CLICK_DONE_MAX_TOKENS", "64")
)

# Qwen3.6-27B-BF16 endpoint (GPU 1, public)
QWEN_BASE_URL = os.getenv("QWEN_BASE_URL", "http://localhost:8003/v1")
QWEN_MODEL_ID = os.getenv("QWEN_MODEL_ID", "Qwen3.6-27B-BF16")
QWEN_MAX_TOKENS = int(os.getenv("QWEN_MAX_TOKENS", "512"))

# Credentials are supplied through environment variables.
QWEN_API_KEY = os.getenv("QWEN_API_KEY", "")

# Qwen verifier endpoint used only for final terminate verification.
# Keep this separate from QWEN_BASE_URL so the worker model and verifier service
# can move independently across GPUs/ports.
QWEN_VERIFIER_BASE_URL = os.getenv("QWEN_VERIFIER_BASE_URL", "http://localhost:8008/v1")
QWEN_VERIFIER_MODEL_ID = os.getenv("QWEN_VERIFIER_MODEL_ID", "Qwen3.6-27B-FP8")
QWEN_VERIFIER_API_KEY = os.getenv("QWEN_VERIFIER_API_KEY", "not-needed")
QWEN_VERIFIER_TIMEOUT = int(os.getenv("QWEN_VERIFIER_TIMEOUT", "15"))

# frequency_penalty: 官方 2B 示例用 1.0 抑制重复；7B/Qwen 默认 0.0 保持原有行为
UITARS_FREQUENCY_PENALTY = float(os.getenv("UITARS_FREQUENCY_PENALTY", "0.0"))
UITARS_2B_FREQUENCY_PENALTY = float(
    os.getenv(
        "UITARS_2B_FREQUENCY_PENALTY",
        os.getenv("DISTILLED_UITARS_FREQUENCY_PENALTY", "1.0"),
    )
)
DISTILLED_UITARS_FREQUENCY_PENALTY = UITARS_2B_FREQUENCY_PENALTY

# 是否使用 UI-TARS 官方提示词模板（含 <|box_start|>/<|box_end|>）
# auto: 仅对 distilled/2B 模型启用；true/false 强制开关
UITARS_USE_OFFICIAL_PROMPT = os.getenv("UITARS_USE_OFFICIAL_PROMPT", "auto").lower()

# ===== Quantized UI-TARS-7B endpoint (heterogeneous quantization) =====
# 用户在另一台服务器部署 AWQ 量化模型后，填写以下环境变量即可切换。
# 默认端口 8006，model 字段为 "/model"，与 8002（BF16）共享 API key。
# 调用格式与 7B 几乎完全相同，仅 url 与 model 不同。
QUANTIZED_UITARS_BASE_URL = os.getenv(
    "QUANTIZED_UITARS_BASE_URL", "http://localhost:8006/v1"
)
QUANTIZED_UITARS_MODEL_ID = os.getenv("QUANTIZED_UITARS_MODEL_ID", "/model")

# Quantized model credentials default to UITARS_API_KEY.
QUANTIZED_UITARS_API_KEY = os.getenv("QUANTIZED_UITARS_API_KEY", UITARS_API_KEY)

QUANTIZED_UITARS_MAX_TOKENS = int(
    os.getenv("QUANTIZED_UITARS_MAX_TOKENS", "128")
)
QUANTIZED_UITARS_FREQUENCY_PENALTY = float(
    os.getenv("QUANTIZED_UITARS_FREQUENCY_PENALTY", "0.0")
)

# ===== UOG 固定顶/底栏配置 =====
# 顶部状态栏与底部 Dock 栏在所有页面几乎固定，按坐标识别后从 per-page 元素中剔除，
# 改为在 prompt 中统一声明。
UOG_FIXED_BAR_TOP_THRESHOLD = float(os.getenv("UOG_FIXED_BAR_TOP_THRESHOLD", "0.08"))
UOG_FIXED_BAR_BOTTOM_THRESHOLD = float(
    os.getenv("UOG_FIXED_BAR_BOTTOM_THRESHOLD", "0.92")
)
_UOG_FIXED_BAR_KEYWORDS_STR = os.getenv(
    "UOG_FIXED_BAR_KEYWORDS",
    "主页,电话,地图,导航,音乐,应用抽屉,应用列表,返回,"
    "Home,Phone,Map,Nav,Music,Apps,Back",
)
UOG_FIXED_BAR_KEYWORDS = tuple(
    k.strip() for k in _UOG_FIXED_BAR_KEYWORDS_STR.split(",") if k.strip()
)

# 通用底部 Dock 栏参考模板（人工清洗后的核心图标，0-1000 坐标画布）
UOG_DOCK_ICONS_PATH = Path(
    os.getenv(
        "UOG_DOCK_ICONS_PATH",
        str(BASE_DIR / "scripts" / "UOG_manual" / "detect_Dock" / "dock_icons.json"),
    )
)


# ===== 必填环境变量校验 =====
def validate_required_env_vars() -> None:
    """校验启动所依赖的必填环境变量。

    测试场景可通过设置 SKIP_ENV_VALIDATION=true 跳过校验。
    """
    if os.getenv("SKIP_ENV_VALIDATION", "").lower() in ("1", "true", "yes"):
        return

    missing = []
    if not DATABASE_URL:
        missing.append("DATABASE_URL")
    if not MODEL_API_KEY:
        missing.append("MODEL_API_KEY")

    if missing:
        raise RuntimeError(
            f"缺少必填环境变量: {', '.join(missing)}。"
            "请参照项目根目录 .env.example 进行配置，"
            "或在测试/调试时设置 SKIP_ENV_VALIDATION=true 跳过校验。"
        )


validate_required_env_vars()
