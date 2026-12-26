/* 红利研究院 - 次级页面渲染模块（双指数雷达 / 深度透视 / 排雷预警中心 / 数据维护） */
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
  function scorePill(v) {
    const n = Number(v || 0);
    const cls = n >= 70 ? "sc-hi" : n >= 55 ? "sc-mid" : "sc-lo";
    return `<span class="score-pill num ${cls}">${n.toFixed(1)}</span>`;
  }
  function badges(r) {
    const t = String(r.tier || "").split("-")[0];
    let h = t && t !== "双指数雷达" ? `<span class="tag-mini t-tier">${esc(t)}</span>` : "";
    if (r.in_csi_div) h += '<span class="tag-mini t-csi" title="中证红利000922">红</span>';
    if (r.in_low_vol) h += '<span class="tag-mini t-lv" title="红利低波H30269">波</span>';
    if (String(r.div_freq_shift || "").includes("新增中期")) h += '<span class="tag-mini t-mid" title="当年新增中期分红">中</span>';
    return h;
  }

  function renderRadar(root, state, helpers) {
    const q = (state.search || "").trim().toLowerCase();
    let rows = (state.radar || []).filter((r) => {
      if (q && !`${r.code} ${r.name} ${r.sector}`.toLowerCase().includes(q)) return false;
      if (state.radarOnlyBoth && !(r.in_csi_div && r.in_low_vol)) return false;
      if (state.radarNoFlag && (r.red_flag_count || 0) > 0) return false;
      return true;
    });
    rows = helpers.sortRows(rows, state.radarSortKey, state.radarSortDir);
    const bothCnt = (state.radar || []).filter((r) => r.in_csi_div && r.in_low_vol).length;

    root.innerHTML = `
      <div class="card filter-card">
        <div class="filter-row" style="justify-content:space-between;">
          <div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;">
            <span style="font-weight:600;">双指数动态雷达池（未入核心池成分股）</span>
            <label class="chk-label"><input type="checkbox" id="rBothChk" ${state.radarOnlyBoth ? "checked" : ""}/>仅看双指数重合（${bothCnt}只）</label>
            <label class="chk-label"><input type="checkbox" id="rCleanChk" ${state.radarNoFlag ? "checked" : ""}/>仅看无硬红旗</label>
          </div>
          <button class="btn btn-sm btn-default" id="rRefreshBtn">刷新双指数雷达</button>
        </div>
      </div>
      <div class="summary-bar num">
        <span>中证红利(000922)：<strong>${state.meta.csi_div_count}</strong> 只</span>
        <span>红利低波(H30269)：<strong>${state.meta.low_vol_count}</strong> 只</span>
        <span>当前筛选未入池候选：<strong>${rows.length}</strong> 只</span>
      </div>
      <div class="card table-card">
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr>
              <th>序号</th><th>股票简称 / 标签</th><th>识别行业</th>
              <th class="ta-r sortable" data-rs="price">最新价</th>
              <th class="ta-r sortable" data-rs="dy_fy_pct">财年股息率</th>
              <th class="ta-r sortable" data-rs="dy_365d_pct">365天对照</th>
              <th class="ta-r sortable" data-rs="roe_pct">ROE</th>
              <th class="ta-r sortable" data-rs="profit_yoy_pct">利润同比</th>
              <th class="ta-r sortable" data-rs="pe_ttm">PE</th>
              <th class="ta-r sortable" data-rs="pb">PB</th>
              <th class="ta-c sortable" data-rs="score">五维分</th>
              <th>派息节奏 / 排雷诊断</th>
            </tr></thead>
            <tbody>
              ${rows.map((r, i) => `<tr data-code="${esc(r.code)}">
                <td class="num" style="color:#94a3b8">${i + 1}</td>
                <td><span class="stock-link" data-open="${esc(r.code)}">${esc(r.name)}</span><span class="code-sub num">${esc(r.code)}</span>${badges(r)}</td>
                <td>${esc(r.sector || "-")}</td>
                <td class="ta-r num">${fmt(r.price)}</td>
                <td class="ta-r num" style="font-weight:600">${fmt(r.dy_fy_pct, "%")}</td>
                <td class="ta-r num" style="color:#64748b">${fmt(r.dy_365d_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.roe_pct, "%")}</td>
                <td class="ta-r num" style="${(r.profit_yoy_pct || 0) < -20 ? "color:#c2410c;font-weight:600" : ""}">${fmt(r.profit_yoy_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.pe_ttm)}</td>
                <td class="ta-r num">${fmt(r.pb)}</td>
                <td class="ta-c">${scorePill(r.score)}</td>
                <td style="${(r.red_flag_count || 0) > 0 ? "color:#c2410c" : "color:#64748b"}">${esc(r.red_flag_count > 0 ? r.red_flags : r.div_freq_shift || "-")}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;

    root.querySelector("#rBothChk").onchange = (e) => { state.radarOnlyBoth = e.target.checked; helpers.rerender(); };
    root.querySelector("#rCleanChk").onchange = (e) => { state.radarNoFlag = e.target.checked; helpers.rerender(); };
    root.querySelector("#rRefreshBtn").onclick = () => helpers.triggerRefresh("index");
    root.querySelectorAll("[data-rs]").forEach((th) => {
      th.onclick = () => {
        const k = th.dataset.rs;
        state.radarSortDir = state.radarSortKey === k && state.radarSortDir === "desc" ? "asc" : "desc";
        state.radarSortKey = k;
        helpers.rerender();
      };
    });
    root.querySelectorAll("[data-open]").forEach((el) => {
      el.onclick = (e) => { e.stopPropagation(); helpers.openDetail(el.dataset.open); };
    });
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
              <th class="ta-r">3年FCF/分红</th><th class="ta-r">现金垫(年)</th>
              <th class="ta-c">五维分</th><th>预警详情 / 观察提示</th>
            </tr></thead>
            <tbody>
              ${rows.map((r) => `<tr>
                <td><span class="stock-link" data-open="${esc(r.code)}">${esc(r.name)}</span><span class="code-sub num">${esc(r.code)}</span>${badges(r)}</td>
                <td>${esc(r.sector)}</td>
                <td class="ta-r num" style="font-weight:600">${fmt(r.dy_fy_pct, "%")}</td>
                <td class="ta-r num" style="color:#64748b">${fmt(r.dy_365d_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.official_roe_pct, "%")}</td>
                <td class="ta-r num" style="${(r.profit_yoy_pct || 0) < -15 ? "color:#c2410c;font-weight:600" : ""}">${fmt(r.profit_yoy_pct, "%")}</td>
                <td class="ta-r num">${fmt(r.fcf_3y_to_div_3y, "x")}</td>
                <td class="ta-r num">${fmt(r.cash_to_div_years, "")}</td>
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
    const allOpts = [...(state.watchlist || []), ...(state.radar || [])];
    const s = detail && detail.stock;
    const isFin = s && /银行|保险|金融|农商|城商|证券|信托/.test(`${s.sector} ${s.name}`);

    root.innerHTML = `
      <div class="card" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <button class="btn btn-sm btn-default" id="dtBackBtn">← 返回列表</button>
          <select id="dtSelect" class="ctrl-select" style="height:30px;min-width:210px;">
            ${allOpts.map((r) => `<option value="${esc(r.code)}" ${s && r.code === s.code ? "selected" : ""}>${esc(r.code)} ${esc(r.name)}（${esc(r.sector)}）</option>`).join("")}
          </select>
          ${s ? `${sigHtml(s.action_signal)} ${scorePill(s.score)}` : ""}
        </div>
        ${s ? `<span style="font-size:12px;color:#64748b">行情日期 ${esc(s.trade_date || "-")} · 报告期 ${esc(s.latest_report_period || "-")} · ${esc(s.dividend_basis || "-")}</span>` : ""}
      </div>
      ${!s ? '<div class="loading-box">正在加载个股深度数据…</div>' : `
      <div class="card">
        <div class="info-kv">
          <div class="kv-box"><div class="k">归属财年股息率 / 365天对照</div><div class="v num">${fmt(s.dy_fy_pct, "%")} / ${fmt(s.dy_365d_pct, "%")}</div></div>
          <div class="kv-box"><div class="k">动态目标买点（${esc(s.target_yield_source || "-")}）</div><div class="v num" style="color:#1677ff">${fmt(s.effective_target_yield_pct, "%")}</div></div>
          <div class="kv-box"><div class="k">官方加权ROE / 扣非ROE</div><div class="v num">${fmt(s.official_roe_pct, "%")} / ${fmt(s.official_deduct_roe_pct, "%")}</div></div>
          <div class="kv-box"><div class="k">3年均FCF/分红 / 现金垫</div><div class="v num">${isFin ? "金融股不适用" : `${fmt(s.fcf_3y_to_div_3y, "x")} / ${fmt(s.cash_to_div_years, "年")}`}</div></div>
          <div class="kv-box"><div class="k">5年股息率分位 / PE分位</div><div class="v num">${fmt(s.dy_pct_rank_5y, "%", 1)} / ${fmt(s.pe_pct_rank_5y, "%", 1)}</div></div>
          <div class="kv-box"><div class="k">连红年数 / 5年DPS增速 / 不降息比</div><div class="v num">${s.consecutive_div_years ?? "-"}年 / ${fmt(s.dps_cagr_5y_pct, "%")} / ${fmt(s.dps_no_cut_ratio_5y, "%", 1)}</div></div>
        </div>
        <div style="margin-top:10px;font-size:12px;line-height:1.65;color:#334155;">
          <div><strong>核心收息逻辑：</strong>${esc(s.business_moat || "暂无记录")}</div>
          <div><strong>重点盯防风险：</strong>${esc(s.key_risk_to_watch || "暂无记录")}</div>
          <div><strong>排雷诊断：</strong><span style="color:${(s.red_flag_count || 0) > 0 ? "#c2410c;font-weight:600" : "#047857"}">${esc(s.red_flags || "无明显红旗")}</span>${s.watch_notes && s.watch_notes !== "-" ? ` ｜ 观察提示：${esc(s.watch_notes)}` : ""}</div>
        </div>
      </div>
      <div class="two-col">
        <div class="card">
          <div class="chart-title"><span>近5年不复权股价 vs 历史参考股息率</span><span class="chart-legend"><span style="color:#1677ff">— 股价</span><span style="color:#d97706">-- 股息率</span></span></div>
          <div id="dtDualChart"></div>
        </div>
        <div class="card">
          <div class="chart-title"><span>${isFin ? "近4年营业收入与归母净利（亿元）" : "近4年归母净利与自由现金流（亿元）"}</span><span class="chart-legend"><span style="color:#1677ff">■ ${isFin ? "营收" : "归母净利"}</span><span style="color:#0891b2">■ ${isFin ? "归母净利" : "FCF"}</span></span></div>
          <div id="dtBarChart"></div>
        </div>
      </div>
      <div class="two-col">
        <div class="card">
          <div class="chart-title"><span>五维综合打分拆解（总分 ${fmt(s.score, "", 1)}，扣分 ${fmt(s.red_flag_penalty, "", 1)}）</span></div>
          <div id="dtDimBars"></div>
        </div>
        <div class="card table-card">
          <div class="table-head-bar"><span class="table-title">历史现金分红明细（共 ${(detail.dividends || []).length} 条）</span></div>
          <div class="table-wrap" style="max-height:260px;overflow-y:auto;">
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
      </div>`}`;

    root.querySelector("#dtBackBtn").onclick = () => helpers.goPage("pool");
    root.querySelector("#dtSelect").onchange = (e) => helpers.openDetail(e.target.value);
    if (s) {
      window.DividendCharts.renderDualAxisChart(root.querySelector("#dtDualChart"), detail.price_series, { width: 520, height: 220 });
      window.DividendCharts.renderGroupedBarChart(root.querySelector("#dtBarChart"), detail.annual, isFin, { width: 520, height: 220 });
      window.DividendCharts.renderFiveDimBars(root.querySelector("#dtDimBars"), s);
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
            <input type="password" id="fyKeyInput" class="text-input" placeholder="输入新的 HITHINK_FINANCE_API_KEY（仅写入本地 .env.local）" />
            <button class="btn btn-primary" id="fySaveBtn">验证并保存</button>
          </div>
        </div>
        <div class="card">
          <div class="table-title" style="margin-bottom:8px;">数据更新与宋体 Excel 导出</div>
          <div style="font-size:12px;color:#475569;line-height:1.8;">
            <div>最新行情日期：<strong>${esc(state.meta.last_trade_date)}</strong></div>
            <div>最近更新时间：${esc(state.meta.last_run_at)}</div>
            <div>当前数据源：${esc(state.meta.last_data_source)}</div>
            <div>10Y 国债基准：${fmt(state.meta.rf_yield, "%", 4)}（${esc(state.meta.rf_date)}）</div>
          </div>
          <div class="form-row" style="margin-top:12px;">
            <button class="btn btn-primary" id="dmWlBtn">更新核心池（60只）</button>
            <button class="btn btn-default" id="dmIdxBtn">更新双指数雷达</button>
            <button class="btn btn-default" id="dmOffBtn">仅重算并导出Excel</button>
            <a href="/api/export-excel" class="btn btn-outline-blue">下载最新宋体Excel</a>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="table-title" style="margin-bottom:8px;">最近更新任务日志</div>
        <div class="log-box">${esc(rs.log_tail || "暂无本次会话运行日志；点击上方按钮即可触发后台更新。")}</div>
      </div>`;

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
    root.querySelector("#dmWlBtn").onclick = () => helpers.triggerRefresh("watchlist");
    root.querySelector("#dmIdxBtn").onclick = () => helpers.triggerRefresh("index");
    root.querySelector("#dmOffBtn").onclick = () => helpers.triggerRefresh("offline");
  }

  window.DividendPages = { renderRadar, renderWarnings, renderDetail, renderDataPage, sigHtml, scorePill, badges, fmt, esc };
})();
