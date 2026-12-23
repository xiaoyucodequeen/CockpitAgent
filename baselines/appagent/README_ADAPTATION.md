# AppAgent physical IVI adaptation

`upstream/` is a frozen copy of TencentQQGYLab/AppAgent at the commit recorded
in `UPSTREAM_COMMIT` (`https://github.com/TencentQQGYLab/AppAgent`, MIT
license). Integration code must not edit files below `upstream/`.

The adapter keeps AppAgent's task-oriented exploration, numbered visual
grounding, before/after reflection decisions, useless-element tracking and
per-element documentation. It replaces only the Android boundary:

- ADB screenshot and uiautomator XML -> external camera ROI, visual widget
  detection and synthetic compatible XML.
- ADB actions -> the repository's physical robot execution backend.
- Fixed post-action sleep -> operation acknowledgement followed by a fresh,
  stable camera screenshot for reflection.

The supported physical action space is deliberately `tap` and `FINISH` only.
Text entry, long press and swipe are not exposed to the model. Empty legacy
documentation fields may be retained on disk solely for upstream format
compatibility.

## Repository and runtime locations

- Official frozen source: `baselines/appagent/upstream/`
- Physical adapter: `baselines/appagent/physical_adapter/`
- Backend integration: `cockpitagent/backend/managers/appagent_test_manager.py`
- Persistent exploration docs: `outputs/appagent/<device_id>/auto_docs/`
- UOG replay docs: `outputs/appagent/<device_id>/uog_replay_docs/`
- Per-session screenshots, XML and logs: `outputs/appagent_runs/<session_id>/`

The runtime output locations are intentionally ignored by Git. Task execution
reads the selected frozen document source; only an explicit native exploration
run writes `auto_docs`.

## Starting a run

Choose `B-AppAgent` in the AI Test page, then select one of:

- `exploration`: task-oriented autonomous exploration with before/after
  reflection and `tap` documentation generation.
- `atomic` (or any non-`exploration` task type): normal AppAgent task execution
  using frozen docs, numeric element grounding, and click-only grid fallback.

Equivalent API fields are:

```json
{
  "message": "打开车辆设置",
  "baseline": "B-AppAgent",
  "task_type": "exploration",
  "execution_mode": "physical",
  "device_id": "default"
}
```

Model and post-action frame behavior are configured through the
`APPAGENT_*` variables documented in `.env.example`. AppAgent never receives
UOG, PSE, local context, the project action verifier, text input, long press or
swipe. The ROI boundary check remains enabled as a hardware safety invariant.

`FINISH` means that AppAgent chose to stop. It is recorded as an agent stop and
must not be treated as benchmark ground-truth success without the shared
external outcome evaluator.

Each decision-round observation runs exactly one task-independent element-box
detection call, then AppAgent makes its normal decision on the numbered image.
The post-click reflection image is capture-only, matching upstream AppAgent;
element detection resumes at the next decision round. A visible `BACK` request
may run one necessary detection call to localize that affordance.
The detector replaces unavailable uiautomator XML: it receives no task
instruction and cannot choose an action. There is no parallel OCR/contour pass
and no hidden detector fallback; an empty or invalid element list fails the run
explicitly instead of risking an ungrounded physical click.

To reduce perception latency and truncated responses, its JSON contains only
`elements` with `name`, `type`, and normalized `bbox`. Page names and confidence
labels are omitted because runtime behavior does not use them. `type` remains
to preserve stable element IDs and compatibility with existing exploration docs.

`APPAGENT_PERCEPTION_THINKING=enabled` enables deep thinking only for the
AppAgent element detector. It does not change the AppAgent action model or the
project's main model pipeline.

## Offline UOG replay documentation

The replay builder preserves the same visual tagging, exploration and
reflection prompts while replacing physical I/O with read-only UOG screenshots
and unique click transitions:

```text
python cockpitagent/backend/scripts/build_appagent_uog_replay_docs.py --device-id default --tasks all --max-rounds 10
```

Use `--tasks T04,T12` for a partial rerun. Results and per-step traces are
written below `outputs/appagent/<device_id>/uog_replay_runs/`; offline
documents are kept separate in `uog_replay_docs/`. Missing or ambiguous replay
data stops only the current task and is never converted into a guessed click
effect.

For a page with no explicit `KnowledgePage.screenshot_path`, replay selects the
reference screenshot with the smallest database id. This deterministic choice
keeps repeated runs stable while preserving all other reference images.
