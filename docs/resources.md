# Preparing local resources

No vehicle reference images, experimental UOG export, parking crops, or original
context annotations are included. Use a device identifier of your choosing to
separate local graph resources. The ORM definitions in `cockpitagent/backend/database/models/`
are the storage contract.

## UOG

Capture screenshots with your own camera/IVI setup and prepare a manifest for the
existing manual builder. `pages` describe your pages and image paths; `transitions`
describe observable click edges. Inspect the builder's CLI and implementation:

```powershell
python cockpitagent/backend/scripts/build_uog.py --help
```

This builder requires your configured database and model service. Do not pass
clear/delete flags to a database containing data you intend to retain. The
framework does not manufacture page identities or transitions for missing input.
Page-feature matching additionally requires the local reference screenshots.

Legacy context can be supplied through `CONTEXT_FILE` (JSON), `CONTEXT_TEXT_FILE`
(semantic Markdown), and `ELEMENTS_TEXT_FILE` (text). These files are optional
only for code paths that do not use the legacy context fallback. Examples in
`docs/examples/` are schematic and must not be used as a real vehicle graph.

## Parking

Set `PARKING_ASSET_DIR` to your validated resource directory. It must contain
`manifest.json` with `regions` and `thresholds`, plus `templates/` image crops.
`ParkingVision._load_templates` defines the required template filenames. The
original manifest contains vehicle-specific image labels, regions and thresholds
and is deliberately not supplied. `docs/examples/parking_manifest.example.json`
shows the expected structure using artificial values, not validated detector settings.

`cockpitagent/backend/scripts/UOG_manual/parking_assets/build_templates.py` preserves the existing
crop-generation procedure. Place your own manifest there for this script, with a
`source_directory`, labelled `images`, and normalized `regions`; inspect its jobs
for required source labels and region keys. After generation, supply the full
template bank required by the detector, including the newer variant filenames.
All templates and thresholds must be validated on your own setup. Copying the
example manifest alone cannot enable assisted parking.

T39/T40 share an instruction and require explicit task IDs. Their physical
starting positions are pending in the supplied catalog. Fix and document them
before carrying out formal repeated runs.

## AppAgent and logs

AppAgent's task execution uses locally generated per-element documentation.
The adaptation README describes native physical exploration and optional UOG
replay. Replay also needs a local initial-page map: create
`cockpitagent/backend/config/appagent_uog_replay_initial_pages_v1.json` using the structure of the adjacent `.example.json` file and the loader
in `cockpitagent/backend/managers/appagent_uog_replay.py`; the original mapping is not provided.

Timing logs are generated at runtime according to `docs/timing.md`.
Their generation is provided; original measurements and numerical results are not.
