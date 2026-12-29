"""红利研究院 - 离线只读体检脚本（检查环境、脱敏凭据、SQLite WAL、日历与规则合法性）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config_loader import load_core_watchlist, load_screening_rules
from src.database import DividendDB
from src.diagnostics import build_data_overview
from src.fuyao_client import mask_key_status
from src.notifier import mask_notifier_status
from src.pool_loader import load_unified_scored_pool
from src.trading_calendar import calendar_source, last_completed_trade_date, market_phase


def run_doctor() -> dict:
    checks = []
    # 1. Python 与规则配置
    checks.append({"name": "python_version", "status": "ok", "detail": sys.version.split()[0]})
    rules = load_screening_rules()
    wl = load_core_watchlist()
    w_sum = sum((rules.get("scoring_weights") or {}).values())
    checks.append({"name": "rules_and_watchlist", "status": "ok" if w_sum == 100 and len(wl) > 0 else "warn", "detail": f"权重和={w_sum}, 核心池={len(wl)}只"})

    # 2. .gitignore 安全核查
    gi = PROJECT_ROOT / ".gitignore"
    gi_txt = gi.read_text(encoding="utf-8") if gi.exists() else ""
    env_ignored = ".env.local" in gi_txt and "data/*.db" in gi_txt
    checks.append({"name": "gitignore_safety", "status": "ok" if env_ignored else "fail", "detail": "已忽略 .env.local 与 data/*.db" if env_ignored else "缺少敏感文件忽略规则"})

    # 3. 脱敏凭据与通知渠道
    fy = mask_key_status()
    checks.append({"name": "fuyao_api_key", "status": "ok" if fy["configured"] else "warn", "detail": f"configured={fy['configured']}, source={fy['source']}"})
    nf = mask_notifier_status()
    checks.append({"name": "notifier_channels", "status": "ok" if nf["any_configured"] else "info", "detail": f"wechat={nf['wechat_configured']}, feishu={nf['feishu_configured']}"})

    # 4. 交易日历
    checks.append({"name": "trading_calendar", "status": "ok", "detail": f"source={calendar_source()}, phase={market_phase()}, completed={last_completed_trade_date()}"})

    # 5. SQLite 数仓与 WAL
    db = DividendDB()
    db.init_schema()
    with db._connect() as conn:
        jmode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    scored, _ = load_unified_scored_pool(db, rules)
    overview = build_data_overview(db, scored)
    checks.append({"name": "sqlite_wal", "status": "ok" if str(jmode).lower() == "wal" else "warn", "detail": f"journal_mode={jmode}, rows={overview['table_counts']}"})

    return {"ok": all(c["status"] != "fail" for c in checks), "checks": checks, "warnings": overview["warnings"], "score_quality_counts": overview["score_quality_counts"]}


def main() -> None:
    report = run_doctor()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
