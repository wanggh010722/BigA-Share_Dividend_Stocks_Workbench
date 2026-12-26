/* 红利研究院 - 主控制器（方案B：双行顶部筛选栏 + 左表右速览抽屉） */
(function () {
  const { renderRadar, renderWarnings, renderDetail, renderDataPage, sigHtml, scorePill, badges, fmt, esc } = window.DividendPages;

  const EXTRA_COLS = [
    ["dy_365d_pct", "365天对照", "%"],
    ["effective_target_yield_pct", "动态买点", "%"],
    ["fcf_3y_to_div_3y", "3年FCF/分红", "x"],
    ["dy_pct_rank_5y", "5年分位", "%"],
    ["pe_ttm", "PE", ""],
    ["pb", "PB", ""],
    ["consecutive_div_years", "连红年数", ""],
  ];

  const state = {
    page: "pool",
    meta: {},
    watchlist: [],
    radar: [],
    savedViews: [],
    fuyao: {},
    refreshState: {},
    search: "",
    tier: "ALL",
    sig: "ALL",
    sector: "ALL",
    minDy: 0,
    minScore: 0,
    noFlag: false,
    onlyHf: false,
    bothIdx: false,
    sortKey: "score",
    sortDir: "desc",
    pageNum: 1,
    pageSize: 15,
    selectedCode: "",
    detailCache: {},
    colMenuOpen: false,
    visibleExtras: { dy_365d_pct: false, effective_target_yield_pct: false, fcf_3y_to_div_3y: false, dy_pct_rank_5y: true, pe_ttm: false, pb: false, consecutive_div_years: false },
    radarOnlyBoth: false,
    radarNoFlag: false,
    radarSortKey: "dy_fy_pct",
    radarSortDir: "desc",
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
      if (state.tier !== "ALL" && !String(r.tier || "").startsWith(state.tier)) return false;
      if (state.sig !== "ALL" && !String(r.action_signal || "").includes(state.sig)) return false;
      if (state.sector !== "ALL" && r.sector !== state.sector) return false;
      if (state.minDy > 0 && (r.dy_fy_pct == null || r.dy_fy_pct < state.minDy)) return false;
      if (state.minScore > 0 && (r.score == null || r.score < state.minScore)) return false;
      if (state.noFlag && (r.red_flag_count || 0) > 0) return false;
      if (state.onlyHf && !r.hard_filter_pass) return false;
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
    const titles = { pool: "核心红利池", radar: "双指数雷达", detail: "个股深度透视", warnings: "排雷预警中心", data: "数据维护" };
    document.getElementById("pagePill").textContent = titles[state.page] || "核心红利池";
    document.querySelectorAll("#mainNav .nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === state.page));
    const warnCnt = state.watchlist.filter((r) => (r.red_flag_count || 0) > 0).length;
    document.getElementById("navWarnBadge").textContent = warnCnt;
    document.getElementById("topMetaText").textContent = `行情 ${state.meta.last_trade_date || "-"} · 10Y国债 ${fmt(state.meta.rf_yield, "%")}`;
    document.getElementById("sidebarMeta").innerHTML = `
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
            ${[["ALL", "全部"], ["T1", "T1压舱石"], ["T2", "T2稳健"], ["T3", "T3弹性"]].map(([k, l]) => `<button class="pill ${state.tier === k ? "active" : ""}" data-tier="${k}">${l}</button>`).join("")}
          </div>
          <div class="pill-group"><span class="group-label">信号：</span>
            ${[["ALL", "全部"], ["击球区", "击球区"], ["观察", "观察"], ["预警", "预警"], ["回调", "待回调"]].map(([k, l]) => `<button class="pill ${state.sig === k ? "active" : ""}" data-sig="${k}">${l}</button>`).join("")}
          </div>
          <label class="chk-label"><input type="checkbox" id="chkNoFlag" ${state.noFlag ? "checked" : ""}/>仅无红旗</label>
          <label class="chk-label"><input type="checkbox" id="chkOnlyHf" ${state.onlyHf ? "checked" : ""}/>仅过硬筛选</label>
          <label class="chk-label"><input type="checkbox" id="chkBothIdx" ${state.bothIdx ? "checked" : ""}/>双指数重合</label>
        </div>
        <div class="filter-row">
          <select id="selSector" class="ctrl-select"><option value="ALL">赛道：全部</option>${sectors.map((s) => `<option value="${esc(s)}" ${state.sector === s ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
          <select id="selMinDy" class="ctrl-select">
            <option value="0" ${state.minDy === 0 ? "selected" : ""}>股息率：不限</option>
            <option value="3.5" ${state.minDy === 3.5 ? "selected" : ""}>股息率 ≥ 3.5%</option>
            <option value="4.5" ${state.minDy === 4.5 ? "selected" : ""}>股息率 ≥ 4.5%</option>
            <option value="5.5" ${state.minDy === 5.5 ? "selected" : ""}>股息率 ≥ 5.5%</option>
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

      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">筛选标的数</div><div class="kpi-val num">${rows.length} <span style="font-size:13px;font-weight:400;color:#64748b">只</span></div><div class="kpi-sub">核心池共 ${state.watchlist.length} 只</div></div>
        <div class="kpi-card"><div class="kpi-label">击球区标的</div><div class="kpi-val accent num">${hitCnt} <span style="font-size:13px;font-weight:400;color:#64748b">只</span></div><div class="kpi-sub">占比 ${rows.length ? (hitCnt / rows.length * 100).toFixed(1) : "0.0"}%</div></div>
        <div class="kpi-card"><div class="kpi-label">平均财年股息率</div><div class="kpi-val num">${fmt(avgDy, "%")}</div><div class="kpi-sub">已剔除1.5年叠期虚高</div></div>
        <div class="kpi-card"><div class="kpi-label">10Y国债基准</div><div class="kpi-val num">${fmt(state.meta.rf_yield, "%")}</div><div class="kpi-sub">利差 ${avgDy != null ? "+" + (avgDy - state.meta.rf_yield).toFixed(2) + "%" : "-"}</div></div>
      </div>

      <div class="split-grid">
        <div class="card table-card">
          <div class="table-head-bar">
            <span class="table-title">核心红利标的（点击任意行右侧实时速览，点击蓝色简称直达深度透视）</span>
            <div class="col-pop-wrap">
              <button class="btn btn-sm btn-default" id="btnColMenu">列配置 ▾</button>
              <div id="colPop" class="col-pop ${state.colMenuOpen ? "" : "hidden"}">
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
                  <td class="ta-r num">${fmt(r.official_roe_pct, "%")}</td>
                  ${activeExtras.map(([k, , suf]) => `<td class="ta-r num">${k === "consecutive_div_years" ? (r[k] ?? "-") : fmt(r[k], suf, k === "dy_pct_rank_5y" ? 1 : 2)}</td>`).join("")}
                  <td class="ta-c">${scorePill(r.score)}</td>
                  <td class="ta-c">${sigHtml(r.action_signal)}</td>
                </tr>`).join("") : '<tr><td colspan="12" class="ta-c" style="padding:36px;color:#94a3b8;">没有符合当前条件的标的，请放宽筛选或点击重置。</td></tr>'}
              </tbody>
            </table>
          </div>
          <div class="pager">
            <span>共 ${rows.length} 条 · 第 ${state.pageNum} / ${totalPages} 页</span>
            <div class="pager-btns">
              <select id="selPageSize" class="ctrl-select" style="height:26px;">
                ${[15, 25, 60].map((n) => `<option value="${n}" ${state.pageSize === n ? "selected" : ""}>${n}条/页</option>`).join("")}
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
          <div class="pv-title">${esc(s.name)} <span class="code-sub num" style="font-size:12px;">${esc(s.code)}</span></div>
          <div class="pv-sub">${esc(s.sector)} · ${esc(String(s.tier || "").split("-")[0])} · ${isFin ? "金融股不适用FCF" : `现金垫 ${fmt(s.cash_to_div_years, "年", 1)}`} · ${esc(s.div_freq_shift || "")}</div>
        </div>
        ${sigHtml(s.action_signal)}
      </div>
      <div class="pv-stats">
        <div class="pv-stat"><div class="l">财年股息率</div><div class="v num">${fmt(s.dy_fy_pct, "%")}</div></div>
        <div class="pv-stat"><div class="l">365天对照</div><div class="v num">${fmt(s.dy_365d_pct, "%")}</div></div>
        <div class="pv-stat"><div class="l">动态买点</div><div class="v num" style="color:#1677ff">${fmt(s.effective_target_yield_pct, "%")}</div></div>
        <div class="pv-stat"><div class="l">5年分位</div><div class="v num">${fmt(s.dy_pct_rank_5y, "%", 1)}</div></div>
      </div>
      <div class="chart-box">
        <div class="chart-title"><span>近5年股价与历史股息率通道</span><span class="chart-legend"><span style="color:#1677ff">— 价</span><span style="color:#d97706">-- 息</span></span></div>
        <div id="pvDualChart"><div style="padding:26px;text-align:center;color:#94a3b8;font-size:11px;">加载中…</div></div>
      </div>
      <div class="chart-box">
        <div class="chart-title"><span>${isFin ? "近4年营收与归母净利(亿)" : "近4年归母净利与FCF(亿)"}</span><span class="chart-legend"><span style="color:#1677ff">■ ${isFin ? "营收" : "净利"}</span><span style="color:#0891b2">■ ${isFin ? "净利" : "FCF"}</span></span></div>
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
        <span style="font-size:11px;color:#64748b">连红 ${s.consecutive_div_years ?? "-"} 年 · 派息率 ${fmt(s.payout_ratio_pct, "%")}</span>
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
    root.querySelector("#chkNoFlag").onchange = (e) => { state.noFlag = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkOnlyHf").onchange = (e) => { state.onlyHf = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#chkBothIdx").onchange = (e) => { state.bothIdx = e.target.checked; state.pageNum = 1; render(); };
    root.querySelector("#selSector").onchange = (e) => { state.sector = e.target.value; state.pageNum = 1; render(); };
    root.querySelector("#selMinDy").onchange = (e) => { state.minDy = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#selMinScore").onchange = (e) => { state.minScore = parseFloat(e.target.value); state.pageNum = 1; render(); };
    root.querySelector("#btnReset").onclick = () => {
      state.tier = "ALL"; state.sig = "ALL"; state.sector = "ALL"; state.minDy = 0; state.minScore = 0;
      state.noFlag = false; state.onlyHf = false; state.bothIdx = false; state.search = ""; state.pageNum = 1;
      document.getElementById("globalSearchInput").value = "";
      render();
    };
    root.querySelector("#btnSaveView").onclick = async () => {
      const name = window.prompt("请输入常用筛选视图名称（如：高息无雷消费）：");
      if (!name || !name.trim()) return;
      const cfg = { tier: state.tier, sig: state.sig, sector: state.sector, minDy: state.minDy, minScore: state.minScore, noFlag: state.noFlag, onlyHf: state.onlyHf, bothIdx: state.bothIdx };
      const r = await fetch("/api/views", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: name.trim(), config: cfg }) });
      const j = await r.json();
      if (j.ok) { state.savedViews = j.saved_views; render(); }
    };
    root.querySelectorAll("[data-apply-view]").forEach((el) => {
      el.onclick = () => {
        const v = state.savedViews.find((x) => String(x.id) === el.dataset.applyView);
        if (!v) return;
        const c = JSON.parse(v.config_json || "{}");
        Object.assign(state, { tier: c.tier || "ALL", sig: c.sig || "ALL", sector: c.sector || "ALL", minDy: c.minDy || 0, minScore: c.minScore || 0, noFlag: !!c.noFlag, onlyHf: !!c.onlyHf, bothIdx: !!c.bothIdx, pageNum: 1 });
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
    root.querySelectorAll("tbody tr[data-row]").forEach((tr) => {
      tr.onclick = () => { state.selectedCode = tr.dataset.row; render(); };
    });
    root.querySelectorAll("[data-open]").forEach((el) => {
      el.onclick = (e) => { e.stopPropagation(); openDetail(el.dataset.open); };
    });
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
    if (state.page === "detail" && d) renderDetail(document.getElementById("workspace"), state, d, helpers);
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
    if (rs.running) {
      el.classList.remove("hidden");
      el.textContent = `后台正在执行 ${rs.mode} 数据更新（启动于 ${rs.started_at}），完成后将自动刷新页面…`;
    } else if (rs.finished_at && rs.ok === true) {
      el.classList.remove("hidden");
      el.textContent = `数据更新已完成（${rs.finished_at}），看板与宋体 Excel 已同步为最新结果。`;
    } else if (rs.finished_at && rs.ok === false) {
      el.classList.remove("hidden");
      el.textContent = `数据更新异常（${rs.finished_at}），请进入「数据维护」查看日志。`;
    } else {
      el.classList.add("hidden");
    }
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
        clearInterval(pollTimer);
        pollTimer = null;
        if (wasRunning && rs.ok) {
          state.detailCache = {};
          await loadDashboard();
        } else if (state.page === "data") {
          render();
        }
      }
    }, 2500);
  }

  const helpers = {
    sortRows, rerender: render, openDetail,
    goPage: (p) => { state.page = p; render(); },
    triggerRefresh,
  };

  function render() {
    updateChrome();
    const root = document.getElementById("workspace");
    if (state.page === "pool") renderPool(root);
    else if (state.page === "radar") renderRadar(root, state, helpers);
    else if (state.page === "warnings") renderWarnings(root, state, helpers);
    else if (state.page === "data") renderDataPage(root, state, helpers);
    else if (state.page === "detail") {
      const code = state.selectedCode || (state.watchlist[0] && state.watchlist[0].code);
      renderDetail(root, state, state.detailCache[code] || null, helpers);
      if (code && !state.detailCache[code]) openDetail(code);
    }
  }

  async function loadDashboard() {
    const r = await fetch("/api/dashboard");
    const d = await r.json();
    state.meta = d.meta || {};
    state.watchlist = d.watchlist || [];
    state.radar = d.radar || [];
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
        render();
        if (state.page === "detail" && state.selectedCode) openDetail(state.selectedCode);
      };
    });
    const si = document.getElementById("globalSearchInput");
    si.addEventListener("input", () => { state.search = si.value; state.pageNum = 1; render(); });
    document.getElementById("globalSearchBtn").onclick = () => { state.search = si.value; state.pageNum = 1; render(); };
    document.getElementById("topRefreshBtn").onclick = () => triggerRefresh("watchlist");
    loadDashboard();
  });
})();
