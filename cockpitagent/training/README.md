# Existing UI-TARS-2B training recipes

These YAML files are existing LlamaFactory supervised LoRA recipes for the
`ByteDance-Seed/UI-TARS-2B-SFT` base model. Their provenance is the development
training bundle; their correspondence to the final paper checkpoint has not been
verified. They are not a distributed fine-tuned model or a complete reproduction.

- `smoke.yaml`: a short pipeline trial, not a final training result.
- `train_b.yaml`: human bounding-box centers as click targets.
- `train_c.yaml`: 7B teacher click coordinates checked against human boxes.
- `train_d.yaml`: the C recipe with additional teacher pseudo-labelled examples.

The retained recipes specify LoRA targets/rank, learning rate, seed, batching and
output paths. The grounding prompt requires an action-only normalized click.
Original samples, image files, split manifests, model weights and results are
excluded. The exact training-framework version and final checkpoint are not
established by these files. Use a separate GPU environment compatible with your
chosen LlamaFactory release; the application's Python environment is not a
verified training environment.

Run the training tool from this directory so `data`, `images` and `saves` resolve
locally. Register your own datasets with LlamaFactory using the names referenced
in the YAML (`uitars_smoke`, `uitars_b_train`, `uitars_b_val`, `uitars_c_train`,
`uitars_c_val`, `uitars_d_train`). `examples/` illustrates registration and sample
format with one artificial record; it does not provide any of these training sets.
Supply local images, validate splits yourself and obtain the base model under its
own terms before invoking your installed training framework.
