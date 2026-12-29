/* 红利研究院 - 次级页面与共享徽章/分位矩阵组件 */
(function () {
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function fmt(v, suffix = "", dec = 2) {
    return v == null || Number.isNaN(Number(v)) ? "-" : Number(v).toFixed(dec) + suffix;
  }
  function sigHtml(sig) {
    const s = String(sig || "");
    if (s.includes("击球区")) return '<span class="sig-pill sig-hit">击球区</span>';
    if (s.includes("预警")) return '<span class="sig-pill sig-warn">高息预警</span>';
    if (s.includes("观察")) return '<span class="sig-pill sig-watch">观察区</span>';
    return '<span class="sig-pill sig-wait">等待回调</span>';
  }
  function scorePill(v, coverage) {
    if (v == null || Number.isNaN(Number(v))) return '<span class="score-pill num sc-lo">缺</span>';
    const n = Number(v);
    const cls = n >= 70 ? "sc-hi" : n >= 55 ? "sc-mid" : "sc-lo";
    const cov = coverage && coverage !== "5/5" ? `<span class="cov-tag" title="有效评分维度">${esc(coverage)}</span>` : "";
    return `<span class="score-pill num ${cls}">${n.toFixed(1)}</span>${cov}`;
  }
  function badges(r) {
    const t = String(r.tier || "").split("-")[0];
    let h = r.in_core_pool === 0
      ? '<span class="tag-mini t-ext" title="双指数动态纳入">扩</span>'
      : (t ? `<span class="tag-mini t-tier">${esc(t)}</span>` : "");
    if (r.in_csi_div) h += '<span class="tag-mini t-csi" title="中证红利000922">红</span>';
    if (r.in_low_vol) h += '<span class="tag-mini t-lv" title="红利低波H30269">波</span>';
    if (String(r.div_freq_shift || "").includes("新增中期")) h += '<span class="tag-mini t-mid" title="当年新增中期分红">中</span>';
    if (Array.isArray(r.change_tags) && r.change_tags.length) h += `<span class="tag-mini t-chg" title="相对上期异动">${esc(r.change_tags[0])}</span>`;
    return h;
  }

  function pctBadge(val, isDividend) {
    if (val == null || Number.isNaN(Number(val))) return '<span style="color:#94a3b8">-</span>';
    const n = Number(val);
    // 股息率分位越高越便宜；股价分位越低越便宜
    const cheap = isDividend ? n >= 65 : n <= 35;
    const high = isDividend ? n <= 30 : n >= 70;
    const cls = cheap ? "pm-cheap" : high ? "pm-high" : "pm-mid";
    return `<span class="${cls} num">${n.toFixed(1)}%</span>`;
  }

  function renderPctMatrix(s) {
    return `<table class="pct-matrix">
      <thead><tr><th>历史分位</th><th>近1年</th><th>近3年</th><th>近5年</th></tr></thead>
      <tbody>
        <tr><td>股价分位 <span style="color:#94a3b8;font-weight:400">(前复权)</span></td><td>${pctBadge(s.px_pct_rank_1y, false)}</td><td>${pctBadge(s.px_pct_rank_3y, false)}</td><td>${pctBadge(s.px_pct_rank_5y, false)}</td></tr>
        <tr><td>股息率分位 <span style="color:#94a3b8;font-weight:400">(不复权)</span></td><td>${pctBadge(s.dy_pct_rank_1y, true)}</td><td>${pctBadge(s.dy_pct_rank_3y, true)}</td><td>${pctBadge(s.dy_pct_rank_5y, true)}</td></tr>
        <tr><td>PE分位 <span style="color:#94a3b8;font-weight:400">(参考)</span></td><td><span style="color:#94a3b8">-</span></td><td>${pctBadge(s.pe_pct_rank_3y, false)}</td><td>${pctBadge(s.pe_pct_rank_5y, false)}</td></tr>
      </tbody>
    </table>`;
  }

  function renderWarnings(root, state, helpers) {
    const wl = state.watchlist || [];
    const hardRows = wl.filter((r) => (r.red_flag_count || 0) > 0);
    const freqRows = wl.filter((r) => !String(r.div_freq_shift || "稳定").includes("稳定"));
    const watchRows = wl.filter((r) => (r.red_flag_count || 0) === 0 && ((r.watch_notes && r.watch_notes !== "-") || (r.profit_yoy_pct != null && r.profit_yoy_pct < -10)));
    const tab = state.warnTab || "hard";
    const rows = tab === "hard" ? hardRows : tab === "freq" ? freqRows : watchRows;

    root.innerHTML = `
      <div class="card">
        <div class="sub-tabs">
          <button class="sub-tab ${tab === "hard" ? "active" : ""}" data-wt="hard">硬红旗预警（${hardRows.length}只）</button>
          <button class="sub-tab ${tab === "freq" ? "active" : ""}" data-wt="freq">派息频次变动（${freqRows.length}只）</button>
          <button class="sub-tab ${tab === "watch" ? "active" : ""}" data-wt="watch">观察提示与利润承压（${watchRows.length}只）</button>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr>
              <th>股票简称 / 标签</th><th>赛道</th>
              <th class="ta-r">财年股息率</th><th class="ta-r">365天对照</th>
              <th class="ta-r">官方ROE</th><th class="ta-r">利润同比</th>
              <th class="ta-r">3年FCF/分红</th><th class="ta-r">1年最大回撤</th>
              <th class="ta-c">五维分</th><th>预警详情 / 观察提示</th>
            </tr></thead>
            <tbody>
              ${rows.map((r) => `<tr>
                <td><span class="stock-link" data-open="${esc(r.code)}">${esc(r.name)}</span><span class="code-sub num">${esc(r.code)}</span>${badges(r)}</td>
                <td>${esc(r.sector)}</td>
                <td class="ta-r num" style="font-weight:600">${fmt(r.dy_fy_pct, "%")}</td>
                <td class="ta-r num" style="color:#64748b">${fmt(r.dy_365d_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.official_roe_pct ?? r.roe_pct, "%")}</td>
                <td class="ta-r num" style="${(r.profit_yoy_pct || 0) < -15 ? "color:#c2410c;font-weight:600" : ""}">${fmt(r.profit_yoy_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.fcf_3y_to_div_3y, "x")}</td>
                <td class="ta-r num" style="color:#64748b">${fmt(r.max_dd_1y_pct, "%")}</td>
                <td class="ta-c">${scorePill(r.score)}</td>
                <td style="color:${tab === "hard" ? "#c2410c" : "#334155"}">${esc(tab === "hard" ? r.red_flags : tab === "freq" ? r.div_freq_shift : `${r.watch_notes !== "-" ? r.watch_notes : ""} ${r.profit_yoy_pct != null && r.profit_yoy_pct < -10 ? `(${r.latest_report_period || ""}利润${fmt(r.profit_yoy_pct, "%")})` : ""}`)}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
    root.querySelectorAll("[data-wt]").forEach((b) => { b.onclick = () => { state.warnTab = b.dataset.wt; helpers.rerender(); }; });
    root.querySelectorAll("[data-open]").forEach((el) => { el.onclick = () => helpers.openDetail(el.dataset.open); });
  }

  function renderDetail(root, state, detail, helpers) {
    const allOpts = state.watchlist || [];
    const s = detail && detail.stock;
    const isFin = s && /银行|保险|金融|农商|城商|证券|信托/.test(`${s.sector} ${s.name}`);

    root.innerHTML = `
      <div class="card" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <button class="btn btn-sm btn-default" id="dtBackBtn">← 返回核心红利池</button>
          <select id="dtSelect" class="ctrl-select" style="height:30px;min-width:220px;">
            ${allOpts.map((r) => `<option value="${esc(r.code)}" ${s && r.code === s.code ? "selected" : ""}>${esc(r.code)} ${esc(r.name)}（${esc(r.sector)}）</option>`).join("")}
          </select>
          ${s ? `${badges(s)} ${sigHtml(s.action_signal)} ${scorePill(s.score)}` : ""}
        </div>
        ${s ? `<span style="font-size:12px;color:#64748b">行情日期 ${esc(s.trade_date || "-")} · 报告期 ${esc(s.latest_report_period || "-")} · ${esc(s.dividend_basis || "-")}</span>` : ""}
      </div>
      ${!s ? '<div class="loading-box">正在加载个股深度数据…</div>' : `
      <div class="two-col">
        <div class="card">
          <div class="table-title" style="margin-bottom:8px;">历史分位矩阵（绿=相对便宜，橙=相对偏高）</div>
          ${renderPctMatrix(s)}
          <div class="mini-ext-grid" style="margin-top:8px;">
            <div class="mini-ext"><div class="l">股债息差</div><div class="v num">${fmt(s.dy_spread_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">3年平滑股息</div><div class="v num">${fmt(s.dy_3y_avg_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">1年波动率</div><div class="v num">${fmt(s.vol_1y_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">1年最大回撤</div><div class="v num">${fmt(s.max_dd_1y_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">距52周高点</div><div class="v num">${fmt(s.drawdown_52w_high_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">较52周低点</div><div class="v num">${fmt(s.rebound_52w_low_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">盈利收益率利差</div><div class="v num">${fmt(s.earnings_yield_spread_pct, "%")}</div></div>
            <div class="mini-ext"><div class="l">动态目标买点</div><div class="v num" style="color:#8f2633">${fmt(s.effective_target_yield_pct, "%")}</div></div>
          </div>
        </div>
        <div class="card">
          <div class="info-kv" style="grid-template-columns:repeat(2,1fr);">
            <div class="kv-box"><div class="k">财年股息率 / 365天对照</div><div class="v num">${fmt(s.dy_fy_pct, "%")} / ${fmt(s.dy_365d_pct, "%")}</div></div>
            <div class="kv-box"><div class="k">官方ROE / 扣非ROE</div><div class="v num">${fmt(s.official_roe_pct ?? s.roe_pct, "%")} / ${fmt(s.official_deduct_roe_pct, "%")}</div></div>
            <div class="kv-box"><div class="k">3年均FCF/分红 / 现金垫</div><div class="v num">${isFin ? "金融股不适用" : `${fmt(s.fcf_3y_to_div_3y, "x")} / ${fmt(s.cash_to_div_years, "年")}`}</div></div>
            <div class="kv-box"><div class="k">连红 / 5年DPS增速 / 不降息比</div><div class="v num">${s.consecutive_div_years ?? "-"}年 / ${fmt(s.dps_cagr_5y_pct, "%")} / ${fmt(s.dps_no_cut_ratio_5y, "%", 1)}</div></div>
          </div>
          <div style="margin-top:9px;font-size:12px;line-height:1.6;color:#334155;">
            <div><strong>核心逻辑：</strong>${esc(s.business_moat || "暂无记录")}</div>
            <div><strong>重点风险：</strong>${esc(s.key_risk_to_watch || "暂无记录")}</div>
            <div><strong>排雷诊断：</strong><span style="color:${(s.red_flag_count || 0) > 0 ? "#c2410c;font-weight:600" : "#047857"}">${esc(s.red_flags || "无明显红旗")}</span>${s.watch_notes && s.watch_notes !== "-" ? ` ｜ ${esc(s.watch_notes)}` : ""}</div>
          </div>
        </div>
      </div>
      <div class="two-col">
        <div class="card">
          <div class="chart-title"><span>近5年不复权股价 vs 历史参考股息率</span><span class="chart-legend"><span style="color:#8f2633">— 股价</span><span style="color:#b8860b">-- 股息率</span></span></div>
          <div id="dtDualChart"></div>
        </div>
        <div class="card">
          <div class="chart-title"><span>${isFin ? "近4年营业收入与归母净利（亿元）" : "近4年归母净利与自由现金流（亿元）"}</span><span class="chart-legend"><span style="color:#8f2633">■ ${isFin ? "营收" : "归母净利"}</span><span style="color:#c59b52">■ ${isFin ? "归母净利" : "FCF"}</span></span></div>
          <div id="dtBarChart"></div>
        </div>
      </div>
      <div class="two-col">
        <div class="card">
          <div class="chart-title"><span>五维综合打分拆解（总分 ${fmt(s.score, "", 1)}，有效 ${esc(s.score_coverage || "5/5")}，扣分 ${fmt(s.red_flag_penalty, "", 1)}）</span></div>
          <div id="dtDimBars"></div>
          ${s.score_missing_dims && s.score_missing_dims !== "-" ? `<div style="font-size:11px;color:#a34e10;margin-top:6px;">缺失维度：${esc(s.score_missing_dims)}（已按有效权重重归一化，不以50分填充）</div>` : ""}
        </div>
        <div class="card table-card">
          <div class="table-head-bar"><span class="table-title">历史现金分红明细（共 ${(detail.dividends || []).length} 条）</span></div>
          <div class="table-wrap" style="max-height:250px;overflow-y:auto;">
            <table class="data-table">
              <thead><tr><th>归属年</th><th>除权除息日</th><th class="ta-r">每股分红(元)</th><th class="ta-r">单期派息率</th><th>方案说明</th></tr></thead>
              <tbody>${(detail.dividends || []).map((d) => `<tr>
                <td class="num">${esc(d.report_year)}</td><td class="num">${esc(d.ex_dividend_date || "-")}</td>
                <td class="ta-r num">${fmt(d.cash_div_per_share, "", 4)}</td>
                <td class="ta-r num">${fmt(d.payout_ratio_pct, "%")}</td>
                <td>${esc(d.plan_desc || "-")}</td>
              </tr>`).join("")}</tbody>
            </table>
          </div>
        </div>
      </div>
      ${window.DividendV4Pages ? window.DividendV4Pages.renderRuleChecksCard(s.filter_checks) : ""}
      <div class="two-col">
        ${window.DividendV4Pages ? window.DividendV4Pages.renderAnnouncementBox(detail.announcements, s.code) : ""}
        ${window.DividendV4Pages ? window.DividendV4Pages.renderTimelineCard(detail.timeline) : ""}
      </div>`}`;

    root.querySelector("#dtBackBtn").onclick = () => helpers.goPage("pool");
    root.querySelector("#dtSelect").onchange = (e) => helpers.openDetail(e.target.value);
    if (s) {
      window.DividendCharts.renderDualAxisChart(root.querySelector("#dtDualChart"), detail.price_series, { width: 520, height: 220 });
      window.DividendCharts.renderGroupedBarChart(root.querySelector("#dtBarChart"), detail.annual, isFin, { width: 520, height: 220 });
      window.DividendCharts.renderFiveDimBars(root.querySelector("#dtDimBars"), s);
      const btnNotice = root.querySelector("#btnCheckNotice");
      if (btnNotice) {
        btnNotice.onclick = async () => {
          btnNotice.disabled = true;
          btnNotice.textContent = "检索公告中…";
          try {
            const r = await fetch(`/api/stock/${s.code}/announcements`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ days: 90 }) });
            const j = await r.json();
            detail.announcements = j;
            renderDetail(root, state, detail, helpers);
          } catch (err) {
            btnNotice.disabled = false;
            btnNotice.textContent = "重试检查公告";
          }
        };
      }
    }
  }

  function renderDataPage(root, state, helpers) {
    const fy = state.fuyao || {};
    const rs = state.refreshState || {};
    root.innerHTML = `
      <div class="two-col">
        <div class="card">
          <div class="table-title" style="margin-bottom:8px;">同花顺官方 Financial-API（扶摇）凭据管理</div>
          <div class="diag-box ${fy.configured ? "diag-ok" : "diag-warn"}">
            状态：${fy.configured ? `已配置（来源：${esc(fy.source)}，长度 ${fy.key_length}）` : "尚未配置 HITHINK_FINANCE_API_KEY"}
          </div>
          <div class="form-row">
            <button class="btn btn-default" id="fyTestBtn">测试 API 连通性</button>
            <span id="fyTestMsg" style="font-size:12px;color:#64748b"></span>
          </div>
          <div class="form-row" style="margin-top:12px;">
            <input type="password" id="fyKeyInput" class="text-input" placeholder="输入新扶摇 API Key（仅存 .env.local）" />
            <button class="btn btn-primary" id="fySaveBtn">验证并保存</button>
          </div>
        </div>
        <div class="card">
          <div class="table-title" style="margin-bottom:8px;">合并池数据更新与宋体 Excel 导出</div>
          <div style="font-size:12px;color:#475569;line-height:1.8;">
            <div>当前合并总池：<strong>${(state.watchlist || []).length}</strong> 只（原精选 ${state.meta.core_count || 0} 只 + 双指数纳入 ${state.meta.added_from_index || 0} 只）</div>
            <div>最新行情日期：<strong>${esc(state.meta.last_trade_date)}</strong> ｜ 10Y 国债：${fmt(state.meta.rf_yield, "%", 4)}（${esc(state.meta.rf_date)}）</div>
            <div>中证红利(000922)：${state.meta.csi_div_count || 0} 只 ｜ 红利低波(H30269)：${state.meta.low_vol_count || 0} 只</div>
            <div>最近更新：${esc(state.meta.last_run_at)}</div>
          </div>
          <div class="form-row" style="margin-top:12px;">
            <button class="btn btn-primary" id="dmIdxBtn">动态更新全部个股（含双指数）</button>
            <button class="btn btn-default" id="dmOffBtn">仅重算并导出Excel</button>
            <a href="/api/export-excel" class="btn btn-outline-blue">下载最新宋体Excel</a>
          </div>
        </div>
      </div>
      ${window.DividendV4Pages ? window.DividendV4Pages.renderDataOverviewSection(state.dataOverview) : ""}
      <div class="card">
        <div class="table-title" style="margin-bottom:8px;">最近更新任务日志</div>
        <div class="log-box">${esc(rs.log_tail || "暂无本次会话运行日志；点击上方按钮即可触发后台更新。")}</div>
      </div>`;

    const btnDry = root.querySelector("#dmAlertDryRun");
    if (btnDry) {
      btnDry.onclick = async () => {
        const msg = root.querySelector("#dmAlertMsg");
        const pre = root.querySelector("#dmAlertPreview");
        msg.textContent = "生成预览中…";
        const r = await fetch("/api/alerts/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const j = await r.json();
        msg.textContent = `状态：${j.status}（待推送 ${j.pending_count || 0} 条，冷却跳过 ${j.skipped_cooldown || 0} 条）`;
        pre.classList.remove("hidden");
        pre.textContent = j.preview || "当前无待推送的新增边际异动。";
      };
    }

    root.querySelector("#fyTestBtn").onclick = async () => {
      const msg = root.querySelector("#fyTestMsg");
      msg.textContent = "检测中…";
      const r = await fetch("/api/fuyao/test", { method: "POST" });
      const j = await r.json();
      msg.style.color = j.ok ? "#047857" : "#c2410c";
      msg.textContent = j.ok ? `连接正常（600519.SH 现价 ${j.price}）` : `失败：${j.error}`;
    };
    root.querySelector("#fySaveBtn").onclick = async () => {
      const val = root.querySelector("#fyKeyInput").value.trim();
      const msg = root.querySelector("#fyTestMsg");
      if (!val) { msg.textContent = "请输入 API Key"; return; }
      msg.textContent = "正在验证…";
      const r = await fetch("/api/fuyao/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ api_key: val }) });
      const j = await r.json();
      if (j.ok) { state.fuyao = j.status; root.querySelector("#fyKeyInput").value = ""; msg.style.color = "#047857"; msg.textContent = "验证成功并已保存至 .env.local"; helpers.rerender(); }
      else { msg.style.color = "#c2410c"; msg.textContent = j.error; }
    };
    root.querySelector("#dmIdxBtn").onclick = () => helpers.triggerRefresh("index");
    root.querySelector("#dmOffBtn").onclick = () => helpers.triggerRefresh("offline");
  }

  window.DividendPages = { renderWarnings, renderDetail, renderDataPage, renderPctMatrix, sigHtml, scorePill, badges, fmt, esc };
})();
