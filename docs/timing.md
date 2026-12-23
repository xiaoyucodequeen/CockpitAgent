# RQ2 module timing output

Formal runs write three append-only JSONL files under `outputs/experiment_runs/`
at the repository root (or the configured `RQ2_TIMING_DIR`):

- `runs.jsonl`: one terminal record per method/task/repetition run.
- `steps.jsonl`: one record per control-loop iteration, including action,
  page, Done/error state, and per-module totals for that iteration.
- `module_spans.jsonl`: one record per individual module invocation.

`module_spans.jsonl` is the canonical timing source. `runs.jsonl` and
`steps.jsonl` are materialized summaries for analysis convenience.

Task timing is finalized in memory first.  The three JSONL files are appended
only after the operator accepts the frontend confirmation shown at task end.
Choosing not to save discards the in-memory candidate and leaves all three
files unchanged.

Every duration is measured with a monotonic clock. Wall-clock timestamps are
also retained for cross-log alignment. Inclusive parent calls such as
`model_predict` may contain child calls such as `worker_api_call`; use
`parent_span_id`/`parent_module` and do not sum parent and child durations.

Runtime JSONL files are intentionally ignored by Git. This README only defines
the schema contract.

## Join keys and counters

- Join all three files with `run_id`; join a step with
  (`run_id`, `step_number`).
- Join RQ1 results and the frozen task catalog with `task_id`.
- `step_count`, `physical_action_count`, `model_call_count`,
  `pse_call_count`, and `replan_count` are separate counters; a PSE-only
  observation is a step but not a physical action.
- `repeat_index` identifies repeated runs of the same method/task pair.

## Full and LLM-only modules

The UI-TARS execution loop exports modules including `frame_get`,
`screen_health_check`, `frame_resize`, `pse_estimate`, `target_resolve`,
`navigator_init`, `navigator_find_paths`, `uog_controller`,
`local_context_build`, `model_predict`, `worker_build_messages`,
`worker_api_call`, `worker_parse_response`, `safety_gate`,
`action_postprocess`, `physical_action`, `screen_wait`, `action_verifier`,
`save_and_notify`, and `task_finish`. Disabled modules simply have no span.

## AppAgent modules

The task baseline exports `frame_decode_roi`, `element_detection`,
`element_detection_api`, `image_annotation`, `document_lookup`,
`prompt_build`, `action_model_predict`, `action_model_api`, `action_parse`,
`coordinate_mapping`, `physical_action`, `post_action_stability_wait`,
`save_round_artifacts`, `save_action`, and `notify_progress`.

## Coverage check

`module_times_inclusive_ms` reports each module independently. For total-time
reconciliation, use `covered_top_level_ms` and `unaccounted_ms`; child spans
are excluded. `unaccounted_ms` is a diagnostic remainder, not a fabricated
"system overhead" stage.
