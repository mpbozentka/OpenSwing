# OpenSwing

Sandbox for 26-keypoint RTMPose golf swing tracking, 3D avatar playback, and biomechanics comparison.

## Rules

- Measuring and tracking code under `lab/` and `src/` must never read `answer_key/` (published GEARS reference values used only for independent evaluation).
- Keep video clips (`clips/`), tracking outputs (`out/`), `.venv/`, model binaries (`*.onnx`), and `.env*` files out of git.
- Run Python scripts with `uv run python ...` using the local Python 3.12 environment (`pyproject.toml` / `uv.lock`).
