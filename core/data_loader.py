"""Shared read-only market data loader with mtime-based hot reload."""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


@dataclass
class MarketData:
    """Immutable-style container for market pivot tables and stock metadata."""

    piv: dict[str, Any]
    dates: pd.DatetimeIndex
    cols: pd.Index
    names: dict[str, str]
    asof: str
    mtime: float
    piv_path: Path


class DataLoader:
    """Thread-safe singleton-style market data loader with automatic mtime reload."""

    def __init__(self, piv_name: str | None = None) -> None:
        self._lock = threading.RLock()
        self._piv_name = piv_name or os.getenv("ASHARE_PIVOTS", "pivots_2020_clean.pkl")
        self._cache: MarketData | None = None

    @property
    def piv_path(self) -> Path:
        return DATA_DIR / self._piv_name

    def _load_names(self) -> dict[str, str]:
        uni_path = DATA_DIR / "universe_2020.pkl"
        if not uni_path.exists():
            return {}
        try:
            uni = pd.read_pickle(uni_path)
            if isinstance(uni, pd.DataFrame) and {"code", "name"}.issubset(uni.columns):
                return {
                    str(code).zfill(6): str(name).strip()
                    for code, name in zip(uni["code"], uni["name"])
                }
        except Exception:
            pass
        return {}

    def load(self, force_reload: bool = False) -> MarketData:
        with self._lock:
            p = self.piv_path
            if not p.exists():
                raise FileNotFoundError(f"Market pivot data not found: {p}")
            mtime = p.stat().st_mtime
            if not force_reload and self._cache is not None and self._cache.mtime == mtime:
                return self._cache

            piv = pd.read_pickle(p)
            close = piv["close"]
            dates = pd.DatetimeIndex(close.index)
            cols = pd.Index(close.columns)
            names = self._load_names()
            asof = str(dates.max().date()) if len(dates) else ""
            self._cache = MarketData(
                piv=piv,
                dates=dates,
                cols=cols,
                names=names,
                asof=asof,
                mtime=mtime,
                piv_path=p,
            )
            return self._cache

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    def summary(self) -> dict[str, Any]:
        md = self.load()
        return {
            "piv_file": md.piv_path.name,
            "start_date": str(md.dates.min().date()) if len(md.dates) else None,
            "asof": md.asof,
            "n_days": int(len(md.dates)),
            "n_stocks": int(len(md.cols)),
        }


DEFAULT_LOADER = DataLoader()
