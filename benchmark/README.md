# IVI Natural-Language Task Benchmark

`ivi_tasks_v2.jsonl` is the canonical machine-readable catalog for the 40
benchmark tasks. `ivi_tasks_v2.csv` contains the same rows for Excel, R and
Python analysis. This is the only task catalog distributed in this artifact.

Run `python benchmark/check.py` from the repository root to validate the catalog.

## Stable fields

- `task_id`: immutable identifier (`T01`–`T40`), used to join RQ1 and RQ2 runs.
- `scenario`: the primary IVI subsystem controlled or verified by the task.
- `task_type`: `atomic`, `sequential`, `conditional`, or `cross_app`; it is
  `null` for T36–T40 because the parking scenario is excluded from regular
  task-type comparisons.
- `instruction`: the exact natural-language instruction issued to every method.
- `initial_page_label`: source workbook label when one was explicitly supplied.
- `initial_page_status`: `specified` or `unspecified`; blanks are not guessed.
- `source_row`: 1-based row in the original benchmark workbook.
- `initial_state`: the state at task start; use `任意` when it is deliberately
  not fixed.
- `state_policy`: the state check and no-op rule after navigation; it is not
  part of `initial_state`.

## Reference counts

- `min_page_transitions`: manually confirmed minimum page transitions.
- `min_clicks`: manually confirmed minimum total physical clicks, including
  navigation and page-local clicks.

Counts depend on the specified initial page and state and must respect the
required subtask order. Exclude experimental reset, screen capture, reasoning,
and completion signals. Page-local state changes are not page transitions.
A shortest UOG path is not automatically the true minimum; shortcuts require
manual review. Unconfirmed counts are `null` in JSONL and empty in CSV, not zero.
Reference counts are currently confirmed for the selected sequential and
cross-app tasks: T07--T11, T18--T27, and T33--T35. Their initial states are
fixed whenever a required page-local state change contributes to the minimum
click count. T10 requires three page transitions and three clicks; reaching
the window-control page is sufficient, and no window-state operation is part
of the task.

## Execution setup

All 40 tasks have been reviewed interactively. Their initial pages are
specified. The physical setups for T39 and T40 are deliberately labeled as
pending because the operator will fix and record the two parking positions at
experiment time.

The AI test page can leave `task_id` blank and let the backend match the exact
normalized instruction. If an explicit `T01`–`T40` is entered, the backend
checks that it agrees with the frozen instruction before starting the run.
The instruction `自动泊入` is shared by T39 and T40; these two tasks therefore
require an explicit task ID to distinguish their physical initial conditions.

## Expected distribution

| Scenario | Atomic | Sequential | Conditional | Cross-App | Unclassified | Total |
|---|---:|---:|---:|---:|---:|---:|
| 座舱环境与个性化 | 4 | 3 | 2 | 2 | 0 | 11 |
| 车辆状态与系统设置 | 4 | 7 | 2 | 3 | 0 | 16 |
| 信息娱乐与互联 | 3 | 1 | 2 | 2 | 0 | 8 |
| 辅助泊车 | 0 | 0 | 0 | 0 | 5 | 5 |
| Total | 11 | 11 | 6 | 7 | 5 | 40 |

## Parking scenario

T36–T38 cover left, right and forward automatic park-out. T39 and T40 use the
same natural-language instruction (`自动泊入`) from two different physical
starting positions. All five tasks start from `AppList1`. A run is successful
only when the requested parking operation completes and the operator confirms
the vehicle's final physical state. The two park-in setup positions must be
fixed and documented before their formal repetitions begin.
