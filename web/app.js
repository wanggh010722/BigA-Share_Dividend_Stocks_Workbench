/* 红利研究院 - 主控制器（全部 132 只合并池，一页 20 条，双分位矩阵 + 拓展指标） */
(function () {
  const { renderWarnings, renderDetail, renderDataPage, renderPctMatrix, sigHtml, scorePill, badges, fmt, esc } = window.DividendPages;

  const EXTRA_COLS = [
    ["px_pct_rank_1y", "股价1Y分位", "%", 1],
    ["px_pct_rank_3y", "股价3Y分位", "%", 1],
    ["px_pct_rank_5y", "股价5Y分位", "%", 1],
    ["dy_pct_rank_1y", "股息1Y分位", "%", 1],
    ["dy_pct_rank_3y", "股息3Y分位", "%", 1],
    ["dy_pct_rank_5y", "股息5Y分位", "%", 1],
    ["dy_3y_avg_pct", "3年平滑股息", "%", 2],
    ["dy_365d_pct", "365天对照", "%", 2],
    ["dy_spread_pct", "股债息差", "%", 2],
    ["effective_target_yield_pct", "动态买点", "%", 2],
    ["earnings_yield_spread_pct", "E/P利差", "%", 2],
    ["pe_ttm", "PE", "", 2],
    ["pe_pct_rank_3y", "PE3Y分位", "%", 1],
    ["pe_pct_rank_5y", "PE5Y分位", "%", 1],
    ["pb", "PB", "", 2],
    ["max_dd_1y_pct", "1Y最大回撤", "%", 2],
    ["vol_1y_pct", "1Y波动率", "%", 2],
    ["drawdown_52w_high_pct", "距52周高点", "%", 2],
    ["rebound_52w_low_pct", "较52周低点", "%", 2],
    ["fcf_3y_to_div_3y", "3年FCF/分红", "x", 2],
    ["cash_to_div_years", "现金垫(年)", "", 1],
    ["consecutive_div_years", "连红年数", "", 0],
    ["profit_yoy_pct", "利润同比", "%", 1],
  ];

  const state = {
    page: "pool",
    meta: {},
    watchlist: [],
    savedViews: [],
    fuyao: {},
    refreshState: {},
    search: "",
    tier: "ALL",
    sig: "ALL",
    sector: "ALL",
    minDy: 0,
    minScore: 0,
    minDyRank5y: 0,
    maxPxRank5y: 100,
    noFlag: false,
    onlyHf: false,
    onlyChanged: false,
    onlyCsi: false,
    onlyLv: false,
    bothIdx: false,
    dataOverview: null,
    outcomesData: null,
    detailTab: "all",
    sortKey: "score",
    sortDir: "desc",
    pageNum: 1,
    pageSize: 20,
    selectedCode: "",
    detailCache: {},
    colMenuOpen: false,
    visibleExtras: { dy_pct_rank_5y: true, px_pct_rank_5y: false },
    warnTab: "hard",
  };
  let pollTimer = null;

  function sortRows(rows, key, dir) {
    const mult = dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const va = a[key], vb = b[key];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      if (typeof va === "number" && typeof vb === "number") return (va - vb) * mult;
      return String(va).localeCompare(String(vb), "zh") * mult;
    });
  }

  function filteredPool() {
    const q = state.search.trim().toLowerCase();
    const list = state.watchlist.filter((r) => {
      if (q && !`${r.code} ${r.name} ${r.sector} ${r.sub_sector || ""}`.toLowerCase().includes(q)) return false;
      if (state.tier === "EXT" && r.in_core_pool !== 0) return false;
      else if (state.tier !== "ALL" && state.tier !== "EXT" && !String(r.tier || "").startsWith(state.tier)) return false;
      if (state.sig !== "ALL" && !String(r.action_signal || "").includes(state.sig)) return false;
      if (state.sector !== "ALL" && r.sector !== state.sector) return false;
      if (state.minDy > 0 && (r.dy_fy_pct == null || r.dy_fy_pct < state.minDy)) return false;
      if (state.minScore > 0 && (r.score == null || r.score < state.minScore)) return false;
      if (state.minDyRank5y > 0 && (r.dy_pct_rank_5y == null || r.dy_pct_rank_5y < state.minDyRank5y)) return false;
      if (state.maxPxRank5y < 100 && (r.px_pct_rank_5y == null || r.px_pct_rank_5y > state.maxPxRank5y)) return false;
      if (state.noFlag && (r.red_flag_count || 0) > 0) return false;
      if (state.onlyHf && !r.hard_filter_pass) return false;
      if (state.onlyChanged && !r.is_changed) return false;
      if (state.onlyCsi && !r.in_csi_div) return false;
      if (state.onlyLv && !r.in_low_vol) return false;
      if (state.bothIdx && !(r.in_csi_div && r.in_low_vol)) return false;
      return true;
    });
    return sortRows(list, state.sortKey, state.sortDir);
  }

  async function ensureDetail(code) {
    if (!code) return null;
    if (state.detailCache[code]) return state.detailCache[code];
    const r = await fetch(`/api/stock/${code}`);
    if (!r.ok) return null;
    const d = await r.json();
    state.detailCache[code] = d;
    return d;
  }

  function updateChrome() {
    const titles = { pool: "核心红利池", detail: "个股深度透视", warnings: "排雷预警中心", signals: "信号与后验", data: "数据维护" };
    document.getElementById("pagePill").textContent = titles[state.page] || "核心红利池";
    document.querySelectorAll("#mainNav .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === state.page));
    document.getElementById("navPoolBadge").textContent = state.watchlist.length;
    document.getElementById("navWarnBadge").textContent = state.watchlist.filter((r) => (r.red_flag_count || 0) > 0).length;
    document.getElementById("topMetaText").textContent = `行情 ${state.meta.last_trade_date || "-"} · 10Y国债 ${fmt(state.meta.rf_yield, "%")}`;
    document.getElementById("sidebarMeta").innerHTML = `
      <div>合并总池：${state.watchlist.length} 只</div>
      <div>行情日期：${esc(state.meta.last_trade_date || "-")}</div>
      <div>10Y国债：${fmt(state.meta.rf_yield, "%")}</div>
      <div>数据源：${state.fuyao && state.fuyao.configured ? "同花顺扶摇 API" : "AkShare 备用"}</div>`;
  }

  function renderPool(root) {
    const rows = filteredPool();
    const totalPages = Math.max(1, Math.ceil(rows.length / state.pageSize));
    if (state.pageNum > totalPages) state.pageNum = totalPages;
    const start = (state.pageNum - 1) * state.pageSize;
    const pageRows = rows.slice(start, start + state.pageSize);
    if (!state.selectedCode || !rows.some((r) => r.code === state.selectedCode)) {
      state.selectedCode = rows[0] ? rows[0].code : "";
    }
    const sel = rows.find((r) => r.code === state.selectedCode) || null;
    const sectors = [...new Set(state.watchlist.map((r) => r.sector).filter(Boolean))].sort();
    const hitCnt = rows.filter((r) => String(r.action_signal || "").includes("击球区")).length;
    const validDy = rows.map((r) => r.dy_fy_pct).filter((v) => v != null);
    const avgDy = validDy.length ? validDy.reduce((a, b) => a + b, 0) / validDy.length : null;
    const activeExtras = EXTRA_COLS.filter(([k]) => state.visibleExtras[k]);
    const sortArrow = (k) => (state.sortKey === k ? (state.sortDir === "desc" ? " ↓" : " ↑") : "");

    root.innerHTML = `
      <div class="card filter-card">
        <div class="filter-row">
          <div class="pill-group"><span class="group-label">梯队：</span>
            ${[["ALL", "全部"], ["T1", "T1"], ["T2", "T2"], ["T3", "T3"], ["EXT", "指数纳入"]].map(([k, l]) => `<button class="pill ${state.tier === k ? "active" : ""}" data-tier="${k}">${l}</button>`).join("")}
          </div>
          <div class="pill-group"><span class="group-label">信号：</span>
            ${[["ALL", "全部"], ["击球区", "击球区"], ["观察", "观察"], ["预警", "预警"], ["回调", "待回调"]].map(([k, l]) => `<button class="pill ${state.sig === k ? "active" : ""}" data-sig="${k}">${l}</button>`).join("")}
          </div>
          <label class="chk-label"><input type="checkbox" id="chkCsi" ${state.onlyCsi ? "checked" : ""}/>中证红利</label>
          <label class="chk-label"><input type="checkbox" id="chkLv" ${state.onlyLv ? "checked" : ""}/>红利低波</label>
          <label class="chk-label"><input type="checkbox" id="chkBothIdx" ${state.bothIdx ? "checked" : ""}/>双指数重合</label>
          <label class="chk-label"><input type="checkbox" id="chkNoFlag" ${state.noFlag ? "checked" : ""}/>仅无红旗</label>
          <label class="chk-label"><input type="checkbox" id="chkOnlyHf" ${state.onlyHf ? "checked" : ""}/>过硬筛选</label>
          <label class="chk-label"><input type="checkbox" id="chkOnlyChanged" ${state.onlyChanged ? "checked" : ""}/>仅近期异动</label>
        </div>
        <div class="filter-row">
          <select id="selSector" class="ctrl-select"><option value="ALL">赛道：全部</option>${sectors.map((s) => `<option value="${esc(s)}" ${state.sector === s ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
          <select id="selMinDy" class="ctrl-select">
            <option value="0" ${state.minDy === 0 ? "selected" : ""}>股息率：不限</option>
            <option value="3.5" ${state.minDy === 3.5 ? "selected" : ""}>股息率 ≥ 3.5%</option>
            <option value="4.5" ${state.minDy === 4.5 ? "selected" : ""}>股息率 ≥ 4.5%</option>
            <option value="5.5" ${state.minDy === 5.5 ? "selected" : ""}>股息率 ≥ 5.5%</option>
          </select>
          <select id="selMinDyRk" class="ctrl-select">
            <option value="0" ${state.minDyRank5y === 0 ? "selected" : ""}>股息5Y分位：不限</option>
            <option value="60" ${state.minDyRank5y === 60 ? "selected" : ""}>股息5Y分位 ≥ 60%</option>
            <option value="80" ${state.minDyRank5y === 80 ? "selected" : ""}>股息5Y分位 ≥ 80%</option>
          </select>
          <select id="selMaxPxRk" class="ctrl-select">
            <option value="100" ${state.maxPxRank5y === 100 ? "selected" : ""}>股价5Y分位：不限</option>
            <option value="40" ${state.maxPxRank5y === 40 ? "selected" : ""}>股价5Y分位 ≤ 40%</option>
            <option value="20" ${state.maxPxRank5y === 20 ? "selected" : ""}>股价5Y分位 ≤ 20%</option>
          </select>
          <select id="selMinScore" class="ctrl-select">
            <option value="0" ${state.minScore === 0 ? "selected" : ""}>五维分：不限</option>
            <option value="50" ${state.minScore === 50 ? "selected" : ""}>五维分 ≥ 50</option>
            <option value="60" ${state.minScore === 60 ? "selected" : ""}>五维分 ≥ 60</option>
            <option value="70" ${state.minScore === 70 ? "selected" : ""}>五维分 ≥ 70</option>
          </select>
          <button class="btn btn-sm btn-default" id="btnReset">重置</button>
          <button class="btn btn-sm btn-outline-blue" id="btnSaveView">保存当前筛选</button>
        </div>
        ${state.savedViews.length ? `<div class="saved-chips"><span class="group-label">常用视图：</span>${state.savedViews.map((v) => `<span class="chip-blue" data-apply-view="${v.id}">${esc(v.name)} <button data-del-view="${v.id}" title="删除">×</button></span>`).join("")}</div>` : ""}
      </div>

      ${state.meta.has_diff_baseline ? `<div class="summary-bar"><span>相对上一快照（${esc(state.meta.prev_snapshot_date)}）：触发 <strong>${state.meta.edge_event_count || 0}</strong> 条边际异动（新进击球区 / 红旗变动 / 分位突破）</span></div>` : ""}
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">当前筛选标的</div><div class="kpi-val num">${rows.length} <span style="font-size:13px;font-weight:400;color:#64748b">只</span></div><div class="kpi-sub">含精选 ${state.meta.core_count || 60} + 双指数动态纳入 ${state.meta.added_from_index || 0}</div></div>
        <div class="kpi-card"><div class="kpi-label">击球区标的</div><div class="kpi-val accent num">${hitCnt} <span style="font-size:13px;font-weight:400;color:#64748b">只</span></div><div class="kpi-sub">占比 ${rows.length ? (hitCnt / rows.length * 100).toFixed(1) : "0.0"}% · 双指数重合 ${state.meta.both_idx_count || 0} 只</div></div>
        <div class="kpi-card"><div class="kpi-label">平均财年股息率</div><div class="kpi-val num">${fmt(avgDy, "%")}</div><div class="kpi-sub">归属财年合并口径（防叠期）</div></div>
        <div class="kpi-card"><div class="kpi-label">10Y国债基准</div><div class="kpi-val num">${fmt(state.meta.rf_yield, "%")}</div><div class="kpi-sub">平均股债息差 ${avgDy != null ? "+" + (avgDy - state.meta.rf_yield).toFixed(2) + "%" : "-"}</div></div>
      </div>

      <div class="split-grid">
        <div class="card table-card">
          <div class="table-head-bar">
            <span class="table-title">全部红利标的（每页 ${state.pageSize} 条 · 点击行联动右侧速览，点击简称进透视）</span>
            <div class="col-pop-wrap">
              <button class="btn btn-sm btn-default" id="btnColMenu">列配置（含1/3/5Y分位与拓展指标）▾</button>
              <div id="colPop" class="col-pop ${state.colMenuOpen ? "" : "hidden"}" style="width:200px;max-height:360px;overflow-y:auto;">
                ${EXTRA_COLS.map(([k, lbl]) => `<label class="chk-label"><input type="checkbox" data-col="${k}" ${state.visibleExtras[k] ? "checked" : ""}/>${lbl}</label>`).join("")}
              </div>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr>
                <th>股票简称 / 标签</th><th>赛道</th>
                <th class="ta-r sortable" data-sk="price">最新价${sortArrow("price")}</th>
                <th class="ta-r sortable" data-sk="dy_fy_pct">财年股息率${sortArrow("dy_fy_pct")}</th>
                <th class="ta-r sortable" data-sk="official_roe_pct">官方ROE${sortArrow("official_roe_pct")}</th>
                ${activeExtras.map(([k, lbl]) => `<th class="ta-r sortable" data-sk="${k}">${lbl}${sortArrow(k)}</th>`).join("")}
                <th class="ta-c sortable" data-sk="score">五维分${sortArrow("score")}</th>
                <th class="ta-c">信号</th>
              </tr></thead>
              <tbody>
                ${pageRows.length ? pageRows.map((r) => `<tr data-row="${esc(r.code)}" class="${sel && r.code === sel.code ? "selected" : ""}">
                  <td><span class="stock-link" data-open="${esc(r.code)}">${esc(r.name)}</span><span class="code-sub num">${esc(r.code)}</span>${badges(r)}</td>
                  <td style="color:#475569">${esc(r.sector)}</td>
                  <td class="ta-r num">${fmt(r.price)}</td>
                  <td class="ta-r num" style="font-weight:600">${fmt(r.dy_fy_pct, "%")}</td>
                  <td class="ta-r num">${fmt(r.official_roe_pct ?? r.roe_pct, "%")}</td>
                  ${activeExtras.map(([k, , suf, dec]) => `<td class="ta-r num">${k === "consecutive_div_years" ? (r[k] ?? "-") : fmt(r[k], suf, dec)}</td>`).join("")}
                  <td class="ta-c">${scorePill(r.score, r.score_coverage)}</td>
                  <td class="ta-c">${sigHtml(r.action_signal)}</td>
                </tr>`).join("") : '<tr><td colspan="20" class="ta-c" style="padding:36px;color:#94a3b8;">没有符合当前条件的标的，请放宽筛选或点击重置。</td></tr>'}
              </tbody>
            </table>
          </div>
          <div class="pager">
            <span>共 ${rows.length} 条 · 第 ${state.pageNum} / ${totalPages} 页</span>
            <div class="pager-btns">
              <select id="selPageSize" class="ctrl-select" style="height:26px;">
                ${[20, 40, 150].map((n) => `<option value="${n}" ${state.pageSize === n ? "selected" : ""}>${n >= 150 ? "全部/页" : `${n}条/页`}</option>`).join("")}
              </select>
              <button class="pg-btn" id="pgPrev" ${state.pageNum <= 1 ? "disabled" : ""}>‹</button>
              ${Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => `<button class="pg-btn ${p === state.pageNum ? "active" : ""}" data-pg="${p}">${p}</button>`).join("")}
              <button class="pg-btn" id="pgNext" ${state.pageNum >= totalPages ? "disabled" : ""}>›</button>
            </div>
          </div>
        </div>

        <aside class="card preview-card" id="previewPane">
          ${sel ? renderPreviewShell(sel) : '<div style="padding:40px;text-align:center;color:#94a3b8;">请选择一只标的查看速览</div>'}
        </aside>
      </div>`;

    bindPoolEvents(root, sel);
    if (sel) loadPreviewCharts(sel);
  }

  function renderPreviewShell(s) {
    const isFin = /银行|保险|金融|农商|城商|证券|信托/.test(`${s.sector} ${s.name}`);
    const hasFlag = (s.red_flag_count || 0) > 0;
    return `
      <div class="pv-head">
        <div>
          <div class="pv-title">${esc(s.name)} <span class="code-sub num" style="font-size:12px;">${esc(s.code)}</span>${badges(s)}</div>
          <div class="pv-sub">${esc(s.sector)} · ${isFin ? "金融股不适用FCF" : `现金垫 ${fmt(s.cash_to_div_years, "年", 1)}`} · ${esc(s.div_freq_shift || "")}</div>
        </div>
        ${sigHtml(s.action_signal)}
      </div>
      <div>${renderPctMatrix(s)}</div>
      <div class="mini-ext-grid">
        <div class="mini-ext"><div class="l">股债息差</div><div class="v num">${fmt(s.dy_spread_pct, "%")}</div></div>
        <div class="mini-ext"><div class="l">3年平滑息</div><div class="v num">${fmt(s.dy_3y_avg_pct, "%")}</div></div>
        <div class="mini-ext"><div class="l">1Y波动率</div><div class="v num">${fmt(s.vol_1y_pct, "%")}</div></div>
        <div class="mini-ext"><div class="l">距52周高点</div><div class="v num">${fmt(s.drawdown_52w_high_pct, "%")}</div></div>
      </div>
      <div class="chart-box">
        <div class="chart-title"><span>近5年股价与历史股息率通道</span><span class="chart-legend"><span style="color:#8f2633">— 价</span><span style="color:#b8860b">-- 息</span></span></div>
        <div id="pvDualChart"><div style="padding:26px;text-align:center;color:#94a3b8;font-size:11px;">加载中…</div></div>
      </div>
      <div class="chart-box">
        <div class="chart-title"><span>${isFin ? "近4年营收与归母净利(亿)" : "近4年归母净利与FCF(亿)"}</span><span class="chart-legend"><span style="color:#8f2633">■ ${isFin ? "营收" : "净利"}</span><span style="color:#c59b52">■ ${isFin ? "净利" : "FCF"}</span></span></div>
        <div id="pvBarChart"></div>
      </div>
      <div>
        <div class="chart-title" style="margin-bottom:6px;"><span>五维得分拆解（总分 ${fmt(s.score, "", 1)}）</span>${s.red_flag_penalty > 0 ? `<span style="color:#c2410c;font-size:11px;">红旗扣 ${fmt(s.red_flag_penalty, "", 0)} 分</span>` : ""}</div>
        <div id="pvDimBars"></div>
      </div>
      <div class="diag-box ${hasFlag ? "diag-warn" : "diag-ok"}">
        <strong>排雷诊断：</strong>${esc(s.red_flags || "无明显红旗")}${s.watch_notes && s.watch_notes !== "-" ? `<div style="margin-top:3px;color:#475569;">观察：${esc(s.watch_notes)}</div>` : ""}
      </div>
      <div class="pv-footer">
        <span style="font-size:11px;color:#64748b">连红 ${s.consecutive_div_years ?? "-"} 年 · 1Y回撤 ${fmt(s.max_dd_1y_pct, "%")}</span>
        <button class="btn btn-sm btn-outline-blue" id="pvGoDetail">查看完整透视 →</button>
      </div>`;
  }

  async function loadPreviewCharts(s) {
    window.DividendCharts.renderFiveDimBars(document.getElementById("pvDimBars"), s);
    const detail = await ensureDetail(s.code);
    if (!detail || state.selectedCode !== s.code || state.page !== "pool") return;
    const isFin = /银行|保险|金融|农商|城商|证券|信托/.test(`${s.sector} ${s.name}`);
    window.DividendCharts.renderDualAxisChart(document.getElementById("pvDualChart"), detail.price_series);
    window.DividendCharts.renderGroupedBarChart(document.getElementById("pvBarChart"), detail.annual, isFin);
  }

  function bindPoolEvents(root, sel) {
    root.querySelectorAll("[data-tier]").forEach((b) => { b.onclick = () => { state.tier = b.dataset.tier; state.pageNum = 1; render(); }; });
    root.querySelectorAll("[data-sig]").forEach((b) => { b.onclick = () => { state.sig = b.dataset.sig; state.pageNum = 1; render(); }; });
    root.querySelector("#chkCsi").onchange = (e) => { state.onlyCsi = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkLv").onchange = (e) => { state.onlyLv = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkBothIdx").onchange = (e) => { state.bothIdx = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkNoFlag").onchange = (e) => { state.noFlag = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkOnlyHf").onchange = (e) => { state.onlyHf = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkOnlyChanged").onchange = (e) => { state.onlyChanged = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#selSector").onchange = (e) => { state.sector = e.target.value; state.pageNum = 1; render(); };
    root.querySelector("#selMinDy").onchange = (e) => { state.minDy = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#selMinDyRk").onchange = (e) => { state.minDyRank5y = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#selMaxPxRk").onchange = (e) => { state.maxPxRank5y = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#selMinScore").onchange = (e) => { state.minScore = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#btnReset").onclick = () => {
      Object.assign(state, { tier: "ALL", sig: "ALL", sector: "ALL", minDy: 0, minScore: 0, minDyRank5y: 0, maxPxRank5y: 100, noFlag: false, onlyHf: false, onlyChanged: false, onlyCsi: false, onlyLv: false, bothIdx: false, search: "", pageNum: 1 });
      document.getElementById("globalSearchInput").value = "";
      render();
    };
    root.querySelector("#btnSaveView").onclick = async () => {
      const name = window.prompt("请输入常用筛选视图名称（如：低估低波双指数）：");
      if (!name || !name.trim()) return;
      const cfg = { tier: state.tier, sig: state.sig, sector: state.sector, minDy: state.minDy, minScore: state.minScore, minDyRank5y: state.minDyRank5y, maxPxRank5y: state.maxPxRank5y, noFlag: state.noFlag, onlyHf: state.onlyHf, onlyCsi: state.onlyCsi, onlyLv: state.onlyLv, bothIdx: state.bothIdx };
      const r = await fetch("/api/views", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: name.trim(), config: cfg }) });
      const j = await r.json();
      if (j.ok) { state.savedViews = j.saved_views; render(); }
    };
    root.querySelectorAll("[data-apply-view]").forEach((el) => {
      el.onclick = () => {
        const v = state.savedViews.find((x) => String(x.id) === el.dataset.applyView);
        if (!v) return;
        const c = JSON.parse(v.config_json || "{}");
        Object.assign(state, { tier: c.tier || "ALL", sig: c.sig || "ALL", sector: c.sector || "ALL", minDy: c.minDy || 0, minScore: c.minScore || 0, minDyRank5y: c.minDyRank5y || 0, maxPxRank5y: c.maxPxRank5y ?? 100, noFlag: !!c.noFlag, onlyHf: !!c.onlyHf, onlyCsi: !!c.onlyCsi, onlyLv: !!c.onlyLv, bothIdx: !!c.bothIdx, pageNum: 1 });
        render();
      };
    });
    root.querySelectorAll("[data-del-view]").forEach((el) => {
      el.onclick = async (e) => {
        e.stopPropagation();
        const r = await fetch(`/api/views/${el.dataset.delView}`, { method: "DELETE" });
        const j = await r.json();
        if (j.ok) { state.savedViews = j.saved_views; render(); }
      };
    });
    root.querySelector("#btnColMenu").onclick = () => { state.colMenuOpen = !state.colMenuOpen; root.querySelector("#colPop").classList.toggle("hidden", !state.colMenuOpen); };
    root.querySelectorAll("[data-col]").forEach((el) => { el.onchange = (e) => { state.visibleExtras[el.dataset.col] = e.target.checked; render(); }; });
    root.querySelectorAll("[data-sk]").forEach((th) => {
      th.onclick = () => {
        const k = th.dataset.sk;
        state.sortDir = state.sortKey === k && state.sortDir === "desc" ? "asc" : "desc";
        state.sortKey = k;
        render();
      };
    });
    root.querySelectorAll("tbody tr[data-row]").forEach((tr) => { tr.onclick = () => { state.selectedCode = tr.dataset.row; render(); }; });
    root.querySelectorAll("[data-open]").forEach((el) => { el.onclick = (e) => { e.stopPropagation(); openDetail(el.dataset.open); }; });
    root.querySelector("#selPageSize").onchange = (e) => { state.pageSize = parseInt(e.target.value, 10); state.pageNum = 1; render(); };
    root.querySelector("#pgPrev").onclick = () => { if (state.pageNum > 1) { state.pageNum--; render(); } };
    root.querySelector("#pgNext").onclick = () => { state.pageNum++; render(); };
    root.querySelectorAll("[data-pg]").forEach((b) => { b.onclick = () => { state.pageNum = parseInt(b.dataset.pg, 10); render(); }; });
    const goD = root.querySelector("#pvGoDetail");
    if (goD && sel) goD.onclick = () => openDetail(sel.code);
  }

  async function openDetail(code) {
    state.selectedCode = code;
    state.page = "detail";
    render();
    const d = await ensureDetail(code);
    if (state.page === "detail" && d) {
      if (window.DividendDetailPro) window.DividendDetailPro.renderDetailPro(document.getElementById("workspace"), state, d, helpers);
      else renderDetail(document.getElementById("workspace"), state, d, helpers);
    }
  }

  async function triggerRefresh(mode) {
    const r = await fetch("/api/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }) });
    const j = await r.json();
    state.refreshState = j.state || {};
    updateRefreshBanner();
    startPoll();
  }

  function updateRefreshBanner() {
    const el = document.getElementById("refreshBanner");
    const rs = state.refreshState || {};
    if (rs.running) { el.classList.remove("hidden"); el.textContent = `后台正在动态更新全部个股（含双指数成分与1/3/5年分位，启动于 ${rs.started_at}）…`; }
    else if (rs.finished_at && rs.ok === true) { el.classList.remove("hidden"); el.textContent = `全部个股更新完成（${rs.finished_at}），看板与宋体 Excel 已同步。`; }
    else if (rs.finished_at && rs.ok === false) { el.classList.remove("hidden"); el.textContent = `更新异常（${rs.finished_at}），请进入「数据维护」查看日志。`; }
    else el.classList.add("hidden");
  }

  function startPoll() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      const r = await fetch("/api/refresh/status");
      const rs = await r.json();
      const wasRunning = state.refreshState && state.refreshState.running;
      state.refreshState = rs;
      updateRefreshBanner();
      if (!rs.running) {
        clearInterval(pollTimer); pollTimer = null;
        if (wasRunning && rs.ok) { state.detailCache = {}; await loadDashboard(); }
        else if (state.page === "data") render();
      }
    }, 2500);
  }

  const helpers = { sortRows, rerender: render, openDetail, goPage: (p) => { state.page = p; render(); }, triggerRefresh };

  async function loadSignalsOutcomes() {
    const r = await fetch("/api/signals/outcomes");
    state.outcomesData = await r.json();
    if (state.page === "signals") render();
  }

  async function loadDataOverview() {
    const r = await fetch("/api/data/overview");
    state.dataOverview = await r.json();
    if (state.page === "data") render();
  }

  function render() {
    updateChrome();
    const root = document.getElementById("workspace");
    if (state.page === "pool") renderPool(root);
    else if (state.page === "warnings") renderWarnings(root, state, helpers);
    else if (state.page === "signals") {
      if (window.DividendV4Pages) window.DividendV4Pages.renderSignalsPage(root, state, helpers);
      if (!state.outcomesData) loadSignalsOutcomes();
    } else if (state.page === "data") {
      renderDataPage(root, state, helpers);
      if (!state.dataOverview) loadDataOverview();
    } else if (state.page === "detail") {
      const code = state.selectedCode || (state.watchlist[0] && state.watchlist[0].code);
      if (window.DividendDetailPro) window.DividendDetailPro.renderDetailPro(root, state, state.detailCache[code] || null, helpers);
      else renderDetail(root, state, state.detailCache[code] || null, helpers);
      if (code && !state.detailCache[code]) openDetail(code);
    }
  }

  async function loadDashboard() {
    const r = await fetch("/api/dashboard");
    const d = await r.json();
    state.meta = d.meta || {};
    state.watchlist = d.watchlist || [];
    state.savedViews = d.saved_views || [];
    state.fuyao = d.fuyao || {};
    if (!state.selectedCode && state.watchlist.length) state.selectedCode = state.watchlist[0].code;
    render();
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#mainNav .nav-item").forEach((b) => {
      b.onclick = () => {
        state.page = b.dataset.page;
        state.colMenuOpen = false;
        if (state.page === "signals") state.outcomesData = null;
        if (state.page === "data") state.dataOverview = null;
        render();
        if (state.page === "detail" && state.selectedCode) openDetail(state.selectedCode);
      };
    });
    const si = document.getElementById("globalSearchInput");
    si.addEventListener("input", () => { state.search = si.value; state.pageNum = 1; render(); });
    document.getElementById("globalSearchBtn").onclick = () => { state.search = si.value; state.pageNum = 1; render(); };
    document.getElementById("topRefreshBtn").onclick = () => triggerRefresh("index");
    loadDashboard();
  });
})();
