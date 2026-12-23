"""Pytest 全局 fixtures 与配置。"""
import os

# 在导入任何业务模块前跳过环境变量必填校验，避免测试因未配置 env 而失败。
os.environ.setdefault("SKIP_ENV_VALIDATION", "true")

# 为测试提供一组安全的默认环境变量，避免各测试手动 mock settings。
# 注意：不设置 DATABASE_URL，让测试自行决定使用真实 PostgreSQL 或 sqlite 内存数据库。
os.environ.setdefault("MODEL_API_KEY", "test-api-key")
os.environ.setdefault("MODEL_BASE_URL", "http://localhost:8001/v1")
os.environ.setdefault("MODEL_ID", "test-model")
os.environ.setdefault("UITARS_BASE_URL", "http://localhost:8002/v1")
os.environ.setdefault("UITARS_API_KEY", "test-uitars-key")


import pytest

OFFLINE_MODULES = {'test_settings_validation.py', 'test_experiment_profiles.py', 'test_appagent_physical_adapter.py', 'test_build_uog_cli.py', 'test_target_resolver.py', 'test_ui_element_detector.py', 'test_robotest_pop_planner.py', 'test_action_parser.py', 'test_rq2_module_timing.py', 'test_prompt_ablation.py', 'test_uog_task_controller.py', 'test_page_state_estimator.py', 'test_cv_matcher_and_pse.py'}

def pytest_addoption(parser):
    parser.addoption("--run-resource-tests", action="store_true", default=False,
                     help="Collect additional tests that may need private resources/services/hardware")

def pytest_ignore_collect(collection_path, config):
    if config.getoption("--run-resource-tests"):
        return None
    if collection_path.is_file() and collection_path.suffix == ".py":
        if collection_path.name.startswith("test_") and collection_path.name not in OFFLINE_MODULES:
            return True
    return None

def pytest_collection_modifyitems(items):
    for item in items:
        if item.path.name not in OFFLINE_MODULES:
            item.add_marker(pytest.mark.external_resource)
