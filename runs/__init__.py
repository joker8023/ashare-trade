"""Auto-discovery registry for independent production strategies under runs/."""
from __future__ import annotations

import importlib.util
import sys
import threading
from pathlib import Path
from typing import Any

RUNS_DIR = Path(__file__).resolve().parent
_MOD_LOCK = threading.RLock()
_MOD_CACHE: dict[Path, tuple[float, Any]] = {}


def _load_module(path: Path) -> Any:
    mtime = path.stat().st_mtime
    with _MOD_LOCK:
        cached = _MOD_CACHE.get(path)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        mod_name = f"runs.{path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot load strategy module: {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        _MOD_CACHE[path] = (mtime, mod)
        return mod


def discover_strategies() -> dict[str, Any]:
    strategies: dict[str, Any] = {}
    for path in sorted(RUNS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod = _load_module(path)
        meta = getattr(mod, "STRATEGY_META", None)
        run_fn = getattr(mod, "run_strategy", None)
        if isinstance(meta, dict) and callable(run_fn):
            sid = str(meta.get("id") or path.stem)
            strategies[sid] = mod
    return strategies


def list_strategies() -> list[dict[str, Any]]:
    mods = discover_strategies()
    return [dict(mod.STRATEGY_META) for mod in mods.values()]


def get_strategy(strategy_id: str) -> Any:
    mods = discover_strategies()
    if strategy_id not in mods:
        raise KeyError(f"Strategy not found in runs/: {strategy_id}")
    return mods[strategy_id]
