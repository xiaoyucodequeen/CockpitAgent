"""测试 backend/config/settings.py 的环境变量校验逻辑。"""
import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture
def clean_settings_module():
    """确保每次测试都重新加载 settings 模块。"""
    # 备份并清理
    original_env = {}
    keys = [
        "SKIP_ENV_VALIDATION",
        "DATABASE_URL",
        "MODEL_API_KEY",
        "UITARS_2B_BASE_URL",
        "UITARS_2B_MODEL_ID",
        "DISTILLED_UITARS_BASE_URL",
        "DISTILLED_UITARS_MODEL_ID",
    ]
    for key in keys:
        original_env[key] = os.environ.get(key)

    # 清除已加载的 settings 模块缓存
    to_remove = [name for name in sys.modules if "config.settings" in name or name == "config.settings"]
    for name in to_remove:
        del sys.modules[name]

    yield original_env

    # 恢复环境变量
    for key, value in original_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    # 清理模块缓存
    to_remove = [name for name in sys.modules if "config.settings" in name or name == "config.settings"]
    for name in to_remove:
        del sys.modules[name]


def test_missing_required_env_vars_raises(clean_settings_module):
    """缺少 DATABASE_URL 与 MODEL_API_KEY 时应抛出 RuntimeError。"""
    os.environ["SKIP_ENV_VALIDATION"] = "false"
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("MODEL_API_KEY", None)

    with pytest.raises(RuntimeError) as exc_info:
        import importlib
        import config.settings as settings_module
        importlib.reload(settings_module)

    msg = str(exc_info.value)
    assert "DATABASE_URL" in msg
    assert "MODEL_API_KEY" in msg


def test_skip_validation_allows_missing_env(clean_settings_module):
    """设置 SKIP_ENV_VALIDATION=true 时即使缺少变量也不报错。"""
    os.environ["SKIP_ENV_VALIDATION"] = "true"
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("MODEL_API_KEY", None)

    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)

    assert settings_module.DATABASE_URL is None
    assert settings_module.MODEL_API_KEY is None


def test_uog_keywords_parsed_from_env(clean_settings_module):
    """UOG_FIXED_BAR_KEYWORDS 能从逗号分隔字符串解析为元组。"""
    os.environ["SKIP_ENV_VALIDATION"] = "true"
    os.environ["UOG_FIXED_BAR_KEYWORDS"] = "Home,Phone,Map"

    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)

    assert settings_module.UOG_FIXED_BAR_KEYWORDS == ("Home", "Phone", "Map")


def test_quantized_uitars_api_key_fallback(clean_settings_module):
    """未显式设置 QUANTIZED_UITARS_API_KEY 时回退到 UITARS_API_KEY。"""
    os.environ["SKIP_ENV_VALIDATION"] = "true"
    os.environ["UITARS_API_KEY"] = "shared-key"
    os.environ.pop("QUANTIZED_UITARS_API_KEY", None)

    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)

    assert settings_module.QUANTIZED_UITARS_API_KEY == "shared-key"


def test_official_2b_uses_new_environment_names(clean_settings_module):
    os.environ["SKIP_ENV_VALIDATION"] = "true"
    os.environ["UITARS_2B_BASE_URL"] = "http://official-2b:8004/v1"
    os.environ["UITARS_2B_MODEL_ID"] = "UI-TARS-2B-SFT"

    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)

    assert settings_module.UITARS_2B_BASE_URL == "http://official-2b:8004/v1"
    assert settings_module.UITARS_2B_MODEL_ID == "UI-TARS-2B-SFT"


def test_official_2b_accepts_legacy_environment_names(clean_settings_module):
    os.environ["SKIP_ENV_VALIDATION"] = "true"
    os.environ.pop("UITARS_2B_BASE_URL", None)
    os.environ.pop("UITARS_2B_MODEL_ID", None)
    os.environ["DISTILLED_UITARS_BASE_URL"] = "http://legacy-2b:8004/v1"
    os.environ["DISTILLED_UITARS_MODEL_ID"] = "legacy-2b"

    import importlib
    import config.settings as settings_module
    importlib.reload(settings_module)

    assert settings_module.UITARS_2B_BASE_URL == "http://legacy-2b:8004/v1"
    assert settings_module.UITARS_2B_MODEL_ID == "legacy-2b"
