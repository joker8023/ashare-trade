"""End-to-end tests for HTTP API endpoints and actual price override recalculation."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

import core.overrides as ov_mod
from core.server import create_server


class TestServerAndOverrides(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_dir = ov_mod.OVERRIDES_DIR
        ov_mod.OVERRIDES_DIR = Path(self._tmp_dir.name)
        self.server = create_server(host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        ov_mod.OVERRIDES_DIR = self._orig_dir
        self._tmp_dir.cleanup()

    def _req(self, path: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_frontend_html_served(self) -> None:
        url = f"http://127.0.0.1:{self.port}/"
        with urllib.request.urlopen(url, timeout=10) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("AShare-Trade", html)

    def test_run_strategy_and_overrides_recalc(self) -> None:
        st, s_data = self._req("/api/strategies")
        self.assertEqual(st, 200)
        self.assertEqual([s["id"] for s in s_data["strategies"]], ["ts10_lv_tp"])

        st, run_data = self._req(
            "/api/strategies/ts10_lv_tp/run",
            method="POST",
            payload={"start_date": "2026-09-01", "capital": 50000, "slip": 0.002, "check_offset": 0},
        )
        self.assertEqual(st, 200)
        res = run_data["result"]
        self.assertGreater(len(res["rebalance_dates"]), 0)
        self.assertGreater(len(res["trades"]), 0)
        self.assertIn("actual_summary", res)
        self.assertIn("next_day_plan", res)
        self.assertIn("next_trade_date_est", res["next_day_plan"])

        # Configure actual buy/sell price override on the first trade
        t0 = res["trades"][0]
        tid = t0["trade_id"]
        buy_px = 10.00
        sell_px = 12.00
        shares = 1000
        st, ov_res = self._req(
            "/api/overrides/ts10_lv_tp",
            method="POST",
            payload={
                "overrides": {
                    tid: {
                        "actual_buy_px": buy_px,
                        "actual_sell_px": sell_px,
                        "actual_shares": shares,
                    }
                }
            },
        )
        self.assertEqual(st, 200)
        self.assertIn(tid, ov_res["overrides"])

        # Re-run and verify exact recalculated P&L
        _, rerun = self._req(
            "/api/strategies/ts10_lv_tp/run",
            method="POST",
            payload={"start_date": "2026-09-01", "capital": 50000, "slip": 0.002, "check_offset": 0},
        )
        updated_t0 = next(t for t in rerun["result"]["trades"] if t["trade_id"] == tid)
        # buy_val=10000 (fee=max(5, 2.5)=5), sell_val=12000 (fee=max(5, 3)+6=11) -> net_pnl = 2000 - 16 = 1984
        self.assertEqual(updated_t0["actual_net_pnl"], 1984.0)
        self.assertAlmostEqual(updated_t0["actual_net_ret"], 1984.0 / 10005.0, places=5)
        self.assertEqual(rerun["result"]["actual_summary"]["override_count"], 1)

        # Delete overrides
        st, del_res = self._req("/api/overrides/ts10_lv_tp", method="DELETE")
        self.assertEqual(st, 200)
        self.assertEqual(del_res["overrides"], {})


if __name__ == "__main__":
    unittest.main()
