/* 红利研究院 V5 - 资深研究员版「个股深度透视」完整视图（含 K线、瀑布、杜邦、压力测试、同行对比、笔记与单股导出） */
(function () {
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, suffix = "", dec = 2) => (v == null || Number.isNaN(Number(v)) ? "-" : Number(v).toFixed(dec) + suffix);
  const fSign = (v, suffix = "%", dec = 2) => {
    if (v == null || Number.isNaN(Number(v))) return "-";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(dec) + suffix;
  };

  const klineOpts = { adjust: "forward", freq: "daily", range: "1y", showMA: true, showBuyLine: true, showDiv: true };

  function renderDetailPro(root, state, detail, helpers) {
    const { sigHtml, scorePill, badges, renderPctMatrix } = window.DividendPages;
    const v4 = window.DividendV4Pages;
    const allOpts = state.watchlist || [];
    const s = detail && detail.stock;
    const deep = (detail && detail.deep) || {};
    const note = (detail && detail.note) || {};
    const isFin = !!deep.is_financial;
    const activeTab = state.detailTab || "all";

    root.innerHTML = `
      <div class="card" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-sm btn-default" id="dtBackBtn">← 返回核心红利池</button>
          <select id="dtSelect" class="ctrl-select" style="height:30px;min-width:220px;">
            ${allOpts.map((r) => `<option value="${esc(r.code)}" ${s && r.code === s.code ? "selected" : ""}>${esc(r.code)} ${esc(r.name)}（${esc(r.sector)}）</option>`).join("")}
          </select>
          ${s ? `${badges(s)} ${sigHtml(s.action_signal)} ${scorePill(s.score, s.score_coverage)}` : ""}
        </div>
        ${s ? `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span style="font-size:11px;color:#64748b;margin-right:4px;">行情 ${esc(s.trade_date || "-")} · ${esc(s.latest_report_period || "-")}</span>
          <a href="/api/stock/${esc(s.code)}/export?format=md" class="btn btn-sm btn-default">导出Markdown研报</a>
          <a href="/api/stock/${esc(s.code)}/export?format=xlsx" class="btn btn-sm btn-outline-blue">导出宋体Excel底稿</a>
        </div>` : ""}
      </div>
      ${!s ? '<div class="loading-box">正在加载个股深度研究数据包…</div>' : `
      <div class="card" style="padding:0 14px;">
        <div class="sub-tabs" style="margin-bottom:0;border-bottom:none;">
          ${[["all", "全景研究视图"], ["kline", "K线与分位"], ["fin", "现金流与杜邦"], ["val", "估值与压力测试"], ["peer", "同行与核查"], ["note", "研究员笔记与公告"]].map(([k, lbl]) =>
            `<button class="sub-tab ${activeTab === k ? "active" : ""}" data-dtab="${k}">${lbl}</button>`
          ).join("")}
        </div>
      </div>

      ${(activeTab === "all" || activeTab === "kline") ? renderKlineSection(s, deep, renderPctMatrix) : ""}
      ${(activeTab === "all") ? renderBriefSection(deep.diagnosis_brief) : ""}
      ${(activeTab === "all" || activeTab === "fin") ? renderFinancialSection(deep, isFin) : ""}
      ${(activeTab === "all" || activeTab === "val") ? renderValuationSection(deep) : ""}
      ${(activeTab === "all" || activeTab === "peer") ? renderPeerSection(deep.peer_comparison, s, v4, helpers) : ""}
      ${(activeTab === "all" || activeTab === "note") ? renderNoteAndNoticeSection(s, note, detail, v4) : ""}
      `}`;

    bindEvents(root, state, detail, helpers);
  }

  function renderKlineSection(s, deep, renderPctMatrix) {
    const ret5 = deep.return_drawdown_5y || {};
    return `
      <div class="card">
        <div class="table-head-bar" style="padding:0 0 8px 0;margin-bottom:8px;">
          <span class="table-title">交互式红利 K 线图（蜡烛图 + 均线 + 除权派息标 + 成交量与回撤副图）</span>
          <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
            <div class="pill-group">
              ${[["forward", "前复权"], ["none", "不复权"]].map(([k, l]) => `<button class="pill ${klineOpts.adjust === k ? "active" : ""}" data-kadj="${k}">${l}</button>`).join("")}
            </div>
            <div class="pill-group">
              ${[["daily", "日K"], ["weekly", "周K"]].map(([k, l]) => `<button class="pill ${klineOpts.freq === k ? "active" : ""}" data-kfrq="${k}">${l}</button>`).join("")}
            </div>
            <div class="pill-group">
              ${[["60d", "60日"], ["1y", "1年"], ["3y", "3年"], ["5y", "5年"], ["all", "全部"]].map(([k, l]) => `<button class="pill ${klineOpts.range === k ? "active" : ""}" data-krng="${k}">${l}</button>`).join("")}
            </div>
            <label class="chk-label"><input type="checkbox" id="kChkMA" ${klineOpts.showMA ? "checked" : ""}/>均线</label>
            <label class="chk-label"><input type="checkbox" id="kChkDiv" ${klineOpts.showDiv ? "checked" : ""}/>除权标</label>
            <label class="chk-label"><input type="checkbox" id="kChkBuy" ${klineOpts.showBuyLine ? "checked" : ""}/>买点线</label>
          </div>
        </div>
        <div id="dtKlineBox"><div style="padding:36px;text-align:center;color:#94a3b8;font-size:12px;">正在加载 K 线数据…</div></div>
      </div>

      <div class="two-col">
        <div class="card">
          <div class="table-title" style="margin-bottom:8px;">历史分位矩阵与 5 年含息收益解剖</div>
          ${renderPctMatrix(s)}
          <div class="mini-ext-grid" style="margin-top:8px;">
            <div class="mini-ext"><div class="l">5年含息年化</div><div class="v num" style="color:${(ret5.cagr_fwd_pct || 0) >= 0 ? "#8f2633" : "#15803d"}">${fSign(ret5.cagr_fwd_pct)}</div></div>
            <div class="mini-ext"><div class="l">5年纯价年化</div><div class="v num">${fSign(ret5.cagr_price_pct)}</div></div>
            <div class="mini-ext"><div class="l">股息复利贡献</div><div class="v num" style="color:#15803d">${fSign(ret5.div_cagr_contrib_pct)}</div></div>
            <div class="mini-ext"><div class="l">股息占总回报</div><div class="v num">${fmt(ret5.div_share_of_total_pct, "%", 1)}</div></div>
            <div class="mini-ext"><div class="l">5年最大回撤</div><div class="v num" style="color:#b43c1a">${fmt(ret5.max_dd_5y_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">回撤修复天数</div><div class="v num">${ret5.dd_recovery_days != null ? ret5.dd_recovery_days + "日" : esc(ret5.dd_recovery_date || "-")}</div></div>
            <div class="mini-ext"><div class="l">5年波动率</div><div class="v num">${fmt(ret5.vol_5y_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">5年夏普比</div><div class="v num">${fmt(ret5.sharpe_5y, "", 2)}</div></div>
          </div>
          ${ret5.available ? `<div style="font-size:11px;color:#6b5e5d;margin-top:6px;">最大回撤区间：${esc(ret5.dd_peak_date)} 至 ${esc(ret5.dd_trough_date)} ｜ 修复：${esc(ret5.dd_recovery_date)} ｜ 区间 ${esc(ret5.start_date)} ~ ${esc(ret5.end_date)}（${ret5.trading_days} 日）</div>` : ""}
        </div>
        <div class="card">
          <div class="chart-title"><span>近5年不复权股价 vs 历史参考股息率通道</span><span class="chart-legend"><span style="color:#8f2633">— 股价</span><span style="color:#b8860b">-- 股息率</span></span></div>
          <div id="dtDualChart"></div>
          <div style="margin-top:10px;">
            <div class="chart-title"><span>五维得分拆解（总分 ${fmt(s.score, "", 1)}，有效 ${esc(s.score_coverage || "5/5")}，扣分 ${fmt(s.red_flag_penalty, "", 1)}）</span></div>
            <div id="dtDimBars"></div>
          </div>
        </div>
      </div>`;
  }

  function renderBriefSection(brief) {
    if (!brief) return "";
    const li = (arr, empty) => (arr && arr.length ? `<ul class="pro-ul">${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<div style="color:#94a3b8;font-size:12px;">${empty}</div>`);
    return `<div class="pro-three-col">
      <div class="card pro-box ok"><div class="table-title" style="color:#166534;margin-bottom:6px;">核心支撑证据（observed）</div>${li(brief.strengths, "暂无显著定量亮点")}</div>
      <div class="card pro-box risk"><div class="table-title" style="color:#a34e10;margin-bottom:6px;">反例与隐性风险（observed）</div>${li(brief.counter_examples, "暂未检出额外定量反例")}</div>
      <div class="card pro-box"><div class="table-title" style="margin-bottom:6px;">财报跟踪核查清单</div>${li(brief.watch_checklist, "暂无清单")}</div>
    </div>`;
  }

  function renderFinancialSection(deep, isFin) {
    const wf = deep.cashflow_waterfall || [];
    const dp = deep.dupont_quality || [];
    const cyc = deep.dividend_cycle || [];
    return `
      <div class="two-col">
        <div class="card">
          <div class="chart-title"><span>${isFin ? "近4年营收、归母净利与估算分红（亿元）" : "近4年 OCF / CAPEX / FCF / 估算分红（亿元）"}</span><span class="chart-legend"><span style="color:#8f2633">■ ${isFin ? "营收" : "OCF"}</span><span style="color:#c59b52">■ ${isFin ? "净利" : "FCF"}</span><span style="color:#15803d">■ 分红</span></span></div>
          <div id="dtWfChart"></div>
        </div>
        <div class="card">
          <div class="chart-title"><span>近10年归属财年分红周期（橙柱=较上年降息）</span><span class="chart-legend"><span style="color:#8f2633">■ 每股分红</span><span style="color:#b45309">-- 派息率</span></span></div>
          <div id="dtCycleChart"></div>
        </div>
      </div>

      <div class="card table-card">
        <div class="table-head-bar"><span class="table-title">${isFin ? "金融专属：盈利增速剪刀差与内生资本留存审计" : "现金流与分红覆盖瀑布（单位：亿元）"}</span></div>
        <div class="table-wrap"><table class="data-table">
          ${isFin ? `<thead><tr><th>财年</th><th class="ta-r">营收(亿)</th><th class="ta-r">营收YoY</th><th class="ta-r">归母净利(亿)</th><th class="ta-r">净利YoY</th><th class="ta-r">官方ROE</th><th class="ta-r">扣非ROE</th><th class="ta-r">派息率</th><th class="ta-r">内生资本留存率</th><th class="ta-r">估算分红(亿)</th></tr></thead>
          <tbody>${wf.map((r) => `<tr><td class="num">${r.fiscal_year}</td><td class="ta-r num">${fmt(r.rev_bn)}</td><td class="ta-r num">${fSign(r.rev_yoy_pct, "%", 1)}</td><td class="ta-r num">${fmt(r.np_bn)}</td><td class="ta-r num">${fSign(r.np_yoy_pct, "%", 1)}</td><td class="ta-r num">${fmt(r.official_wroe_pct, "%")}</td><td class="ta-r num">${fmt(r.deduct_wroe_pct, "%")}</td><td class="ta-r num">${fmt(r.payout_pct, "%", 1)}</td><td class="ta-r num" style="font-weight:600">${fmt(r.retained_capital_rate_pct, "%")}</td><td class="ta-r num">${fmt(r.div_total_bn)}</td></tr>`).join("")}</tbody>`
          : `<thead><tr><th>财年</th><th class="ta-r">OCF</th><th class="ta-r">CAPEX</th><th class="ta-r">CAPEX/OCF</th><th class="ta-r">FCF</th><th class="ta-r">估算分红</th><th class="ta-r">派息后余量</th><th class="ta-r">FCF/分红</th><th class="ta-r">投资CF</th><th class="ta-r">筹资CF</th><th class="ta-r">账面现金</th><th class="ta-r">现金垫(年)</th></tr></thead>
          <tbody>${wf.map((r) => `<tr><td class="num">${r.fiscal_year}</td><td class="ta-r num">${fmt(r.ocf_bn)}</td><td class="ta-r num">${fmt(r.capex_bn)}</td><td class="ta-r num">${fmt(r.capex_to_ocf_pct, "%", 1)}</td><td class="ta-r num">${fmt(r.fcf_bn)}</td><td class="ta-r num">${fmt(r.div_total_bn)}</td><td class="ta-r num" style="font-weight:600;color:${(r.fcf_surplus_bn || 0) < 0 ? "#b43c1a" : "#166534"}">${fSign(r.fcf_surplus_bn, "")}</td><td class="ta-r num">${fmt(r.fcf_to_div, "x")}</td><td class="ta-r num">${fmt(r.invest_cf_bn)}</td><td class="ta-r num">${fmt(r.finance_cf_bn)}</td><td class="ta-r num">${fmt(r.cash_bn)}</td><td class="ta-r num">${fmt(r.cash_cov_yrs, "年", 1)}</td></tr>`).join("")}</tbody>`}
        </table></div>
      </div>

      <div class="card table-card">
        <div class="table-head-bar"><span class="table-title">杜邦三因子拆解与盈利含金量（${esc(deep.dupont_driver || "-")}）</span></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>财年</th><th class="ta-r">ROE</th><th class="ta-r">扣非ROE</th><th class="ta-r">非经差</th><th class="ta-r">归母净利率</th><th class="ta-r">资产周转率</th><th class="ta-r">权益乘数</th>${isFin ? "" : '<th class="ta-r">毛利率</th><th class="ta-r">三费+研发率</th><th class="ta-r">净现比</th><th class="ta-r">应收/营收</th><th class="ta-r">利息保障</th>'}<th class="ta-r">负债率</th></tr></thead>
          <tbody>${dp.map((r) => `<tr><td class="num">${r.fiscal_year}</td><td class="ta-r num" style="font-weight:600">${fmt(r.roe_pct, "%")}</td><td class="ta-r num">${fmt(r.deduct_roe_pct, "%")}</td><td class="ta-r num">${fSign(r.roe_non_recurring_gap_pct, "%")}</td><td class="ta-r num">${fmt(r.net_margin_pct, "%")}</td><td class="ta-r num">${fmt(r.asset_turnover, "", 3)}</td><td class="ta-r num">${fmt(r.equity_multiplier, "x")}</td>${isFin ? "" : `<td class="ta-r num">${fmt(r.gross_margin_pct, "%")}</td><td class="ta-r num">${fmt(r.opex_ratio_pct, "%")}</td><td class="ta-r num" style="color:${r.ocf_to_np != null && r.ocf_to_np < 0.8 ? "#b43c1a" : "#166534"};font-weight:600">${fmt(r.ocf_to_np, "x")}</td><td class="ta-r num">${fmt(r.ar_to_rev_pct, "%", 1)}</td><td class="ta-r num">${fmt(r.interest_coverage, "x", 1)}</td>`}<td class="ta-r num">${fmt(r.debt_ratio_pct, "%", 1)}</td></tr>`).join("")}</tbody>
        </table></div>
      </div>`;
  }

  function renderValuationSection(deep) {
    const vs = deep.valuation_stress || {};
    const rev = vs.reverse_targets || [];
    const tax = vs.after_tax_table || [];
    const shocks = vs.stress_profit_shocks || [0, -10, -20, -30];
    const smat = vs.stress_matrix || [];
    return `
      <div class="two-col">
        <div class="card table-card">
          <div class="table-head-bar"><span class="table-title">目标股息率反推目标价矩阵</span></div>
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>估值锚情景</th><th class="ta-r">目标息率</th><th class="ta-r">财年DPS目标价</th><th class="ta-r">距现价空间</th><th class="ta-r">3年平滑价</th><th>状态</th></tr></thead>
            <tbody>${rev.map((r) => `<tr><td>${esc(r.scenario)}</td><td class="ta-r num">${fmt(r.target_yield_pct, "%")}</td><td class="ta-r num" style="font-weight:600">${fmt(r.target_price_fy)}</td><td class="ta-r num" style="color:${r.gap_to_price_pct >= 0 ? "#166534" : "#6b5e5d"}">${fSign(r.gap_to_price_pct, "%", 1)}</td><td class="ta-r num">${fmt(r.target_price_3y_smooth)}</td><td><span class="${r.gap_to_price_pct >= 0 ? "st-pass" : "st-miss"}">${esc(r.status)}</span></td></tr>`).join("")}</tbody>
          </table></div>
        </div>
        <div class="card table-card">
          <div class="table-head-bar"><span class="table-title">双变量红利压力测试（假设情景，橙底=跌破目标买点）</span></div>
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>派息率假设</th>${shocks.map((sh) => `<th class="ta-c">盈利 ${sh === 0 ? "不变" : sh + "%"}</th>`).join("")}</tr></thead>
            <tbody>${smat.map((row) => `<tr><td>${esc(row.payout_label)} <span class="code-sub">(${row.assumed_payout_pct}%)</span></td>${row.cells.map((c) => `<td class="ta-c num" style="background:${c.below_target ? "#fef2ee" : "#eef7f1"};color:${c.below_target ? "#b43c1a" : "#166534"};font-weight:600;">${c.implied_yield_pct.toFixed(2)}%<div style="font-size:10px;font-weight:400;opacity:0.8">息差 ${fSign(c.spread_pct, "%")}</div></td>`).join("")}</tr>`).join("")}</tbody>
          </table></div>
          <div style="padding:8px 12px;border-top:1px solid #f1eceb;">
            <table class="data-table" style="font-size:11px;">
              <thead><tr><th>A股红利税口径</th><th class="ta-r">税率</th><th class="ta-r">税后股息率</th><th class="ta-r">相对10Y利差</th><th class="ta-r">静态回本(年)</th></tr></thead>
              <tbody>${tax.map((t) => `<tr><td>${esc(t.holding)}</td><td class="ta-r num">${t.tax_rate_pct}%</td><td class="ta-r num" style="font-weight:600">${fmt(t.net_yield_pct, "%")}</td><td class="ta-r num">${fSign(t.spread_vs_10y_pct, "%")}</td><td class="ta-r num">${fmt(t.payback_years, "年", 1)}</td></tr>`).join("")}</tbody>
            </table>
            <div style="font-size:11px;color:#6b5e5d;margin-top:4px;">${esc(vs.disclaimer || "")}</div>
          </div>
        </div>
      </div>`;
  }

  function renderPeerSection(peer, s, v4, helpers) {
    const ranks = (peer && peer.ranks) || [];
    const peers = (peer && peer.peers) || [];
    return `
      <div class="card">
        <div class="table-title" style="margin-bottom:8px;">同赛道横截面定位（${esc((peer && peer.sector) || "-")} · 共 ${(peer && peer.peer_count) || 0} 只红利股）</div>
        <div class="mini-ext-grid" style="grid-template-columns:repeat(auto-fill,minmax(145px,1fr));margin-bottom:10px;">
          ${ranks.map((rk) => `<div class="mini-ext" style="text-align:left;padding:7px 9px;">
            <div class="l">${esc(rk.label)}</div>
            <div class="v num">${fmt(rk.value, rk.suffix)} <span style="font-size:11px;color:#8f2633;">第${rk.rank}/${rk.total}名</span></div>
            <div style="font-size:10px;color:#6b5e5d;">中位数 ${fmt(rk.median, rk.suffix)}（${fSign(rk.diff_vs_median, rk.suffix)}）</div>
          </div>`).join("")}
        </div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>股票</th><th class="ta-r">现价</th><th class="ta-r">财年股息率</th><th class="ta-r">官方ROE</th><th class="ta-r">股息5Y分位</th><th class="ta-r">股价5Y分位</th><th class="ta-r">PE</th><th class="ta-r">PB</th><th class="ta-r">3年FCF/分红</th><th class="ta-r">1Y波动率</th><th class="ta-c">五维分</th></tr></thead>
          <tbody>${peers.map((p) => `<tr style="${p.is_current ? "background:#faf0f1;font-weight:600;" : ""}" data-peer="${esc(p.code)}">
            <td><span class="stock-link">${esc(p.name)}</span><span class="code-sub num">${esc(p.code)}</span>${p.is_current ? '<span class="tag-mini t-tier">本股</span>' : ""}</td>
            <td class="ta-r num">${fmt(p.price)}</td><td class="ta-r num">${fmt(p.dy_fy_pct, "%")}</td>
            <td class="ta-r num">${fmt(p.official_roe_pct, "%")}</td><td class="ta-r num">${fmt(p.dy_pct_rank_5y, "%", 1)}</td>
            <td class="ta-r num">${fmt(p.px_pct_rank_5y, "%", 1)}</td><td class="ta-r num">${fmt(p.pe_ttm)}</td>
            <td class="ta-r num">${fmt(p.pb)}</td><td class="ta-r num">${fmt(p.fcf_3y_to_div_3y, "x")}</td>
            <td class="ta-r num">${fmt(p.vol_1y_pct, "%")}</td><td class="ta-c num">${fmt(p.score, "", 1)}</td>
          </tr>`).join("")}</tbody>
        </table></div>
      </div>
      ${v4 ? v4.renderRuleChecksCard(s.filter_checks) : ""}`;
  }

  function renderNoteAndNoticeSection(s, note, detail, v4) {
    return `
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <span class="table-title">研究员底稿笔记（持久化至本地 SQLite，保存后自动联动 K 线买点线与压力测试）</span>
          <span id="noteSavedAt" style="font-size:11px;color:#6b5e5d;">${note.updated_at ? `上次保存：${esc(note.updated_at)}` : "尚未保存"}</span>
        </div>
        <div class="form-row" style="margin-top:0;margin-bottom:8px;">
          <label class="group-label">研究立场：</label>
          <select id="noteStance" class="ctrl-select" style="height:30px;">
            ${["", "重点跟踪-可建仓", "持有收息", "观望等回调", "暂不考虑/排雷"].map((v) => `<option value="${esc(v)}" ${note.stance === v ? "selected" : ""}>${v || "未设置"}</option>`).join("")}
          </select>
          <label class="group-label" style="margin-left:10px;">个人目标买点股息率(%)：</label>
          <input id="noteTargetDy" type="number" step="0.1" class="text-input" style="min-width:110px;width:110px;height:30px;" placeholder="如 4.5" value="${note.custom_target_yield != null ? esc(note.custom_target_yield) : ""}" />
          <button class="btn btn-sm btn-primary" id="btnSaveNote">保存底稿并重算买点</button>
          <span id="noteMsg" style="font-size:12px;color:#166534;"></span>
        </div>
        <div class="pro-three-col">
          <div><label class="group-label">核心护城河与逻辑</label><textarea id="noteThesis" class="note-ta" placeholder="默认参考：${esc(s.business_moat || "")}">${esc(note.thesis || "")}</textarea></div>
          <div><label class="group-label">证伪条件（触发即减仓/退出）</label><textarea id="noteFalsi" class="note-ta" placeholder="例如：连续两季扣非净利下滑超15%或分红承诺下调">${esc(note.falsification || "")}</textarea></div>
          <div><label class="group-label">跟踪催化与待核实事项</label><textarea id="noteCata" class="note-ta" placeholder="例如：水电来水、煤价长协、回购增持或中期分红">${esc(note.catalysts || "")}</textarea></div>
        </div>
      </div>
      <div class="two-col">
        ${v4 ? v4.renderAnnouncementBox(detail.announcements, s.code) : ""}
        ${v4 ? v4.renderTimelineCard(detail.timeline) : ""}
      </div>
      <div class="card table-card">
        <div class="table-head-bar"><span class="table-title">历史现金分红明细（共 ${(detail.dividends || []).length} 条）</span></div>
        <div class="table-wrap" style="max-height:280px;overflow-y:auto;">
          <table class="data-table">
            <thead><tr><th>归属年</th><th>除权除息日</th><th class="ta-r">每股分红(元)</th><th class="ta-r">单期派息率</th><th>方案说明</th></tr></thead>
            <tbody>${(detail.dividends || []).map((d) => `<tr><td class="num">${esc(d.report_year)}</td><td class="num">${esc(d.ex_dividend_date || "-")}</td><td class="ta-r num">${fmt(d.cash_div_per_share, "", 4)}</td><td class="ta-r num">${fmt(d.payout_ratio_pct, "%")}</td><td>${esc(d.plan_desc || "-")}</td></tr>`).join("")}</tbody>
          </table>
        </div>
      </div>`;
  }

  async function loadAndDrawKline(root, code) {
    const box = root.querySelector("#dtKlineBox");
    if (!box) return;
    const url = `/api/stock/${code}/kline?adjust=${klineOpts.adjust}&freq=${klineOpts.freq}&range=${klineOpts.range}`;
    const r = await fetch(url);
    if (!r.ok) { box.innerHTML = '<div style="padding:28px;text-align:center;color:#b43c1a;">K线接口加载失败</div>'; return; }
    const data = await r.json();
    window.DividendKline.renderKlineChart(box, data, klineOpts);
  }

  function bindEvents(root, state, detail, helpers) {
    const s = detail && detail.stock;
    root.querySelector("#dtBackBtn").onclick = () => helpers.goPage("pool");
    root.querySelector("#dtSelect").onchange = (e) => helpers.openDetail(e.target.value);
    root.querySelectorAll("[data-dtab]").forEach((b) => { b.onclick = () => { state.detailTab = b.dataset.dtab; renderDetailPro(root, state, detail, helpers); }; });
    root.querySelectorAll("[data-peer]").forEach((tr) => { tr.onclick = () => helpers.openDetail(tr.dataset.peer); });
    if (!s) return;

    // 渲染图表
    if (root.querySelector("#dtKlineBox")) loadAndDrawKline(root, s.code);
    if (root.querySelector("#dtDualChart")) window.DividendCharts.renderDualAxisChart(root.querySelector("#dtDualChart"), detail.price_series, { width: 520, height: 195 });
    if (root.querySelector("#dtDimBars")) window.DividendCharts.renderFiveDimBars(root.querySelector("#dtDimBars"), s);
    if (root.querySelector("#dtWfChart")) window.DividendProCharts.renderWaterfallChart(root.querySelector("#dtWfChart"), (detail.deep || {}).cashflow_waterfall, !!(detail.deep || {}).is_financial);
    if (root.querySelector("#dtCycleChart")) window.DividendProCharts.renderDividendCycleChart(root.querySelector("#dtCycleChart"), (detail.deep || {}).dividend_cycle);

    // K线切换控件
    root.querySelectorAll("[data-kadj]").forEach((b) => { b.onclick = () => { klineOpts.adjust = b.dataset.kadj; root.querySelectorAll("[data-kadj]").forEach((x) => x.classList.toggle("active", x.dataset.kadj === klineOpts.adjust)); loadAndDrawKline(root, s.code); }; });
    root.querySelectorAll("[data-kfrq]").forEach((b) => { b.onclick = () => { klineOpts.freq = b.dataset.kfrq; root.querySelectorAll("[data-kfrq]").forEach((x) => x.classList.toggle("active", x.dataset.kfrq === klineOpts.freq)); loadAndDrawKline(root, s.code); }; });
    root.querySelectorAll("[data-krng]").forEach((b) => { b.onclick = () => { klineOpts.range = b.dataset.krng; root.querySelectorAll("[data-krng]").forEach((x) => x.classList.toggle("active", x.dataset.krng === klineOpts.range)); loadAndDrawKline(root, s.code); }; });
    const cMA = root.querySelector("#kChkMA"), cDiv = root.querySelector("#kChkDiv"), cBuy = root.querySelector("#kChkBuy");
    if (cMA) cMA.onchange = (e) => { klineOpts.showMA = e.target.checked; loadAndDrawKline(root, s.code); };
    if (cDiv) cDiv.onchange = (e) => { klineOpts.showDiv = e.target.checked; loadAndDrawKline(root, s.code); };
    if (cBuy) cBuy.onchange = (e) => { klineOpts.showBuyLine = e.target.checked; loadAndDrawKline(root, s.code); };

    // 公告按需检查
    const btnNotice = root.querySelector("#btnCheckNotice");
    if (btnNotice) {
      btnNotice.onclick = async () => {
        btnNotice.disabled = true; btnNotice.textContent = "检索公告中…";
        try {
          const r = await fetch(`/api/stock/${s.code}/announcements`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ days: 90 }) });
          detail.announcements = await r.json();
          renderDetailPro(root, state, detail, helpers);
        } catch (err) { btnNotice.disabled = false; btnNotice.textContent = "重试检查公告"; }
      };
    }

    // 研究员笔记保存并刷新深度估值
    const btnNote = root.querySelector("#btnSaveNote");
    if (btnNote) {
      btnNote.onclick = async () => {
        const msg = root.querySelector("#noteMsg");
        msg.textContent = "保存中…";
        const body = {
          stance: root.querySelector("#noteStance").value,
          custom_target_yield: root.querySelector("#noteTargetDy").value.trim(),
          thesis: root.querySelector("#noteThesis").value,
          falsification: root.querySelector("#noteFalsi").value,
          catalysts: root.querySelector("#noteCata").value,
        };
        const r = await fetch(`/api/stock/${s.code}/note`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        const j = await r.json();
        if (j.ok) {
          delete state.detailCache[s.code];
          const fresh = await (await fetch(`/api/stock/${s.code}`)).json();
          state.detailCache[s.code] = fresh;
          renderDetailPro(root, state, fresh, helpers);
          const m2 = root.querySelector("#noteMsg");
          if (m2) m2.textContent = "已保存并重算目标买点与压力测试。";
        } else { msg.style.color = "#b43c1a"; msg.textContent = j.error || "保存失败"; }
      };
    }
  }

  window.DividendDetailPro = { renderDetailPro };
})();
