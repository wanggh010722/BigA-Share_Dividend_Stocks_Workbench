"""检测同花顺官方 Financial-API（扶摇）凭据与连通性。"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fuyao_client import FuyaoClient, mask_key_status


def main() -> None:
    status = mask_key_status()
    print(f"Base URL: {status['base_url']}")
    print(f"Key Configured: {status['configured']} (source: {status['source']})")
    if not status["configured"]:
        print("[提示] 请前往 https://fuyao.aicubes.cn/admin/ 免费申请 API Key，")
        print("       并设为 Windows 用户环境变量 HITHINK_FINANCE_API_KEY 或写入项目根目录 .env.local。")
        sys.exit(1)

    client = FuyaoClient()
    res = client.test_connection("600519.SH")
    print(f"[OK] 连接成功，返回时间 ms={res['timestamp']}，样本={res['sample']}")


if __name__ == "__main__":
    main()
