"""红利研究院 - 本地轻量 REST API 与静态前端服务（零额外依赖，端口 8501）。"""
from __future__ import annotations

import json
import math
import mimetypes
import subprocess
import sys
import threading
import urllib.parse
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.config_loader import PROCESSED_DATA_DIR, load_core_watchlist, load_screening_rules
from src.data_history import compute_5y_valuation_percentiles
from src.database import DividendDB
from src.db_cache import read_financial_annual, read_index_membership, read_price_history
from src.dividend_metrics import strip_code
from src.fuyao_client import FuyaoClient, mask_key_status, save_local_api_key
from src.screener import DividendScreener

WEB_DIR = PROJECT_ROOT / "web"
_REFRESH_LOCK = threading.Lock()
_REFRESH_STATE: Dict[str, Any] = {"running": False, "mode": "", "started_at": "", "finished_at": "", "ok": None, "log_tail": ""}


def _clean_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, (float,)):
        return None if (math.isnan(obj) or math.isinf(obj)) else round(obj, 4)
    if pd.isna(obj):
        return None
    if hasattr(obj, "item"):
        try:
            v = obj.item()
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                return None
            return v
        except Exception:
            pass
    return obj


def _load_all_data() -> Dict[str, Any]:
    db = DividendDB()
    db.init_schema()
    rules = load_screening_rules()
    rf_saved = db.get_meta("cn_10y_bond_yield_pct")
    if rf_saved:
        rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
        rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date", "配置值")

    wl = db.read_watchlist()
    if wl.empty:
        wl = load_core_watchlist()
        db.upsert_watchlist(wl, replace_all=True)
    wl_set = set(wl["code"].astype(str).str.zfill(6))

    snaps = db.read_latest_snapshots()
    m922 = set(read_index_membership(db, "000922")["code"].astype(str).str.zfill(6))
    m269 = set(read_index_membership(db, "H30269")["code"].astype(str).str.zfill(6))
    screener = DividendScreener(rules)

    wl_m = wl.merge(snaps.drop(columns=["name"], errors="ignore"), on="code", how="left")
    wl_m["in_csi_div"] = wl_m["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
    wl_m["in_low_vol"] = wl_m["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)
    scored_wl = screener.score_dataframe(wl_m)

    radar_rows: List[Dict[str, Any]] = []
    if not snaps.empty:
        snaps["in_csi_div"] = snaps["code"].apply(lambda c: 1 if strip_code(c) in m922 else 0)
        snaps["in_low_vol"] = snaps["code"].apply(lambda c: 1 if strip_code(c) in m269 else 0)
        r_sn = snaps[~snaps["code"].isin(wl_set) & ((snaps["in_csi_div"] == 1) | (snaps["in_low_vol"] == 1))].copy()
        if not r_sn.empty:
            r_sn["tier"] = "双指数雷达"
            r_sn["sector"] = r_sn["name"].apply(
                lambda n: "银行" if any(k in str(n) for k in ("银行", "农商", "城商")) else ("保险" if any(k in str(n) for k in ("保险", "人保", "平安", "太保", "人寿")) else "指数候选")
            )
            r_sn["sub_sector"] = "-"
            r_sn["target_yield_buy_pct"] = None
            radar_rows = _clean_obj(screener.score_dataframe(r_sn).to_dict(orient="records"))

    meta = {
        "brand": "红利研究院",
        "subtitle": "A股红利投研平台",
        "last_run_at": db.get_meta("last_run_at", "尚未拉数"),
        "last_trade_date": db.get_meta("last_trade_date", "-"),
        "last_data_source": db.get_meta("last_data_source", "离线初始状态"),
        "rf_yield": round(float(rules.get("benchmark", {}).get("cn_10y_bond_yield_pct", 1.5497)), 4),
        "rf_date": rules.get("benchmark", {}).get("cn_10y_bond_yield_date", "配置值"),
        "csi_div_count": len(m922),
        "low_vol_count": len(m269),
    }
    return {
        "meta": meta,
        "watchlist": _clean_obj(scored_wl.to_dict(orient="records")),
        "radar": radar_rows,
        "saved_views": db.read_saved_views(),
        "fuyao": mask_key_status(),
    }


def _load_stock_detail(code: str) -> Dict[str, Any]:
    pure = strip_code(code)
    db = DividendDB()
    db.init_schema()
    all_data = _load_all_data()
    row = next((r for r in all_data["watchlist"] if r["code"] == pure), None)
    if row is None:
        row = next((r for r in all_data["radar"] if r["code"] == pure), None)
    if row is None:
        return {}

    ann = read_financial_annual(db, pure)
    ann_sorted = ann.sort_values("fiscal_year").tail(4) if not ann.empty else pd.DataFrame()
    ann_rows = _clean_obj(ann_sorted.to_dict(orient="records")) if not ann_sorted.empty else []

    hist_div = db.read_dividend_history(pure)
    div_rows = _clean_obj(hist_div.to_dict(orient="records")) if not hist_div.empty else []

    px_none = read_price_history(db, pure, adjust="none")
    series_rows: List[Dict[str, Any]] = []
    if not px_none.empty and not hist_div.empty:
        hd = hist_div.copy()
        hd["_yr"] = pd.to_numeric(hd["report_year"], errors="coerce")
        dps_map = {int(k): float(v) for k, v in hd.dropna(subset=["_yr"]).groupby("_yr")["cash_div_per_share"].sum().items()}
        eps_map = {int(r["fiscal_year"]): float(r["basic_eps"]) for _, r in ann.iterrows() if pd.notna(r.get("basic_eps"))} if not ann.empty else {}
        _, _, ser = compute_5y_valuation_percentiles(px_none, dps_map, eps_map, row.get("dy_fy_pct"), row.get("pe_ttm"))
        if not ser.empty:
            # 抽样至约 260 点，保证图表高清顺滑与极快响应
            step = max(1, len(ser) // 260)
            sampled = ser.iloc[::step].copy()
            if sampled.iloc[-1]["trade_date"] != ser.iloc[-1]["trade_date"]:
                sampled = pd.concat([sampled, ser.tail(1)], ignore_index=True)
            series_rows = _clean_obj(sampled.to_dict(orient="records"))

    return {"stock": row, "annual": ann_rows, "dividends": div_rows, "price_series": series_rows}


def _trigger_refresh(mode: str) -> bool:
    with _REFRESH_LOCK:
        if _REFRESH_STATE["running"]:
            return False
        _REFRESH_STATE.update({
            "running": True, "mode": mode, "ok": None,
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "", "log_tail": f"正在启动 {mode} 更新任务...",
        })

    def _worker() -> None:
        script = str(PROJECT_ROOT / "scripts" / "run_pipeline.py")
        try:
            proc = subprocess.run(
                [sys.executable, script, "--mode", mode, "--source", "auto"],
                cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1800:]
            with _REFRESH_LOCK:
                _REFRESH_STATE.update({
                    "running": False, "ok": proc.returncode == 0,
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "log_tail": tail or ("更新完成" if proc.returncode == 0 else "更新失败"),
                })
        except Exception as exc:
            with _REFRESH_LOCK:
                _REFRESH_STATE.update({
                    "running": False, "ok": False,
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "log_tail": str(exc),
                })

    threading.Thread(target=_worker, daemon=True).start()
    return True


class DividendHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return  # 保持控制台安静整洁

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/dashboard":
            return self._send_json(_load_all_data())
        if path.startswith("/api/stock/"):
            code = path.split("/api/stock/", 1)[1].strip("/")
            detail = _load_stock_detail(code)
            return self._send_json(detail, 200 if detail else 404)
        if path == "/api/fuyao/status":
            return self._send_json(mask_key_status())
        if path == "/api/refresh/status":
            with _REFRESH_LOCK:
                return self._send_json(dict(_REFRESH_STATE))
        if path == "/api/export-excel":
            files = sorted(PROCESSED_DATA_DIR.glob("*.xlsx"), reverse=True)
            if not files:
                return self._send_json({"error": "尚无导出的 Excel 文件，请先更新数据"}, 404)
            target = files[0]
            data = target.read_bytes()
            encoded = urllib.parse.quote(target.name)
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except ValueError:
            return self._send_json({"error": "无效 JSON"}, 400)

        if path == "/api/views":
            name = str(body.get("name", "")).strip()
            cfg = body.get("config") or {}
            if not name:
                return self._send_json({"error": "视图名称不能为空"}, 400)
            db = DividendDB()
            db.init_schema()
            vid = db.save_view(name, json.dumps(cfg, ensure_ascii=False))
            return self._send_json({"ok": True, "id": vid, "saved_views": db.read_saved_views()})

        if path == "/api/refresh":
            mode = str(body.get("mode", "watchlist"))
            if mode not in ("watchlist", "index", "offline"):
                return self._send_json({"error": "不支持的更新模式"}, 400)
            started = _trigger_refresh(mode)
            return self._send_json({"started": started, "state": _REFRESH_STATE}, 202 if started else 409)

        if path == "/api/fuyao/test":
            try:
                res = FuyaoClient().test_connection("600519.SH")
                return self._send_json({"ok": True, "price": (res.get("sample") or {}).get("last_price"), "timestamp": res.get("timestamp")})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)

        if path == "/api/fuyao/save":
            key = str(body.get("api_key", "")).strip()
            if not key:
                return self._send_json({"ok": False, "error": "API Key 不能为空"}, 400)
            try:
                FuyaoClient(api_key=key).test_connection("600519.SH")
                save_local_api_key(key)
                return self._send_json({"ok": True, "status": mask_key_status()})
            except Exception as exc:
                return self._send_json({"ok": False, "error": f"校验失败，未写入: {exc}"}, 400)

        self._send_json({"error": "接口不存在"}, 404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/views/"):
            raw_id = parsed.path.split("/api/views/", 1)[1].strip("/")
            if not raw_id.isdigit():
                return self._send_json({"error": "非法视图 ID"}, 400)
            db = DividendDB()
            db.init_schema()
            db.delete_view(int(raw_id))
            return self._send_json({"ok": True, "saved_views": db.read_saved_views()})
        self._send_json({"error": "接口不存在"}, 404)

    def _serve_static(self, rel_path: str) -> None:
        target = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
        file_path = (WEB_DIR / target).resolve()
        if not str(file_path).startswith(str(WEB_DIR.resolve())) or not file_path.is_file():
            file_path = WEB_DIR / "index.html"
        if not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        raw = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith(("text/", "application/javascript")) else (mime or "application/octet-stream"))
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(raw)


def main() -> None:
    host, port = "127.0.0.1", 8501
    server = ThreadingHTTPServer((host, port), DividendHandler)
    print(f"红利研究院已启动: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")


if __name__ == "__main__":
    main()
