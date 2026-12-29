"""红利研究院 - 本地轻量 REST API 与静态前端服务（零额外依赖，端口 8501，V4 内存缓存 + 安全加固）。"""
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
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd

from src.announcements import read_cached_announcement_check, run_announcement_check
from src.config_loader import PROCESSED_DATA_DIR, load_screening_rules
from src.data_history import compute_5y_valuation_percentiles
from src.database import DividendDB
from src.db_cache import read_financial_annual, read_price_history
from src.deep_analysis import build_deep_analysis
from src.diagnostics import build_data_overview
from src.dividend_metrics import strip_code
from src.fuyao_client import FuyaoClient, mask_key_status, save_local_api_key
from src.history_diff import compute_snapshot_diff, read_stock_timeline
from src.kline_service import build_kline_payload
from src.notifier import dispatch_edge_alerts
from src.pool_loader import load_unified_scored_pool
from src.signal_outcomes import get_outcomes_summary
from src.stock_report_exporter import export_stock_excel_bytes, export_stock_markdown

WEB_DIR = PROJECT_ROOT / "web"
_REFRESH_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_DASH_CACHE: Dict[str, Any] = {"key": None, "payload": None, "scored_df": None, "diff": None}
_REFRESH_STATE: Dict[str, Any] = {"running": False, "mode": "", "started_at": "", "finished_at": "", "ok": None, "log_tail": ""}


def _clean_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _clean_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_obj(x) for x in obj]
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else round(obj, 4)
    try:
        if pd.isna(obj):
            return None
    except Exception:
        pass
    if hasattr(obj, "item"):
        try:
            v = obj.item()
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                return None
            return v
        except Exception:
            pass
    return obj


def invalidate_cache() -> None:
    with _CACHE_LOCK:
        _DASH_CACHE.update({"key": None, "payload": None, "scored_df": None, "diff": None})


def _load_bundle() -> Tuple[Dict[str, Any], pd.DataFrame, Dict[str, Any]]:
    db = DividendDB()
    db.init_schema()
    last_run = db.get_meta("last_run_at", "")
    counts = db.table_row_counts()
    cache_key = (last_run, counts.get("watchlist", 0), counts.get("market_snapshots", 0), counts.get("signal_events", 0))
    with _CACHE_LOCK:
        if _DASH_CACHE["key"] == cache_key and _DASH_CACHE["payload"] is not None:
            payload = dict(_DASH_CACHE["payload"])
            payload["saved_views"] = db.read_saved_views()
            payload["fuyao"] = mask_key_status()
            return payload, _DASH_CACHE["scored_df"], _DASH_CACHE["diff"]

    rules = load_screening_rules()
    rf_saved = db.get_meta("cn_10y_bond_yield_pct")
    if rf_saved:
        rules.setdefault("benchmark", {})["cn_10y_bond_yield_pct"] = float(rf_saved)
        rules["benchmark"]["cn_10y_bond_yield_date"] = db.get_meta("cn_10y_bond_yield_date", "配置值")

    scored_wl, pool_stats = load_unified_scored_pool(db, rules)
    diff = compute_snapshot_diff(db, scored_wl, rules)
    by_code = diff.get("by_code") or {}
    records = _clean_obj(scored_wl.to_dict(orient="records"))
    for rec in records:
        ch = by_code.get(rec["code"], {})
        rec["is_changed"] = bool(ch.get("is_changed"))
        rec["change_tags"] = ch.get("change_tags") or []
        rec["score_delta"] = ch.get("score_delta")
        rec["dy_delta_pct"] = ch.get("dy_delta_pct")
        rec["prev_signal"] = ch.get("prev_signal") or ""
        raw_checks = rec.pop("filter_checks_json", None)
        rec["filter_checks"] = json.loads(raw_checks) if isinstance(raw_checks, str) and raw_checks else []

    meta = {
        "brand": "红利研究院",
        "subtitle": "A股红利投研平台",
        "last_run_at": last_run or "尚未拉数",
        "last_trade_date": db.get_meta("last_trade_date", "-"),
        "last_data_source": db.get_meta("last_data_source", "离线初始状态"),
        "rf_yield": round(float(rules.get("benchmark", {}).get("cn_10y_bond_yield_pct", 1.5497)), 4),
        "rf_date": rules.get("benchmark", {}).get("cn_10y_bond_yield_date", "配置值"),
        "csi_div_count": pool_stats["csi_div"],
        "low_vol_count": pool_stats["low_vol"],
        "core_count": pool_stats["core"],
        "added_from_index": pool_stats["added_from_index"],
        "both_idx_count": pool_stats["both_idx"],
        "has_diff_baseline": diff["has_baseline"],
        "prev_snapshot_date": diff["prev_date"],
        "edge_event_count": len(diff["events"]),
    }
    payload = {"meta": meta, "watchlist": records, "saved_views": db.read_saved_views(), "fuyao": mask_key_status()}
    with _CACHE_LOCK:
        _DASH_CACHE.update({"key": cache_key, "payload": payload, "scored_df": scored_wl, "diff": diff})
    return payload, scored_wl, diff


def _load_stock_detail(code: str) -> Dict[str, Any]:
    pure = strip_code(code)
    payload, scored_df, _ = _load_bundle()
    row = next((r for r in payload["watchlist"] if r["code"] == pure), None)
    if row is None:
        return {}
    db = DividendDB()
    ann = read_financial_annual(db, pure)
    ann_rows = _clean_obj(ann.sort_values("fiscal_year").tail(4).to_dict(orient="records")) if not ann.empty else []
    hist_div = db.read_dividend_history(pure)
    div_rows = _clean_obj(hist_div.to_dict(orient="records")) if not hist_div.empty else []
    px_none = read_price_history(db, pure, adjust="none")
    px_fwd = read_price_history(db, pure, adjust="forward")
    series_rows: List[Dict[str, Any]] = []
    if not px_none.empty and not hist_div.empty:
        hd = hist_div.copy()
        hd["_yr"] = pd.to_numeric(hd["report_year"], errors="coerce")
        dps_map = {int(k): float(v) for k, v in hd.dropna(subset=["_yr"]).groupby("_yr")["cash_div_per_share"].sum().items()}
        eps_map = {int(r["fiscal_year"]): float(r["basic_eps"]) for _, r in ann.iterrows() if pd.notna(r.get("basic_eps"))} if not ann.empty else {}
        _, _, ser = compute_5y_valuation_percentiles(px_none, dps_map, eps_map, row.get("dy_fy_pct"), row.get("pe_ttm"))
        if not ser.empty:
            step = max(1, len(ser) // 260)
            sampled = ser.iloc[::step].copy()
            if sampled.iloc[-1]["trade_date"] != ser.iloc[-1]["trade_date"]:
                sampled = pd.concat([sampled, ser.tail(1)], ignore_index=True)
            series_rows = _clean_obj(sampled.to_dict(orient="records"))
    note = db.read_research_note(pure)
    rf_yield = float(payload["meta"].get("rf_yield") or 1.5497)
    deep = build_deep_analysis(row, scored_df, ann, hist_div, px_fwd, px_none, rf_yield=rf_yield, note=note)
    return {
        "stock": row, "annual": ann_rows, "dividends": div_rows, "price_series": series_rows,
        "timeline": read_stock_timeline(db, pure, limit=15),
        "announcements": read_cached_announcement_check(db, pure),
        "note": note,
        "deep": _clean_obj(deep),
    }


def _trigger_refresh(mode: str) -> bool:
    with _REFRESH_LOCK:
        if _REFRESH_STATE["running"]:
            return False
        _REFRESH_STATE.update({"running": True, "mode": mode, "ok": None, "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "finished_at": "", "log_tail": f"正在启动 {mode} 更新任务..."})

    def _worker() -> None:
        script = str(PROJECT_ROOT / "scripts" / "run_pipeline.py")
        try:
            proc = subprocess.run([sys.executable, script, "--mode", mode, "--source", "auto"], cwd=str(PROJECT_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1800:]
            if proc.returncode == 0:
                invalidate_cache()
            with _REFRESH_LOCK:
                _REFRESH_STATE.update({"running": False, "ok": proc.returncode == 0, "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "log_tail": tail or ("更新完成" if proc.returncode == 0 else "更新失败")})
        except Exception as exc:
            with _REFRESH_LOCK:
                _REFRESH_STATE.update({"running": False, "ok": False, "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "log_tail": str(exc)})

    threading.Thread(target=_worker, daemon=True).start()
    return True


class DividendHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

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
        return {} if length <= 0 else json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        if path == "/api/dashboard":
            payload, _, _ = _load_bundle()
            return self._send_json(payload)
        if path == "/api/data/overview":
            _, scored_df, _ = _load_bundle()
            db = DividendDB()
            return self._send_json(build_data_overview(db, scored_df))
        if path == "/api/changes":
            _, _, diff = _load_bundle()
            return self._send_json(_clean_obj({"has_baseline": diff["has_baseline"], "current_date": diff["current_date"], "prev_date": diff["prev_date"], "events": diff["events"]}))
        if path == "/api/signals/outcomes":
            db = DividendDB()
            db.init_schema()
            return self._send_json(_clean_obj(get_outcomes_summary(db)))
        if path.startswith("/api/stock/") and path.endswith("/kline"):
            code = strip_code(path[len("/api/stock/"):-len("/kline")].strip("/"))
            payload, _, _ = _load_bundle()
            row = next((r for r in payload["watchlist"] if r["code"] == code), None)
            if row is None:
                return self._send_json({"error": "未找到该标的"}, 404)
            db = DividendDB()
            note = db.read_research_note(code)
            kdata = build_kline_payload(
                db, code, row,
                adjust=(qs.get("adjust") or ["forward"])[0],
                freq=(qs.get("freq") or ["daily"])[0],
                range_key=(qs.get("range") or ["1y"])[0],
                custom_target_yield=note.get("custom_target_yield"),
            )
            return self._send_json(_clean_obj(kdata))
        if path.startswith("/api/stock/") and path.endswith("/note"):
            code = strip_code(path[len("/api/stock/"):-len("/note")].strip("/"))
            db = DividendDB()
            db.init_schema()
            return self._send_json(db.read_research_note(code))
        if path.startswith("/api/stock/") and path.endswith("/export"):
            code = strip_code(path[len("/api/stock/"):-len("/export")].strip("/"))
            fmt_type = (qs.get("format") or ["md"])[0].lower()
            detail = _load_stock_detail(code)
            if not detail:
                return self._send_json({"error": "未找到该标的"}, 404)
            sname = detail["stock"].get("name", code)
            if fmt_type == "xlsx":
                raw = export_stock_excel_bytes(detail)
                fname = f"{code}_{sname}_红利深度研报.xlsx"
                ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            else:
                raw = export_stock_markdown(detail).encode("utf-8")
                fname = f"{code}_{sname}_红利深度研报.md"
                ctype = "text/markdown; charset=utf-8"
            encoded = urllib.parse.quote(fname)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path.startswith("/api/stock/") and path.endswith("/announcements"):
            code = path[len("/api/stock/"):-len("/announcements")].strip("/")
            db = DividendDB()
            db.init_schema()
            return self._send_json(read_cached_announcement_check(db, code))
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
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._read_json_body()
        except ValueError:
            return self._send_json({"error": "无效 JSON"}, 400)

        if path.startswith("/api/stock/") and path.endswith("/note"):
            code = strip_code(path[len("/api/stock/"):-len("/note")].strip("/"))
            cty = body.get("custom_target_yield")
            try:
                cty_val = float(cty) if (cty is not None and str(cty).strip() != "") else None
            except (TypeError, ValueError):
                return self._send_json({"ok": False, "error": "自定义目标股息率须为数字"}, 400)
            db = DividendDB()
            db.init_schema()
            saved = db.save_research_note(
                code,
                stance=str(body.get("stance") or ""),
                thesis=str(body.get("thesis") or ""),
                falsification=str(body.get("falsification") or ""),
                catalysts=str(body.get("catalysts") or ""),
                custom_target_yield=cty_val,
            )
            return self._send_json({"ok": True, "note": saved})
        if path.startswith("/api/stock/") and path.endswith("/announcements"):
            code = path[len("/api/stock/"):-len("/announcements")].strip("/")
            db = DividendDB()
            db.init_schema()
            return self._send_json(run_announcement_check(db, code, days=int(body.get("days", 90))))
        if path == "/api/alerts/test":
            _, _, diff = _load_bundle()
            db = DividendDB()
            res = dispatch_edge_alerts(db, diff["events"], diff["current_date"], dry_run=True)
            return self._send_json(res)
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
            mode = str(body.get("mode", "index"))
            if mode not in ("watchlist", "index", "all", "offline"):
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
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/views/"):
            raw_id = path.split("/api/views/", 1)[1].strip("/")
            if not raw_id.isdigit():
                return self._send_json({"error": "非法视图 ID"}, 400)
            db = DividendDB()
            db.init_schema()
            db.delete_view(int(raw_id))
            return self._send_json({"ok": True, "saved_views": db.read_saved_views()})
        self._send_json({"error": "接口不存在"}, 404)

    def _serve_static(self, rel_path: str) -> None:
        web_root = WEB_DIR.resolve()
        target = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
        candidate = (web_root / target).resolve()
        # 严格使用 is_relative_to，杜绝同前缀目录（如 web_bak）穿越漏洞
        if not candidate.is_relative_to(web_root) or not candidate.is_file():
            if "." in Path(target).name:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            candidate = web_root / "index.html"
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(candidate))
        raw = candidate.read_bytes()
        ctype = f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith(("text/", "application/javascript")) else (mime or "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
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
