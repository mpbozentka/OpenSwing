"""OpenSwing package entry point."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


def main() -> int:
    serve_path = Path(__file__).resolve().parents[2] / "serve.py"
    if not serve_path.is_file():
        raise FileNotFoundError(f"Could not find serve.py at {serve_path}")
    spec = spec_from_file_location("openswing_serve", serve_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load serve.py from {serve_path}")
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main()
