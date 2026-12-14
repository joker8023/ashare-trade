"""Unit tests for incremental daily data updater and QFQ ex-dividend rescaling."""
from __future__ import annotations

import unittest
from datetime import date, datetime

import numpy as np
import pandas as pd

from core.data_updater import (
    CST_TZ,
    apply_daily_updates_to_pivots,
    parse_tencent_quote_lines,
    target_closed_date,
)


class TestDataUpdater(unittest.TestCase):
    def test_target_closed_date_cutoff(self) -> None:
        before_close = datetime(2026, 12, 14, 14, 50, tzinfo=CST_TZ)
        after_close = datetime(2026, 12, 14, 15, 20, tzinfo=CST_TZ)
        self.assertEqual(target_closed_date(before_close), date(2026, 12, 13))
        self.assertEqual(target_closed_date(after_close), date(2026, 12, 14))

    def test_ex_dividend_qfq_continuity_and_cleaning(self) -> None:
        dates = pd.to_datetime(["2026-12-08", "2026-12-09"])
        codes = pd.Index(["000001", "000002", "000003"])
        base_close = pd.DataFrame(
            [[10.0, 20.0, 5.0], [11.0, 20.0, 5.0]],
            index=dates,
            columns=codes,
            dtype=np.float32,
        )
        piv = {
            "open": base_close.copy(),
            "high": base_close.copy(),
            "low": base_close.copy(),
            "close": base_close.copy(),
            "raw_close": base_close.copy(),
            "volume": pd.DataFrame(1e5, index=dates, columns=codes, dtype=np.float32),
            "amount": pd.DataFrame(1e6, index=dates, columns=codes, dtype=np.float32),
            "outstanding_share": pd.DataFrame(1e8, index=dates, columns=codes, dtype=np.float32),
        }

        # 000001: 10-for-10 split/ex-div (raw prev 11.0 -> pre_close 5.5, day close 6.05 => +10% real return)
        # 000002: normal day (pre_close 20.0, close 21.0)
        # 000003: dirty price < 0.30 (should be NaN in close)
        df_1210 = pd.DataFrame(
            [
                {"ts_code": "000001.SZ", "open": 5.8, "high": 6.1, "low": 5.7, "close": 6.05, "pre_close": 5.5, "vol": 1000, "amount": 600},
                {"ts_code": "000002.SZ", "open": 20.1, "high": 21.2, "low": 20.0, "close": 21.0, "pre_close": 20.0, "vol": 2000, "amount": 4000},
                {"ts_code": "000003.SZ", "open": 0.2, "high": 0.2, "low": 0.2, "close": 0.2, "pre_close": 5.0, "vol": 100, "amount": 2},
            ]
        )
        shares_1210 = pd.Series({"000001": 2e8})

        new_piv, added = apply_daily_updates_to_pivots(
            piv,
            {"20261210": df_1210},
            {"20261210": shares_1210},
        )
        self.assertEqual(added, ["2026-12-10"])
        self.assertEqual(str(new_piv["close"].index.max().date()), "2026-12-10")

        # 000001 QFQ history rescaled by 5.5/11.0 = 0.5, preserving 12-08->12-09 return (+10%) and 12-09->12-10 return (+10%)
        s1 = new_piv["close"]["000001"]
        self.assertAlmostEqual(float(s1.iloc[0]), 5.0, places=4)
        self.assertAlmostEqual(float(s1.iloc[1]), 5.5, places=4)
        self.assertAlmostEqual(float(s1.iloc[2]), 6.05, places=4)
        self.assertAlmostEqual(float(new_piv["raw_close"]["000001"].iloc[2]), 6.05, places=4)
        self.assertAlmostEqual(float(new_piv["mktcap"]["000001"].iloc[2]), 6.05 * 2e8, delta=1e3)

        # 000002 ffilled outstanding_share -> 1e8 * 21.0
        self.assertAlmostEqual(float(new_piv["mktcap"]["000002"].iloc[2]), 21.0 * 1e8, delta=1e3)

        # 000003 dirty price cleaned to NaN
        self.assertTrue(np.isnan(new_piv["close"]["000003"].iloc[2]))

    def test_parse_tencent_quote_lines_filters_stale_dates(self) -> None:
        sample = (
            'v_sh600796="1~钱江生化~600796~4.49~4.47~4.48~33113~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0'
            '~20261214153748~0.02~0.45~4.53~4.45~4.49/33113/14844197~33113~1484~1.06";\n'
            'v_sz000001="1~平安银行~000001~10.50~10.50~10.50~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0'
            '~20261211150000~0.00~0.00~10.50~10.50~10.50/0/0~0~0~0";\n'
        )
        rows = parse_tencent_quote_lines(sample, "20261214")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["code"], "600796")
        self.assertEqual(r["close"], 4.49)
        self.assertEqual(r["pre_close"], 4.47)
        self.assertEqual(r["open"], 4.48)
        self.assertEqual(r["high"], 4.53)
        self.assertEqual(r["low"], 4.45)
        self.assertEqual(r["vol"], 33113.0)
        self.assertAlmostEqual(r["amount"], 14844.197, places=3)


if __name__ == "__main__":
    unittest.main()
