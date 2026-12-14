"""ILLIQ- 与 OC_ILLIQ 因子注册（只读复用 team/harness.py，不改原文件）。

(a) illiq_down_60（ILLIQ-）：仅下跌日计入的 Amihud。
    daily_down = |ret|/(amount/1e8) if ret<0 else 0；ret为NaN则保持NaN；60日均值。
    “上涨日权重0”即按60天除（含0），不是按下跌天数条件平均。只用<=t数据，无shift<0。
(b) oc_illiq_60：日内版，oc=|close-open|/open，daily=oc/(amount/1e8)，60日均值。
    只用当日open/close/amount，t日收盘可得，无前视。

用法：
    from illiq_factor_60 import register  # sys.path含 team/ 与 team/audit/out/
    register(H)  # H为 team/harness 模块
"""
from __future__ import annotations
import numpy as np

WINDOW = 60

def _pct_close(close):
    return close.pct_change(fill_method=None)

def f_illiq_down_60(b, window: int = 60):
    c = b.df["close"]
    ret = _pct_close(c)
    r = ret.abs()
    amt = b.df["amount"].replace(0, np.nan)
    daily = r / (amt / 1e8)
    # 上涨/平盘日权重0；ret为NaN（首行/长期停牌后首个有效点pct为NaN）保持NaN，不人为压低
    mask_down = ret.lt(0)
    daily = daily.where(mask_down, 0.0)
    daily = daily.where(ret.notna())
    return daily.rolling(window).mean()

def f_oc_illiq_60(b, window: int = 60):
    o = b.df["open"].replace(0, np.nan)
    c = b.df["close"]
    amt = b.df["amount"].replace(0, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        oc = (c - o).abs() / o
    daily = oc / (amt / 1e8)
    return daily.rolling(window).mean()

def register(H) -> list:
    added = []
    for name, fn in (("illiq_down_60", f_illiq_down_60), ("oc_illiq_60", f_oc_illiq_60)):
        H.FACTORS[name] = fn
        added.append(name)
    return added
