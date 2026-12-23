# CockpitAgent: Efficient Non-Invasive Integration Testing for Smart Cockpits

[Introduction](#introduction) | [Demo](#demo) | [Quick Start](#quick-start)

## Introduction

CockpitAgent is a non-invasive task-execution framework for smart-cockpit
integration testing. It combines reusable cross-page navigation knowledge with
explicit task-progress control to carry out cockpit operations in the required
order, using operation-specific feedback to guide execution.

CockpitAgent consists of three modules:

- **UOG Construction** builds a UI Operation Graph(UOG) from observed pages and
  confirmed transitions, making cross-page navigation knowledge reusable across tasks.
- **Task Planning** resolves task requirements into ordered operation steps and
  finds routes to their target pages over the UOG.
- **Task Execution** uses a Task Controller to maintain progress, verify navigation
  outcomes, and coordinate page-local operations and supported continuing procedures.

The [40-task benchmark](benchmark/README.md) covers cockpit environment,
vehicle and system settings, infotainment and connectivity, and assisted
parking. Download the task definitions as [CSV](benchmark/ivi_tasks_v2.csv)
or [JSONL](benchmark/ivi_tasks_v2.jsonl).

```text
cockpitagent/    CockpitAgent implementation and training configurations
baselines/      Physical AppAgent adaptation and pinned upstream source
benchmark/      Task definitions and catalog checker
docs/           Configuration, hardware, resource and evaluation guides
```

## Demo

**Task:** Go to the Charging and Discharging Management
page, enable WLTC, select Scheduled Charging, and then
open the Energy Consumption Statistics page.

The demonstration is divided into four clips.
Watch them in order on the
[demo release page](https://anonymous.4open.science/r/CockpitAgent-634E/releases/tag/demo-v1).

## Quick Start

The commands below use **PowerShell** and start from the repository root.
The recorded development setup uses **Python 3.13** and **Node.js 22** with npm.
Physical execution also requires PostgreSQL, model services, a camera and compatible
robot, and access to the target cockpit. See [hardware preparation](docs/hardware.md).

### Step 1. Install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r cockpitagent/backend/requirements-dev.txt

Push-Location cockpitagent/frontend
npm ci
Pop-Location
```

Before configuring private services, you can check the task catalog and run the
default synthetic/mock tests without hardware or model calls:

```powershell
python benchmark/check.py
python -m pytest -q
```

Use a checkout without a private `.env` for these tests.
[Test selection](docs/testing.md) explains their coverage and external prerequisites.

### Step 2. Configure the database and models

```powershell
Copy-Item .env.example .env
```

Create a PostgreSQL database for this installation and edit the root `.env`:

| Variables | Configuration |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string. |
| `MODEL_BASE_URL`, `MODEL_ID`, `MODEL_API_KEY` | General-purpose VLM service used by the Doubao execution strategy. |
| `DISTILLED_C_UITARS_BASE_URL`, `DISTILLED_C_UITARS_MODEL_ID`, `DISTILLED_C_UITARS_API_KEY` | Distilled 2B navigation-grounding service. |
| `ROBOT_IP`, `ROBOT_PORT` | Robot controller connection. |
| `WEBSOCKET_URL`, `VITE_BACKEND_*` | Control Agent and browser connections to the backend. |

The manuscript configuration combines Doubao Seed 1.6 Vision
(`doubao-seed-1-6-vision-250815`) with a distilled UI-TARS-2B navigation model.
The corresponding frontend strategy is `doubao-distilled-2b` under **Full (`B4`)**.

For this strategy, use `ENV=prod` with a Responses-compatible model service and
configure the grounding endpoint through `DISTILLED_C_UITARS_*`. The default
local connections use HTTP/WS, backend port **8081** and frontend port **5173**.
See [configuration](docs/configuration.md) for environment settings and optional TLS.

### Step 3. Prepare the UOG and local resources

Build/import a UOG for the target cockpit and supply the page reference images
used for page identification. The graph records confirmed cross-page transitions;
page-local settings and continuing vehicle procedures are handled during execution.
Follow [resource preparation](docs/resources.md) for graph construction and input formats.

Calibrate the camera/robot setup following [hardware preparation](docs/hardware.md).
The controller requires measured `camera_intrinsics.json`, `image2tool.json` and
`POI.json` in `cockpitagent/hardware/`. The included `*.example.json` files and
[resource examples](docs/examples/) illustrate formats using artificial values.

Assisted parking additionally requires a validated manifest and template bank,
configured through `PARKING_ASSET_DIR`. The distributed task catalog still marks
the initial positions for T39/T40 as pending; these conditions must be specified
before repeated parking-in runs.

### Step 4. Start the system

Open three terminals at the repository root.

**Terminal 1: backend**

```powershell
.\.venv\Scripts\Activate.ps1
cd cockpitagent/backend
python main.py
```

**Terminal 2: camera/robot Agent**

```powershell
.\.venv\Scripts\Activate.ps1
python cockpitagent/agent.py
```

**Terminal 3: frontend**

```powershell
cd cockpitagent/frontend
npm run dev
```

Open **http://localhost:5173** to access the AI Test interface.

### Step 5. Execute a benchmark task

1. Select a task from the [catalog](benchmark/ivi_tasks_v2.csv) and prepare its
   specified initial page and state.
2. Select **Our System / Full (`B4`)** with the **`doubao-distilled-2b`** strategy.
3. Enter the task ID and the exact task instruction, then start execution.
   T39/T40 require explicit IDs because they share the same instruction.
4. Assess completion against the required operation order, observable final
   state and autonomous termination. For parking, also confirm the final vehicle
   outcome. Controller termination or actuator acknowledgment alone is not the
   task-success oracle.
5. Accept the run-save confirmation to record timing outputs.

Timing records are written to `outputs/experiment_runs/`; their formats are
explained in [timing output](docs/timing.md).

For comparisons, **LLM-only (`B1`)** is the manuscript's Direct VLM (Doubao)
method. **`B-AppAgent`** selects the physically adapted AppAgent using the same
Doubao model; it requires locally generated exploration documentation. See
[AppAgent adaptation](baselines/appagent/README_ADAPTATION.md).

Additional usage: [system components](cockpitagent/README.md),
[training configurations](cockpitagent/training/README.md), and
[optional screenshot inspection](cockpitagent/simulate/README.md).

---

**Available materials.** This repository contains implementation code, the 40-task
benchmark, timing instrumentation, and example training configurations. Experimental
screenshots, vehicle-specific UOG/page resources, calibration measurements, parking
templates, training/validation/test datasets, fine-tuned weights and original experiment logs are
not included. The reported numerical results require the original experimental
resources and cannot be reproduced directly from this repository alone. The
training guide records the scope and provenance of the supplied recipes.

**Data Availability Statement (submission template).** Replace the placeholder
with the verified anonymous artifact URL:

> The source code, benchmark task specifications, and evaluation instrumentation
> are available for anonymous review at [ANONYMOUS URL]. The underlying experimental
> and training datasets and fine-tuned model weights are not included in the repository.

**Acknowledgments and licensing.** The adapted baseline builds on
[AppAgent](https://github.com/TencentQQGYLab/AppAgent). Its upstream MIT license
and version record are retained. See [third-party notices](THIRD_PARTY_NOTICES.md).
No project-wide license has been assigned to the original CockpitAgent code in
this review artifact.
