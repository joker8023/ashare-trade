"""HTTP API and static frontend server for running independent strategies."""
from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from core.data_loader import DEFAULT_LOADER, ROOT
from core.data_updater import DEFAULT_UPDATER
from core.overrides import (
    apply_overrides_and_recalc,
    clear_overrides,
    load_overrides,
    save_overrides,
)
from runs import discover_strategies, get_strategy, list_strategies

FRONTEND_DIR = ROOT / "frontend"


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    if not raw:
        return {}
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else {}


class StrategyRequestHandler(BaseHTTPRequestHandler):
    """REST + static file handler."""

    server_version = "AShareTradeServer/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy per-request stderr unless error
        pass

    def _serve_file(self, file_path: Path, content_type: str) -> None:
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if path in ("/", "/index.html"):
                self._serve_file(FRONTEND_DIR / "index.html", "text/html; charset=utf-8")
                return

            if path == "/api/health":
                _json_response(self, 200, {"ok": True})
                return

            if path == "/api/strategies":
                _json_response(self, 200, {"ok": True, "strategies": list_strategies()})
                return

            if path == "/api/data/status":
                _json_response(self, 200, {"ok": True, "status": DEFAULT_UPDATER.get_status()})
                return

            if path.startswith("/api/overrides/"):
                sid = path[len("/api/overrides/") :].strip("/")
                _json_response(self, 200, {"ok": True, "strategy_id": sid, "overrides": load_overrides(sid)})
                return

            _json_response(self, 404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except Exception as e:
            _json_response(self, 500, {"ok": False, "error": str(e)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if path == "/api/data/update":
                body = _read_json_body(self)
                force_today = bool(body.get("force_today", False))
                async_mode = bool(body.get("async", False))
                if async_mode:
                    t = threading.Thread(
                        target=DEFAULT_UPDATER.sync_to_latest,
                        kwargs={"force_today": force_today},
                        daemon=True,
                    )
                    t.start()
                    _json_response(self, 202, {"ok": True, "started": True, "status": DEFAULT_UPDATER.get_status()})
                    return
                res = DEFAULT_UPDATER.sync_to_latest(force_today=force_today)
                _json_response(self, 200 if res.get("ok") else 500, res)
                return

            if path.startswith("/api/strategies/") and path.endswith("/run"):
                sid = path[len("/api/strategies/") : -len("/run")].strip("/")
                mod = get_strategy(sid)
                params = _read_json_body(self)
                md = DEFAULT_LOADER.load()
                sim_res = mod.run_strategy(md, params)
                overrides = load_overrides(sid)
                cap = float(sim_res["params"]["capital"])
                full_res = apply_overrides_and_recalc(sim_res, overrides, cap)
                _json_response(self, 200, {"ok": True, "result": full_res, "overrides": overrides})
                return

            if path.startswith("/api/overrides/"):
                sid = path[len("/api/overrides/") :].strip("/")
                body = _read_json_body(self)
                if "overrides" in body and isinstance(body["overrides"], dict):
                    merged = save_overrides(sid, body["overrides"])
                else:
                    merged = load_overrides(sid)
                    trade_id = body.get("trade_id")
                    if trade_id:
                        merged[str(trade_id)] = {
                            k: body[k]
                            for k in ("actual_buy_px", "actual_sell_px", "actual_shares", "note")
                            if k in body
                        }
                        merged = save_overrides(sid, merged)
                _json_response(self, 200, {"ok": True, "strategy_id": sid, "overrides": merged})
                return

            _json_response(self, 404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except KeyError as e:
            _json_response(self, 404, {"ok": False, "error": str(e)})
        except Exception as e:
            _json_response(self, 500, {"ok": False, "error": str(e)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path.startswith("/api/overrides/"):
                sid = path[len("/api/overrides/") :].strip("/")
                clear_overrides(sid)
                _json_response(self, 200, {"ok": True, "strategy_id": sid, "overrides": {}})
                return
            _json_response(self, 404, {"ok": False, "error": f"Unknown endpoint: {path}"})
        except Exception as e:
            _json_response(self, 500, {"ok": False, "error": str(e)})


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ReusableThreadingHTTPServer((host, port), StrategyRequestHandler)


def _prewarm_strategies() -> None:
    try:
        md = DEFAULT_LOADER.load()
        for mod in discover_strategies().values():
            fn = getattr(mod, "prewarm", None)
            if callable(fn):
                fn(md)
    except Exception:
        pass


def serve_forever(host: str = "127.0.0.1", port: int = 8000, enable_scheduler: bool = True) -> None:
    if enable_scheduler:
        DEFAULT_UPDATER.start_scheduler()
    threading.Thread(target=_prewarm_strategies, name="StrategyPrewarm", daemon=True).start()
    srv = create_server(host=host, port=port)
    print(f"AShare Trade server listening on http://{host}:{port}", flush=True)
    if enable_scheduler:
        print("Daily close data scheduler active (startup catch-up + daily 15:15 CST).", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if enable_scheduler:
            DEFAULT_UPDATER.stop_scheduler()
        srv.server_close()
