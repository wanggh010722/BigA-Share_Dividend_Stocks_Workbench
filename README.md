# 大A攒股收息工作台

面向 A 股长期红利投资与攒股收息策略的本地研究、五维筛选、排雷与复投管理工作台。

## 数据源配置（双引擎架构）

1. **主数据源：同花顺官方 Financial-API（扶摇 `fuyao.aicubes.cn`）**
   - 官方仓库：`https://github.com/Hithink-Tech-Org/Financial-API`（MIT 协议）。
   - 前往 `https://fuyao.aicubes.cn/admin/` 使用同花顺账号免费签发 API Key。
   - 安全配置方式（任选其一，勿将 Key 写入代码或提交 Git）：
     - 推荐：设置为 Windows 用户环境变量 `HITHINK_FINANCE_API_KEY`；
     - 本地：在网页版侧边栏「同花顺官方数据源配置」填入（自动验证并写入被 `.gitignore` 忽略的项目根目录 `.env.local`）。
   - 检测连接：`.\.venv\Scripts\python.exe scripts/check_fuyao.py`
   - 公开接口边界：扶摇 REST 接口提供行情快照、估值（PE/PB/PS/PCF）、三大报表批量接口、财务指标与已除权除息分红事件流，但不直接提供总市值、派息率与归属年度；纯扶摇模式下按最近完整年报 `归母净利润 / 基本EPS` 反推估算并标明口径。

2. **备用数据源：AkShare（未配置 Key 时自动回退）**
   - 采用新浪全 A 实时行情、东财个股估值（含真实总市值）、同花顺历史分红明细（按归属年度合并中报/三季报/年报派息率与分红总额）、新浪财务指标与年报现金流量表、中债 10Y 国债收益率曲线。

## 快速开始 (Windows)

```powershell
# 1. 初始化 SQLite 本地数仓与示例持仓（若首次使用）
.\.venv\Scripts\python.exe scripts/init_db.py

# 2. 更新数据、五维打分并导出宋体(SimSun) Excel 看板
.\.venv\Scripts\python.exe scripts/run_pipeline.py --mode watchlist --source auto
# 可选模式：
#   --mode watchlist   更新 60 只核心红利池
#   --mode index       叠加中证红利(000922) + 红利低波(H30269)并纳入打分导出
#   --mode full_a      按市值门槛初筛全 A 扩展扫描池（可用 --full-a-limit 控制上限）
#   --mode offline     仅用本地数仓重算并导出

# 3. 启动本地网页版看板（默认 http://localhost:8501）
.\.venv\Scripts\python.exe -m streamlit run app/dashboard.py --server.port 8501
```

也可以直接双击根目录下的 `一键更新数据.bat` 和 `启动工作台.bat`。

## 关键口径说明

- **股息率**：优先统计近 365 天实际已除权现金分红（过滤董事会预案/未实施记录），避免年报前误漏上年年报分红；无近期除权记录时按规则回退并标注 `dividend_basis`。
- **ROE**：严格取完整年报（`12-31`）加权 ROE 与近 3 年均值，避免未年化季报 ROE 误判银行股。
- **排雷与金融股处理**：非金融股核查超高股息、派息透支、净利润下滑、FCF/分红覆盖率与资产负债率；银行/保险不适用资产负债率与传统 FCF 红线，现金流维度结合派息留存余地与 ROE 综合打分。
- **Excel 导出**：所有表头与正文统一使用宋体（`SimSun`）及中文列名。
- **示例持仓提示**：`data/portfolio_template.csv` 为示例数据，请在网页版「个人攒股收息台账」中替换为个人真实持仓与分红流水。

以上工具输出仅用于研究与指标筛查，不构成投资建议。
