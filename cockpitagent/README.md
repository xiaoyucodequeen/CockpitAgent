# CockpitAgent implementation

This directory groups the components of our system. Run installation and the
benchmark checker from the repository root; the root README gives the commands.

| Component | Purpose |
|---|---|
| `backend/` | UOG, page-state estimation, task control, model integration, API, database schema and timing. |
| `frontend/` | Browser interface for configuration, task execution and run confirmation. |
| `agent.py` | Camera/robot-side process that exchanges frames and actions with the backend. |
| `hardware/` | Robot API, calibration procedure and screen-region extraction. |
| `simulate/` | Optional screenshot-based model/control inspection, without physical task execution. |
| `training/` | Existing training recipes and grounding prompts, without datasets or weights. |

The original backend and frontend internals remain together to preserve their
imports and runtime behavior. Supporting platform features such as teaching and
pressure testing are retained. Resource examples and preparation instructions
are in [the documentation](../docs/resources.md), not experimental datasets.

The shared `.env` belongs in the repository root, alongside `.env.example`.
Actual IVI resources, calibrated hardware and suitable model services are still
required for physical runs; reorganizing source files does not supply them.
