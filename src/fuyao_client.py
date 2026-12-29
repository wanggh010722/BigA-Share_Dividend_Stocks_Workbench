"""同花顺官方 Financial-API（扶摇 fuyao.aicubes.cn）REST 客户端。

遵循官方契约：
- Base URL: https://fuyao.aicubes.cn
- 认证: HTTP Header `X-api-key`
- 成功判定: HTTP 200 且响应 `code == 0`
- 限流处理: HTTP 429 / code=4001 时区分 `rate_limited`（退避重试）与 `daily_limited`（停止重试）
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://fuyao.aicubes.cn"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class FuyaoAPIError(RuntimeError):
    """扶摇 API 业务或网络异常。"""

    def __init__(self, message: str, code: Optional[int] = None, request_id: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.request_id = request_id


class FuyaoAuthError(FuyaoAPIError):
    """缺少 API Key 或鉴权失败。"""


class FuyaoDailyLimitError(FuyaoAPIError):
    """当日调用额度耗尽，需停止重试。"""


def _read_key_from_env_file(path: Path) -> str:
    if not path.exists() or not path.is_file():
        return ""
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("HITHINK_FINANCE_API_KEY", "FUYAO_TOKEN"):
                val = v.strip().strip('"').strip("'")
                if val and val != "replace-me":
                    return val
    except OSError:
        return ""
    return ""


def get_api_key_and_source() -> Tuple[str, str]:
    """按优先级查找 API Key，返回 (key, source_desc)；绝不记录或打印明文 Key。"""
    for env_name in ("HITHINK_FINANCE_API_KEY", "FUYAO_TOKEN"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val, f"环境变量 {env_name}"

    home = Path.home()
    candidates = [
        home / ".config" / "hithink-finance" / "credentials.env",
        Path(os.environ.get("APPDATA", "")) / "hithink-finance" / "credentials.env"
        if os.environ.get("APPDATA")
        else None,
        Path(os.environ.get("LOCALAPPDATA", "")) / "hithink-finance" / "credentials.env"
        if os.environ.get("LOCALAPPDATA")
        else None,
        home / ".hithink-finance" / "credentials.env",
        PROJECT_ROOT / ".env.local",
    ]
    for path in candidates:
        if path is None:
            continue
        val = _read_key_from_env_file(path)
        if val:
            label = "项目 .env.local" if path.parent == PROJECT_ROOT else f"凭据文件 {path.name}"
            return val, label
    return "", "未配置"


def mask_key_status() -> Dict[str, Any]:
    """返回脱敏后的凭据状态供前端与 CLI 展示。"""
    key, source = get_api_key_and_source()
    return {
        "configured": bool(key),
        "source": source,
        "key_length": len(key) if key else 0,
        "base_url": os.environ.get("HITHINK_FINANCE_BASE_URL", DEFAULT_BASE_URL),
    }


def save_local_api_key(api_key: str, target_path: Optional[Path] = None) -> Path:
    """将 API Key 安全写入被 .gitignore 忽略的本地文件（默认项目 .env.local）。"""
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("API Key 不能为空")
    path = target_path or (PROJECT_ROOT / ".env.local")
    path.write_text(f"HITHINK_FINANCE_API_KEY={cleaned}\n", encoding="utf-8")
    return path


class EndpointCooldown:
    """按接口端点粒度的轻量熔断冷却器（避免异常接口或无权限接口拖垮整批拉取）。"""

    def __init__(self, fail_threshold: int = 3, error_cooldown: float = 120.0, perm_cooldown: float = 21600.0) -> None:
        self.fail_threshold = fail_threshold
        self.error_cooldown = error_cooldown
        self.perm_cooldown = perm_cooldown
        self._lock = threading.Lock()
        self._fails: Dict[str, int] = {}
        self._until: Dict[str, Tuple[float, str]] = {}
        self._auth_until: Tuple[float, str] = (0.0, "")
        self._stats: Dict[str, Dict[str, int]] = {}

    def check(self, endpoint: str) -> Optional[str]:
        now = time.monotonic()
        with self._lock:
            if now < self._auth_until[0]:
                return f"鉴权冷却中({self._auth_until[1]})"
            entry = self._until.get(endpoint)
            if entry and now < entry[0]:
                return f"端点冷却中({entry[1]})"
            if entry and now >= entry[0]:
                self._until.pop(endpoint, None)
        return None

    def record_ok(self, endpoint: str) -> None:
        with self._lock:
            self._fails[endpoint] = 0
            self._until.pop(endpoint, None)
            st = self._stats.setdefault(endpoint, {"ok": 0, "fail": 0})
            st["ok"] += 1

    def record_fail(self, endpoint: str, reason: str, kind: str = "error") -> None:
        now = time.monotonic()
        with self._lock:
            st = self._stats.setdefault(endpoint, {"ok": 0, "fail": 0})
            st["fail"] += 1
            if kind == "auth":
                self._auth_until = (now + 300.0, reason[:60])
                return
            if kind == "permission":
                self._until[endpoint] = (now + self.perm_cooldown, reason[:60])
                return
            if kind == "daily_limit":
                self._auth_until = (now + 3600.0, "daily_limited")
                return
            if kind == "error":
                cnt = self._fails.get(endpoint, 0) + 1
                self._fails[endpoint] = cnt
                if cnt >= self.fail_threshold:
                    self._until[endpoint] = (now + self.error_cooldown, reason[:60])

    def snapshot(self) -> Dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            cooling = {ep: {"reason": r, "remain_sec": round(u - now, 1)} for ep, (u, r) in self._until.items() if now < u}
            return {
                "auth_cooling": now < self._auth_until[0],
                "cooling_endpoints": cooling,
                "stats": {k: dict(v) for k, v in self._stats.items()},
            }


class FuyaoClient:
    """同花顺扶摇 REST API 同步客户端（含端点级冷却熔断与脱敏健康快照）。"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 20.0,
        pause_seconds: float = 0.15,
        max_retries: int = 3,
    ) -> None:
        if api_key is None:
            api_key, _ = get_api_key_and_source()
        self.api_key = api_key.strip()
        if not self.api_key:
            raise FuyaoAuthError(
                "未配置 HITHINK_FINANCE_API_KEY。请访问 https://fuyao.aicubes.cn/admin/ "
                "免费获取 API Key，并写入系统环境变量 HITHINK_FINANCE_API_KEY 或项目 .env.local。"
            )
        self.base_url = (base_url or os.environ.get("HITHINK_FINANCE_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.timeout = timeout
        self.pause_seconds = pause_seconds
        self.max_retries = max_retries
        self.cooldown = EndpointCooldown()
        self.session = requests.Session()
        self.session.headers.update({"X-api-key": self.api_key, "Accept": "application/json"})

    def health_snapshot(self) -> Dict[str, Any]:
        return self.cooldown.snapshot()

    def get_data(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """发送 GET 请求并解包标准信封，返回 data 字典。"""
        cool_msg = self.cooldown.check(endpoint)
        if cool_msg:
            if "daily_limited" in cool_msg:
                raise FuyaoDailyLimitError(f"扶摇接口 {endpoint} 跳过请求: {cool_msg}", code=4001)
            if "鉴权冷却" in cool_msg:
                raise FuyaoAuthError(f"扶摇接口 {endpoint} 跳过请求: {cool_msg}", code=2001)
            raise FuyaoAPIError(f"扶摇接口 {endpoint} 跳过请求: {cool_msg}")
        url = f"{self.base_url}{endpoint}"
        last_err: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_err = exc
                logger.warning("扶摇接口网络异常 %s (第%d次): %s", endpoint, attempt, type(exc).__name__)
                time.sleep(max(self.pause_seconds, 0.3) * (2 ** (attempt - 1)))
                continue

            try:
                payload = resp.json()
            except ValueError as exc:
                if resp.status_code >= 500 and attempt < self.max_retries:
                    last_err = exc
                    time.sleep(0.5 * attempt)
                    continue
                self.cooldown.record_fail(endpoint, f"HTTP_{resp.status_code}", kind="error")
                raise FuyaoAPIError(f"扶摇接口返回非 JSON 内容: HTTP {resp.status_code}") from exc

            code = payload.get("code")
            msg = str(payload.get("message", ""))
            req_id = str(payload.get("request_id", ""))

            if resp.status_code == 200 and code == 0:
                self.cooldown.record_ok(endpoint)
                if self.pause_seconds > 0:
                    time.sleep(self.pause_seconds)
                return payload.get("data") or {}

            if resp.status_code == 429 or code == 4001:
                if "daily_limited" in msg.lower():
                    self.cooldown.record_fail(endpoint, "daily_limited", kind="daily_limit")
                    raise FuyaoDailyLimitError(
                        f"扶摇 API 今日额度已达上限（request_id={req_id}）", code=4001, request_id=req_id
                    )
                last_err = FuyaoAPIError(f"触发限流: {msg}", code=4001, request_id=req_id)
                logger.warning("扶摇接口触发秒限流 %s，退避重试(%d/%d)", endpoint, attempt, self.max_retries)
                time.sleep(1.0 * (2 ** (attempt - 1)))
                continue

            if code == 2001:
                self.cooldown.record_fail(endpoint, f"code={code}", kind="auth")
                raise FuyaoAuthError(f"扶摇 API 鉴权失败(code={code}): {msg}", code=code, request_id=req_id)
            if code in (2003, 2004):
                self.cooldown.record_fail(endpoint, f"code={code}", kind="permission")
                raise FuyaoAuthError(f"扶摇 API 权限不足(code={code}): {msg}", code=code, request_id=req_id)
            if code in (1001, 1002, 1003, 1004, 3001, 3004):
                raise FuyaoAPIError(f"扶摇 API 参数或标的错误(code={code}): {msg}", code=code, request_id=req_id)

            last_err = FuyaoAPIError(f"扶摇 API 异常(HTTP {resp.status_code}, code={code}): {msg}", code=code, request_id=req_id)
            if attempt < self.max_retries:
                time.sleep(0.6 * (2 ** (attempt - 1)))
                continue
            self.cooldown.record_fail(endpoint, f"HTTP_{resp.status_code}_code_{code}", kind="error")
            raise last_err

        self.cooldown.record_fail(endpoint, "retry_exhausted", kind="error")
        raise FuyaoAPIError(f"扶摇接口 {endpoint} 重试 {self.max_retries} 次后失败: {last_err}")

    def test_connection(self, thscode: str = "600519.SH") -> Dict[str, Any]:
        """用单只标的快照测试连通性与 Key 有效性。"""
        data = self.get_data("/api/a-share/prices/snapshot", {"thscodes": thscode})
        items = data.get("item") or []
        return {"ok": True, "timestamp": data.get("timestamp"), "sample": items[0] if items else None}

    def fetch_tickers_list(self, asset_type: str = "a-share", page_size: int = 2000) -> List[Dict[str, Any]]:
        """分页拉取全量标的列表（含上市日期）。"""
        rows: List[Dict[str, Any]] = []
        offset = 0
        while True:
            data = self.get_data("/api/meta/tickers/list", {"asset_type": asset_type, "limit": page_size, "offset": offset})
            batch = data.get("item") or []
            rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size
        return rows

    def fetch_prices_snapshot(self, thscodes: Iterable[str], chunk_size: int = 100) -> List[Dict[str, Any]]:
        codes = list(dict.fromkeys(thscodes))
        out: List[Dict[str, Any]] = []
        for i in range(0, len(codes), chunk_size):
            batch = codes[i : i + chunk_size]
            data = self.get_data("/api/a-share/prices/snapshot", {"thscodes": ",".join(batch)})
            out.extend(data.get("item") or [])
        return out

    def fetch_valuations_snapshot(self, thscodes: Iterable[str], chunk_size: int = 100) -> List[Dict[str, Any]]:
        codes = list(dict.fromkeys(thscodes))
        out: List[Dict[str, Any]] = []
        for i in range(0, len(codes), chunk_size):
            batch = codes[i : i + chunk_size]
            data = self.get_data("/api/a-share/valuations/snapshot", {"thscodes": ",".join(batch)})
            out.extend(data.get("item") or [])
        return out

    def fetch_financial_batch(
        self,
        stmt_kind: str,
        thscodes: Iterable[str],
        period: str = "annual",
        limit: int = 4,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量拉取三大报表（stmt_kind: income-statements / balance-sheets / cash-flow-statements），每批最多 10 只。"""
        codes = list(dict.fromkeys(thscodes))
        result: Dict[str, List[Dict[str, Any]]] = {}
        endpoint = f"/api/a-share/financials/{stmt_kind}-batch"
        for i in range(0, len(codes), 10):
            batch = codes[i : i + 10]
            data = self.get_data(endpoint, {"thscodes": ",".join(batch), "period": period, "limit": limit})
            for group in data.get("item") or []:
                thsc = group.get("thscode")
                if thsc:
                    result[thsc] = group.get("item") or []
        return result

    def fetch_financial_indicators(self, thscode: str, report: str) -> Dict[str, Optional[float]]:
        """拉取单股单报告期官方五维财务指标，展平为 {index_id: float|None}。"""
        data = self.get_data("/api/a-share/financials/indicators", {"thscode": thscode, "report": report})
        flat: Dict[str, Optional[float]] = {}
        for ab in data.get("abilities") or []:
            for ind in ab.get("indicators") or []:
                idx_id = ind.get("index_id")
                val = ind.get("value")
                if idx_id:
                    try:
                        flat[idx_id] = float(val) if val is not None else None
                    except (TypeError, ValueError):
                        flat[idx_id] = None
        return flat

    def fetch_adjustment_factors(self, thscode: str) -> List[Dict[str, Any]]:
        """拉取单股历史除权除息分红事件流（按 ex_date_ms 降序）。"""
        data = self.get_data("/api/a-share/corporate-actions/adjustment-factors", {"thscode": thscode})
        return data.get("item") or []

    def fetch_index_constituents(self, thscode: str) -> List[Dict[str, Any]]:
        """拉取单个指数成分股列表。"""
        data = self.get_data("/api/a-share-index/constituents/ths-stock-list", {"thscode": thscode})
        return data.get("item") or []

    def fetch_prices_snapshot_with_ts(self, thscodes: Iterable[str], chunk_size: int = 100) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        codes = list(dict.fromkeys(thscodes))
        out: List[Dict[str, Any]] = []
        max_ts: Optional[int] = None
        for i in range(0, len(codes), chunk_size):
            batch = codes[i : i + chunk_size]
            data = self.get_data("/api/a-share/prices/snapshot", {"thscodes": ",".join(batch)})
            ts = data.get("timestamp")
            if isinstance(ts, (int, float)):
                max_ts = int(ts) if max_ts is None else max(max_ts, int(ts))
            out.extend(data.get("item") or [])
        return out, max_ts

    def fetch_prices_historical(
        self, thscode: str, start_ms: int, end_ms: int, adjust: str = "forward"
    ) -> List[Dict[str, Any]]:
        """拉取单股日 K（跨度<=10年，adjust: forward/backward/none）。"""
        data = self.get_data(
            "/api/a-share/prices/historical",
            {"thscode": thscode, "interval": "1d", "start": int(start_ms), "end": int(end_ms), "adjust": adjust},
        )
        return data.get("item") or []

    def fetch_prices_historical_batch(
        self, thscodes: Iterable[str], start_ms: int, end_ms: int, adjust: str = "forward"
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量拉取日 K（每次最多 10 只，较单股端点更稳且省额度）。"""
        codes = list(dict.fromkeys(thscodes))
        result: Dict[str, List[Dict[str, Any]]] = {}
        for i in range(0, len(codes), 10):
            batch = codes[i : i + 10]
            data = self.get_data(
                "/api/a-share/prices/historical-batch",
                {"thscodes": ",".join(batch), "interval": "1d", "start": int(start_ms), "end": int(end_ms), "adjust": adjust},
            )
            for grp in data.get("item") or []:
                thsc = grp.get("thscode")
                if thsc:
                    result[thsc] = grp.get("item") or []
        return result
