"""Incremental daily market data updater & post-close background scheduler."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

from core.data_loader import DATA_DIR, DEFAULT_LOADER, ROOT

STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(parents=True, exist_ok=True)
STATUS_FILE = STATE_DIR / "updater_status.json"
DAILY_CACHE_DIR = DATA_DIR / "_tushare_daily_cache"
DAILY_BASIC_DIR = DATA_DIR / "_tushare_daily_basic"

CST_TZ = timezone(timedelta(hours=8))
MIN_CLEAN_PRICE = 0.30
MAX_DAILY_RET = 0.25


def now_cst() -> datetime:
    return datetime.now(CST_TZ)


def read_tushare_token() -> str:
    env_tok = os.getenv("TUSHARE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    env_file = ROOT / ".env"
    if not env_file.exists():
        raise RuntimeError("Missing .env and TUSHARE_TOKEN environment variable")
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("TUSHARE_TOKEN="):
            tok = line.split("=", 1)[1].strip().strip('"').strip("'")
            if tok and tok != "your_token_here":
                return tok
    raise RuntimeError("Valid TUSHARE_TOKEN not found in .env")


def _load_status() -> dict[str, Any]:
    if STATUS_FILE.exists():
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "running": False,
        "last_attempt_at": None,
        "last_success_at": None,
        "last_result": None,
        "last_error": None,
        "added_dates": [],
        "next_run_at": None,
        "scheduler_enabled": False,
    }


def _save_status(status: dict[str, Any]) -> None:
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATUS_FILE)


def target_closed_date(ref_dt: datetime | None = None) -> date:
    """Return the latest date whose market close (15:15 CST) has passed."""
    dt_now = ref_dt or now_cst()
    if dt_now.hour > 15 or (dt_now.hour == 15 and dt_now.minute >= 15):
        return dt_now.date()
    return dt_now.date() - timedelta(days=1)


def apply_daily_updates_to_pivots(
    piv: dict[str, Any],
    daily_by_date: dict[str, pd.DataFrame],
    shares_by_date: dict[str, pd.Series] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """
    Append new trading days to pivots in chronological order while preserving
    strict front-adjusted (QFQ) continuity across ex-dividend dates.
    """
    if not daily_by_date:
        return piv, []

    shares_by_date = shares_by_date or {}
    sorted_ds = sorted(daily_by_date.keys())
    close_df = piv["close"]
    codes = list(close_df.columns)
    code_to_idx = {str(c): idx for idx, c in enumerate(codes)}
    last_existing_dt = pd.Timestamp(close_df.index.max())

    target_dates = [pd.Timestamp(ds) for ds in sorted_ds if pd.Timestamp(ds) > last_existing_dt]
    if not target_dates:
        return piv, []

    T_old = len(close_df.index)
    T_new = len(target_dates)
    N = len(codes)

    # Convert existing pivot matrices to float64 mutable arrays for exact QFQ rescaling
    price_keys = ("open", "high", "low", "close")
    hist_price = {k: piv[k].to_numpy(dtype=np.float64, copy=True) for k in price_keys}
    hist_raw = piv["raw_close"].to_numpy(dtype=np.float64, copy=True)
    hist_vol = piv["volume"].to_numpy(dtype=np.float64, copy=True)
    hist_amt = piv["amount"].to_numpy(dtype=np.float64, copy=True)
    hist_os = piv["outstanding_share"].to_numpy(dtype=np.float64, copy=True)

    # Track last valid raw_close and outstanding_share per stock
    last_raw = np.full(N, np.nan, dtype=np.float64)
    last_os = np.full(N, np.nan, dtype=np.float64)
    for j in range(N):
        vr = np.where(np.isfinite(hist_raw[:, j]) & (hist_raw[:, j] > 0))[0]
        if len(vr):
            last_raw[j] = hist_raw[vr[-1], j]
        vo = np.where(np.isfinite(hist_os[:, j]) & (hist_os[:, j] > 0))[0]
        if len(vo):
            last_os[j] = hist_os[vo[-1], j]

    tail_price = {k: np.full((T_new, N), np.nan, dtype=np.float64) for k in price_keys}
    tail_raw = np.full((T_new, N), np.nan, dtype=np.float64)
    tail_vol = np.full((T_new, N), np.nan, dtype=np.float64)
    tail_amt = np.full((T_new, N), np.nan, dtype=np.float64)
    tail_os = np.full((T_new, N), np.nan, dtype=np.float64)

    added_dates: list[str] = []
    for ti, ts_dt in enumerate(target_dates):
        ds = ts_dt.strftime("%Y%m%d")
        df = daily_by_date[ds].copy()
        if df.empty:
            continue
        if "code" not in df.columns and "ts_code" in df.columns:
            df["code"] = df["ts_code"].astype(str).str.split(".").str[0]
        df["code"] = df["code"].astype(str).str.zfill(6)
        df = df.drop_duplicates(subset=["code"], keep="last")

        sh_map = shares_by_date.get(ds)
        added_dates.append(str(ts_dt.date()))

        for row in df.itertuples(index=False):
            code = row.code
            j = code_to_idx.get(code)
            if j is None:
                continue

            rc = float(getattr(row, "close", np.nan))
            op = float(getattr(row, "open", np.nan))
            hi = float(getattr(row, "high", np.nan))
            lo = float(getattr(row, "low", np.nan))
            pre = float(getattr(row, "pre_close", np.nan))
            vol = float(getattr(row, "vol", getattr(row, "volume", np.nan)))
            amt = float(getattr(row, "amount", np.nan))

            if not np.isfinite(rc) or rc <= 0:
                continue

            # Ex-dividend QFQ rescaling on earlier rows (including already-added tail rows)
            lr = last_raw[j]
            if np.isfinite(lr) and lr > 0 and np.isfinite(pre) and pre > 0:
                adj_ratio = pre / lr
                if abs(adj_ratio - 1.0) > 1e-4:
                    for k in price_keys:
                        hist_price[k][:, j] *= adj_ratio
                        if ti > 0:
                            tail_price[k][:ti, j] *= adj_ratio

            # Daily cleaning rule matching clean_data.py
            prev_qfq = lr if not np.isfinite(pre) or pre <= 0 else pre
            daily_ret = (rc / prev_qfq - 1.0) if (np.isfinite(prev_qfq) and prev_qfq > 0) else 0.0
            is_dirty = (rc < MIN_CLEAN_PRICE) or (abs(daily_ret) > MAX_DAILY_RET)

            tail_raw[ti, j] = rc
            last_raw[j] = rc

            if sh_map is not None and code in sh_map.index and np.isfinite(sh_map[code]) and sh_map[code] > 0:
                os_val = float(sh_map[code])
                last_os[j] = os_val
            else:
                os_val = last_os[j]
            tail_os[ti, j] = os_val

            if not is_dirty:
                tail_price["open"][ti, j] = op if np.isfinite(op) and op > 0 else rc
                tail_price["high"][ti, j] = hi if np.isfinite(hi) and hi > 0 else rc
                tail_price["low"][ti, j] = lo if np.isfinite(lo) and lo > 0 else rc
                tail_price["close"][ti, j] = rc
                if np.isfinite(vol) and vol >= 0:
                    # Tushare daily 'vol' is in hands (100 shares); if already raw volume passed, caller matches Tushare units
                    tail_vol[ti, j] = vol * 100.0
                if np.isfinite(amt) and amt >= 0:
                    # Tushare daily 'amount' is in 1,000 RMB
                    tail_amt[ti, j] = amt * 1000.0

    if not added_dates:
        return piv, []

    valid_idx = [pd.Timestamp(d) for d in added_dates]
    keep_mask = [i for i, d in enumerate(target_dates) if str(d.date()) in set(added_dates)]
    new_index = close_df.index.append(pd.DatetimeIndex(valid_idx))

    out: dict[str, Any] = {}
    for k in price_keys:
        combined = np.vstack([hist_price[k], tail_price[k][keep_mask]])
        out[k] = pd.DataFrame(combined, index=new_index, columns=codes).astype(np.float32)

    out["raw_close"] = pd.DataFrame(
        np.vstack([hist_raw, tail_raw[keep_mask]]), index=new_index, columns=codes
    ).astype(np.float32)
    out["volume"] = pd.DataFrame(
        np.vstack([hist_vol, tail_vol[keep_mask]]), index=new_index, columns=codes
    ).astype(np.float32)
    out["amount"] = pd.DataFrame(
        np.vstack([hist_amt, tail_amt[keep_mask]]), index=new_index, columns=codes
    ).astype(np.float32)
    out["outstanding_share"] = pd.DataFrame(
        np.vstack([hist_os, tail_os[keep_mask]]), index=new_index, columns=codes
    ).astype(np.float32)

    mktcap = out["raw_close"].astype("float64") * out["outstanding_share"].astype("float64")
    out["mktcap"] = mktcap.where(mktcap > 0).astype(np.float32)

    shares_series = (
        out["mktcap"].iloc[-1].astype("float64") / out["close"].iloc[-1].astype("float64")
    ).replace([np.inf, -np.inf], np.nan).dropna()
    out["shares"] = shares_series.astype(np.float32)

    return out, added_dates


def _update_index_000852(pro: Any, start_ds: str, end_ds: str) -> None:
    idx_path = DATA_DIR / "index_000852.pkl"
    old_idx = pd.read_pickle(idx_path) if idx_path.exists() else pd.Series(dtype=float)

    new_s = None
    try:
        idx_df = pro.index_daily(ts_code="000852.SH", start_date=start_ds, end_date=end_ds)
        if idx_df is not None and len(idx_df) > 0:
            idx_df = idx_df.copy()
            idx_df["date"] = pd.to_datetime(idx_df["trade_date"], format="%Y%m%d")
            new_s = idx_df.sort_values("date").set_index("date")["close"].astype(float)
    except Exception:
        new_s = None

    if new_s is None or len(new_s) == 0:
        try:
            import akshare as ak

            idx_df = ak.stock_zh_index_daily(symbol="sh000852")
            idx_df["date"] = pd.to_datetime(idx_df["date"])
            s = idx_df.sort_values("date").set_index("date")["close"].astype(float)
            new_s = s.loc[pd.Timestamp(start_ds):pd.Timestamp(end_ds)]
        except Exception:
            new_s = None

    # If today's date isn't in Tushare/Sina index yet, check Tencent realtime quote for sh000852
    today_ds = now_cst().strftime("%Y%m%d")
    if (new_s is None or pd.Timestamp(today_ds) not in new_s.index) and start_ds <= today_ds <= end_ds:
        try:
            r = requests.get("https://qt.gtimg.cn/q=sh000852", timeout=10)
            parts = r.text.strip().split("~")
            if len(parts) > 30 and str(parts[30]).startswith(today_ds):
                px = float(parts[3])
                if np.isfinite(px) and px > 0:
                    t_s = pd.Series([px], index=[pd.Timestamp(today_ds)], dtype=float)
                    new_s = t_s if new_s is None else pd.concat([new_s, t_s])
        except Exception:
            pass

    if new_s is not None and len(new_s) > 0:
        merged = pd.concat([old_idx, new_s])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        tmp = idx_path.with_suffix(".tmp")
        merged.to_pickle(tmp)
        os.replace(tmp, idx_path)


def parse_tencent_quote_lines(text: str, target_ds: str) -> list[dict[str, Any]]:
    """Parse qt.gtimg.cn batch response into Tushare-compatible daily rows for target_ds."""
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        if "~" not in line:
            continue
        parts = line.split("~")
        if len(parts) < 38:
            continue
        ts_val = str(parts[30]).strip()
        if not ts_val.startswith(target_ds):
            continue
        code = str(parts[2]).strip().zfill(6)
        try:
            close = float(parts[3])
            pre_close = float(parts[4])
            open_px = float(parts[5])
            vol = float(parts[6])
            high = float(parts[33])
            low = float(parts[34])
            amt_yuan = None
            if "/" in parts[35]:
                seg = parts[35].split("/")
                if len(seg) >= 3:
                    amt_yuan = float(seg[2])
            if amt_yuan is None:
                amt_yuan = float(parts[37]) * 10000.0
        except (ValueError, TypeError):
            continue
        if close <= 0 or open_px <= 0 or vol <= 0:
            continue
        rows.append(
            {
                "code": code,
                "trade_date": target_ds,
                "open": open_px,
                "high": high if high > 0 else max(open_px, close),
                "low": low if low > 0 else min(open_px, close),
                "close": close,
                "pre_close": pre_close if pre_close > 0 else np.nan,
                "vol": vol,
                "amount": amt_yuan / 1000.0,  # Tushare unit: 1,000 RMB
            }
        )
    return rows


def fetch_tencent_daily_snapshot(codes: pd.Index, target_ds: str, chunk_size: int = 250) -> pd.DataFrame:
    """Fetch same-day post-close full market snapshot from Tencent when Tushare lags."""
    syms = [("sh" if str(c).startswith(("6", "9")) else "sz") + str(c).zfill(6) for c in codes]
    all_rows: list[dict[str, Any]] = []
    sess = requests.Session()
    for i in range(0, len(syms), chunk_size):
        batch = ",".join(syms[i : i + chunk_size])
        r = sess.get(f"https://qt.gtimg.cn/q={batch}", timeout=12)
        r.raise_for_status()
        all_rows.extend(parse_tencent_quote_lines(r.text, target_ds))
    if len(all_rows) < 1000:
        return pd.DataFrame()
    return pd.DataFrame(all_rows)


class DataUpdater:
    """Thread-safe market data synchronizer and daily post-close scheduler."""

    def __init__(self, loader: Any = DEFAULT_LOADER) -> None:
        self.loader = loader
        self._sync_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def get_status(self) -> dict[str, Any]:
        st = _load_status()
        try:
            st["data"] = self.loader.summary()
        except Exception as e:
            st["data"] = {"error": str(e)}
        return st

    def _candidate_dates(self, pro: Any, start_dt: date, end_dt: date) -> list[str]:
        if end_dt < start_dt:
            return []
        s_str = start_dt.strftime("%Y%m%d")
        e_str = end_dt.strftime("%Y%m%d")
        try:
            cal = pro.trade_cal(exchange="SSE", start_date=s_str, end_date=e_str, is_open="1")
            if cal is not None and len(cal) > 0:
                ds_list = sorted(cal["cal_date"].astype(str).unique().tolist())
                return [d for d in ds_list if s_str <= d <= e_str]
        except Exception:
            pass
        # Fallback to weekdays if trade_cal is rate-limited
        out = []
        cur = start_dt
        while cur <= end_dt:
            if cur.weekday() < 5:
                out.append(cur.strftime("%Y%m%d"))
            cur += timedelta(days=1)
        return out

    def sync_to_latest(self, force_today: bool = False) -> dict[str, Any]:
        """Fetch any closed trading days missing after pivots max date."""
        if not self._sync_lock.acquire(blocking=False):
            return {"ok": False, "message": "数据同步任务正在进行中", "status": self.get_status()}

        st = _load_status()
        st["running"] = True
        st["last_attempt_at"] = now_cst().strftime("%Y-%m-%d %H:%M:%S")
        st["last_error"] = None
        _save_status(st)

        try:
            import tushare as ts

            DAILY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            DAILY_BASIC_DIR.mkdir(parents=True, exist_ok=True)

            tok = read_tushare_token()
            pro = ts.pro_api(tok)

            md = self.loader.load()
            last_dt = md.dates.max().date()
            end_dt = now_cst().date() if force_today else target_closed_date()

            if end_dt <= last_dt:
                st["running"] = False
                st["last_success_at"] = now_cst().strftime("%Y-%m-%d %H:%M:%S")
                st["last_result"] = f"数据已是最新 (截至 {last_dt})"
                _save_status(st)
                return {"ok": True, "added_dates": [], "message": st["last_result"], "status": self.get_status()}

            cand_dates = self._candidate_dates(pro, last_dt + timedelta(days=1), end_dt)
            daily_by_date: dict[str, pd.DataFrame] = {}
            shares_by_date: dict[str, pd.Series] = {}
            now_dt = now_cst()
            today_ds = now_dt.strftime("%Y%m%d")
            market_closed_today = now_dt.hour > 15 or (now_dt.hour == 15 and now_dt.minute >= 5)

            for ds in cand_dates:
                cache_f = DAILY_CACHE_DIR / f"{ds}.pkl"
                df = None
                if cache_f.exists() and cache_f.stat().st_size > 1000:
                    try:
                        df = pd.read_pickle(cache_f)
                    except Exception:
                        df = None

                if df is None or len(df) == 0:
                    df = pro.daily(trade_date=ds)
                    if df is not None and len(df) > 0:
                        keep = [
                            c
                            for c in [
                                "ts_code",
                                "trade_date",
                                "open",
                                "high",
                                "low",
                                "close",
                                "pre_close",
                                "change",
                                "pct_chg",
                                "vol",
                                "amount",
                            ]
                            if c in df.columns
                        ]
                        df = df[keep].copy()
                        tmp = cache_f.with_name(cache_f.name + ".tmp")
                        df.to_pickle(tmp)
                        os.replace(tmp, cache_f)
                    elif ds == today_ds and (market_closed_today or force_today):
                        # Tushare daily bars often publish 30-90 mins after 15:00 close; fall back to Tencent batch quotes
                        try:
                            df = fetch_tencent_daily_snapshot(md.cols, ds)
                        except Exception:
                            df = None
                    time.sleep(0.15)

                if df is not None and len(df) > 0:
                    daily_by_date[ds] = df
                    # Best-effort daily_basic for latest float_share (never fail the daily sync if rate-limited)
                    basic_f = DAILY_BASIC_DIR / f"{ds}.pkl"
                    bdf = None
                    if basic_f.exists() and basic_f.stat().st_size > 1000:
                        try:
                            bdf = pd.read_pickle(basic_f)
                        except Exception:
                            bdf = None
                    elif ds == cand_dates[-1]:
                        try:
                            bdf = pro.daily_basic(trade_date=ds)
                            if bdf is not None and len(bdf) > 0:
                                tmp_b = basic_f.with_name(basic_f.name + ".tmp")
                                bdf.to_pickle(tmp_b)
                                os.replace(tmp_b, basic_f)
                        except Exception:
                            bdf = None
                    if bdf is not None and len(bdf) > 0 and "float_share" in bdf.columns:
                        tmp_b = bdf.copy()
                        tmp_b["code"] = tmp_b["ts_code"].astype(str).str.split(".").str[0].str.zfill(6)
                        shares_by_date[ds] = (
                            tmp_b.drop_duplicates("code", keep="last")
                            .set_index("code")["float_share"]
                            .astype(float)
                            * 1e4
                        ).dropna()

            if not daily_by_date:
                st["running"] = False
                st["last_result"] = f"无新增已发布交易日数据 (检查区间 {cand_dates[0]}~{cand_dates[-1]})" if cand_dates else "无新增交易日"
                _save_status(st)
                return {"ok": True, "added_dates": [], "message": st["last_result"], "status": self.get_status()}

            new_piv, added_dates = apply_daily_updates_to_pivots(md.piv, daily_by_date, shares_by_date)
            if added_dates:
                piv_path = self.loader.piv_path
                tmp_piv = piv_path.with_name(piv_path.name + ".tmp")
                pd.to_pickle(new_piv, tmp_piv)
                os.replace(tmp_piv, piv_path)
                self.loader.invalidate()

                try:
                    _update_index_000852(pro, last_dt.strftime("%Y%m%d"), max(daily_by_date.keys()))
                except Exception:
                    pass

            st["running"] = False
            st["last_success_at"] = now_cst().strftime("%Y-%m-%d %H:%M:%S")
            st["added_dates"] = added_dates
            st["last_result"] = f"成功补齐 {len(added_dates)} 个交易日: {', '.join(added_dates)}" if added_dates else "无新增有效交易日"
            _save_status(st)
            return {"ok": True, "added_dates": added_dates, "message": st["last_result"], "status": self.get_status()}

        except Exception as e:
            st["running"] = False
            st["last_error"] = str(e)
            st["last_result"] = f"拉取失败: {e}"
            _save_status(st)
            return {"ok": False, "added_dates": [], "message": st["last_result"], "status": self.get_status()}
        finally:
            self._sync_lock.release()

    def _next_close_trigger(self, after_dt: datetime) -> datetime:
        """Compute the next weekday 15:15 CST datetime strictly after after_dt."""
        d = after_dt.date()
        cand = datetime.combine(d, dt_time(15, 15), tzinfo=CST_TZ)
        if cand <= after_dt or d.weekday() >= 5:
            d = d + timedelta(days=1)
            while d.weekday() >= 5:
                d = d + timedelta(days=1)
            cand = datetime.combine(d, dt_time(15, 15), tzinfo=CST_TZ)
        return cand

    def _scheduler_loop(self) -> None:
        # 1) Startup catch-up
        try:
            self.sync_to_latest(force_today=False)
        except Exception:
            pass

        retry_slots = [(15, 35), (16, 10), (16, 50), (17, 30)]
        while not self._stop_event.is_set():
            now = now_cst()
            next_dt = self._next_close_trigger(now)

            # Check if today is a weekday after 15:15 and today's close data isn't in pivots yet
            if now.weekday() < 5 and (now.hour > 15 or (now.hour == 15 and now.minute >= 15)):
                try:
                    asof_dt = date.fromisoformat(self.loader.load().asof)
                except Exception:
                    asof_dt = None
                if asof_dt is not None and asof_dt < now.date():
                    for hh, mm in retry_slots:
                        cand_retry = datetime.combine(now.date(), dt_time(hh, mm), tzinfo=CST_TZ)
                        if cand_retry > now:
                            next_dt = min(next_dt, cand_retry)
                            break

            st = _load_status()
            st["scheduler_enabled"] = True
            st["next_run_at"] = next_dt.strftime("%Y-%m-%d %H:%M:%S")
            _save_status(st)

            wait_sec = max(1.0, (next_dt - now).total_seconds())
            if self._stop_event.wait(timeout=wait_sec):
                break

            try:
                self.sync_to_latest(force_today=False)
            except Exception:
                pass

    def start_scheduler(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        st = _load_status()
        st["scheduler_enabled"] = True
        _save_status(st)
        self._thread = threading.Thread(target=self._scheduler_loop, name="DataScheduler", daemon=True)
        self._thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


DEFAULT_UPDATER = DataUpdater()
