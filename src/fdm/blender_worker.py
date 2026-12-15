"""Compatibility entry point for the relocated Blender worker."""
from pathlib import Path
from runpy import run_path
run_path(str(Path(__file__).parent / "adapters" / "blender" / "worker.py"), run_name="__main__")
