"""Tests for strategy isolation in runs/ and parity with original SPLIT_2TS10_2LV_TP."""
from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from core.data_loader import DEFAULT_LOADER, ROOT
from runs import get_strategy, list_strategies
from runs.ts10_lv_tp import COMMON_START, _prepare_context, simulate_ts10_lv_tp


def _slice_stats(ser: pd.Series, start: str, end: str) -> tuple[float, float]:
    x = ser[(ser.index >= pd.Timestamp(start)) & (ser.index <= pd.Timestamp(end))]
    eq = (1.0 + x).cumprod()
    yrs = len(x) / 252.0
    ann = float(eq.iloc[-1] ** (1.0 / yrs) - 1.0)
    mdd = float((eq / eq.cummax() - 1.0).min())
    return ann, mdd


class TestStrategyIsolationAndParity(unittest.TestCase):
    def test_only_ts10_lv_tp_in_runs(self) -> None:
        strategies = list_strategies()
        ids = [s["id"] for s in strategies]
        self.assertEqual(ids, ["ts10_lv_tp"])

    def test_strategy_module_cached_across_calls(self) -> None:
        m1 = get_strategy("ts10_lv_tp")
        m2 = get_strategy("ts10_lv_tp")
        self.assertIs(m1, m2)

    def test_runs_strategies_have_zero_cross_or_archive_imports(self) -> None:
        runs_dir = ROOT / "runs"
        strategy_files = [p for p in runs_dir.glob("*.py") if not p.name.startswith("_")]
        self.assertEqual([p.name for p in strategy_files], ["ts10_lv_tp.py"])
        other_stems = {p.stem for p in strategy_files}

        for path in strategy_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("archive"), f"{path} imports archive: {alias.name}")
                        self.assertFalse(alias.name.startswith("runs."), f"{path} imports runs.*: {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith("archive"), f"{path} imports archive: {node.module}")
                    if node.module.startswith("runs."):
                        target = node.module.split(".", 1)[1]
                        self.assertNotIn(target, other_stems - {path.stem})

    def test_parity_with_split_2ts10_2lv_tp_benchmark(self) -> None:
        ref_path = ROOT / "archive" / "results" / "v4_split_audit_20261209.json"
        if not ref_path.exists():
            self.skipTest("Reference audit json not present")

        md = DEFAULT_LOADER.load()
        ctx = _prepare_context(md)

        full_anns, full_mdds, oos_anns, oos_mdds, trs = [], [], [], [], []
        for off in range(5):
            res = simulate_ts10_lv_tp(
                ctx,
                start_date=COMMON_START,
                end_date="2026-12-09",
                init_cash=50000.0,
                slip=0.002,
                check_offset=off,
            )
            rs = res["_ret_series"]
            fa, fm = _slice_stats(rs, COMMON_START, "2026-12-09")
            oa, om = _slice_stats(rs, "2023-07-01", "2026-12-09")
            full_anns.append(fa)
            full_mdds.append(fm)
            oos_anns.append(oa)
            oos_mdds.append(om)
            trs.append(res["summary"]["trades_yr"])

        ref_data = json.loads(ref_path.read_text(encoding="utf-8"))
        ref = next(r for r in ref_data["results"] if r["name"] == "SPLIT_2TS10_2LV_TP")

        self.assertAlmostEqual(float(np.median(full_anns)), ref["full"]["ann"], places=4)
        self.assertAlmostEqual(float(np.median(full_mdds)), ref["full"]["mdd"], places=4)
        self.assertAlmostEqual(float(np.median(oos_anns)), ref["oos_2307"]["ann"], places=4)
        self.assertAlmostEqual(float(np.median(oos_mdds)), ref["oos_2307"]["mdd"], places=4)
        self.assertAlmostEqual(float(np.median(trs)), ref["trades_yr"], delta=0.2)


if __name__ == "__main__":
    unittest.main()
