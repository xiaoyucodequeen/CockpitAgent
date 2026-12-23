# Test selection

The default `python -m pytest -q` collects these existing synthetic/mock suites:

- `test_action_parser.py`
- `test_target_resolver.py`
- `test_uog_task_controller.py`
- `test_experiment_profiles.py`
- `test_rq2_module_timing.py`
- `test_appagent_physical_adapter.py`
- `test_page_state_estimator.py`
- `test_cv_matcher_and_pse.py`
- `test_ui_element_detector.py`
- `test_settings_validation.py`
- `test_build_uog_cli.py`
- `test_robotest_pop_planner.py`
- `test_prompt_ablation.py`

Other retained tests are excluded at collection time, rather than being counted
as passing. Some reference private screenshots, deployment paths, PostgreSQL,
model endpoints, or hardware. `--run-resource-tests` enables their collection;
use explicit paths after reviewing their prerequisites. It is not a promise that
the full development test suite can run from the distributed artifact.

Use a clean checkout without your private `.env`. Default conftest supplies test
model values and disables mandatory runtime configuration checks. Database tests
create in-memory SQLite state. No full hardware experiment or fine-tuning run is
performed by the offline suite.
