# Optional screenshot inspection

This tool runs model and controller logic against a supplied screenshot. It can
visualize actions and save inspection output. It is not an IVI emulator and does
not verify physical task completion.

From the repository root, after configuring model services:

```powershell
cd cockpitagent
python -m simulate.cli single --help
```

Supply your own permitted screenshot. UOG/PSE modes additionally need your own
page graph and reference images. The configured output directory defaults to
`outputs/simulate/` at the repository root and is ignored by Git.
