/* 红利研究院 V4 - 信号与后验页、三态规则核查、公告排雷与数据源概览 */
(function () {
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, suffix = "", dec = 2) => (v == null || Number.isNaN(Number(v)) ? "-" : Number(v).toFixed(dec) + suffix);

  const EV_LBL = {
    enter_hit: "新进击球区", exit_hit: "退出击球区", new_flag: "新增硬红旗",
    clear_flag: "解除硬红旗", dy_rank_break_80: "股息分位破80%", px_rank_drop_20: "股价分位破20%",
    div_freq_shift: "派息节奏变动",
  };

  function statusTag(st) {
    if (st === "pass" || st === "ok" || st === "sent") return `<span class="st-pass">${esc(st === "pass" ? "通过" : st)}</span>`;
    if (st === "fail" || st === "degraded" || st === "stale") return `<span class="st-fail">${esc(st === "fail" ? "未通过" : st)}</span>`;
    return `<span class="st-miss">${esc(st === "missing" ? "缺失" : st)}</span>`;
  }

  function renderRuleChecksCard(checks) {
    if (!checks || !checks.length) return "";
    return `<div class="card">
      <div class="table-title" style="margin-bottom:8px;">准入与硬筛选三态核查（缺失不计入通过）</div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>核查项</th><th class="ta-r">当前值</th><th class="ta-c">阈值要求</th><th class="ta-c">状态</th><th>说明</th></tr></thead>
        <tbody>${checks.map((it) => `<tr>
          <td>${esc(it.label)}</td>
          <td class="ta-r num">${it.current_value == null ? "-" : esc(it.current_value)}</td>
          <td class="ta-c num">${esc(it.threshold)}</td>
          <td class="ta-c">${statusTag(it.status)}</td>
          <td style="color:#64748b">${esc(it.reason || "-")}</td>
        </tr>`).join("")}</tbody>
      </table></div>
    </div>`;
  }

  function renderAnnouncementBox(notice, code, onUpdated) {
    const items = (notice && notice.items) || [];
    const st = (notice && notice.status) || "not_checked";
    const cls = st === "available" ? "diag-ok" : (st === "unavailable" ? "diag-warn" : "");
    return `<div class="card" id="noticeCard">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <span class="table-title">公告排雷副驾驶（严格隔离，不改财务分）</span>
        <button class="btn btn-sm btn-outline-blue" id="btnCheckNotice">按需检查近90天公告</button>
      </div>
      <div class="diag-box ${cls}" style="${!cls ? "background:#f8fafc;border-color:#cbd5e1;color:#475569;" : ""}">
        状态：<strong>${esc(st)}</strong>（来源类型：observed 确定性关键词分类）｜${esc((notice && notice.summary_text) || "尚未检查")}
        ${notice && notice.checked_at ? `<span style="margin-left:6px;color:#64748b;">[${esc(notice.checked_at)}]</span>` : ""}
      </div>
      ${items.length ? `<div class="notice-list">${items.map((it) => `
        <div class="notice-item ${it.category === "risk" ? "risk" : (it.category === "dividend_or_positive" ? "pos" : "")}">
          <div>${it.url ? `<a href="${esc(it.url)}" target="_blank" rel="noopener noreferrer" style="color:#701b26;text-decoration:none;font-weight:500;">${esc(it.title)}</a>` : esc(it.title)}</div>
          <div class="notice-meta">${esc(it.published_date || "-")} · ${esc(it.source || "")}${it.tags && it.tags.length ? ` · <strong>${esc(it.tags.join(" / "))}</strong>` : ""}</div>
        </div>`).join("")}</div>` : ""}
    </div>`;
  }

  function renderTimelineCard(timeline) {
    const evs = (timeline && timeline.events) || [];
    const snaps = (timeline && timeline.snapshots) || [];
    return `<div class="card">
      <div class="table-title" style="margin-bottom:8px;">历史快照与冻结信号轨迹</div>
      ${evs.length ? `<div class="table-wrap" style="margin-bottom:8px;"><table class="data-table">
        <thead><tr><th>日期</th><th>事件</th><th class="ta-r">当时价</th><th class="ta-r">股息率</th><th class="ta-c">五维分</th><th>规则版本</th><th>详情</th></tr></thead>
        <tbody>${evs.map((e) => `<tr>
          <td class="num">${esc(e.event_date)}</td>
          <td><span class="tag-mini t-chg">${esc(EV_LBL[e.event_type] || e.event_type)}</span></td>
          <td class="ta-r num">${fmt(e.price)}</td>
          <td class="ta-r num">${fmt(e.dy_fy_pct, "%")}</td>
          <td class="ta-c num">${fmt(e.score, "", 1)}</td>
          <td style="color:#64748b">${esc(e.rule_version)}</td>
          <td style="color:#475569">${esc(e.details || "-")}</td>
        </tr>`).join("")}</tbody></table></div>` : '<div style="font-size:12px;color:#64748b;margin-bottom:6px;">尚无冻结信号跃迁事件（首次更新或满足状态跃迁时自动记录）。</div>'}
      <div style="font-size:11px;color:#64748b;">已保留历史快照切片 ${snaps.length} 期${snaps.length ? `（${esc(snaps[snaps.length - 1].snapshot_date)} 至 ${esc(snaps[0].snapshot_date)}）` : ""}。</div>
    </div>`;
  }

  function renderSignalsPage(root, state, helpers) {
    const data = state.outcomesData;
    if (!data) {
      root.innerHTML = '<div class="loading-box">正在加载冻结信号与后验校验统计…</div>';
      return;
    }
    const stats = data.stats || [];
    const events = data.events || [];
    root.innerHTML = `
      <div class="card">
        <div class="table-head-bar" style="padding:0 0 10px 0;margin-bottom:10px;">
          <span class="table-title">中长周期后验校验统计（30 / 90 / 180 / 365 天含息总回报）</span>
          <span style="font-size:11px;color:#64748b;">保守样本门槛：≥ ${data.min_completed_samples || 30} 条已完成样本</span>
        </div>
        ${stats.length ? `<div class="table-wrap"><table class="data-table">
          <thead><tr><th>事件类型</th><th class="ta-c">评估窗口</th><th class="ta-r">总样本</th><th class="ta-r">已完成</th><th class="ta-r">均含息回报</th><th class="ta-r">正收益占比</th><th class="ta-r">均最大不利波动</th><th class="ta-r">次年不降息比</th><th>统计说明</th></tr></thead>
          <tbody>${stats.map((st) => `<tr>
            <td>${esc(EV_LBL[st.event_type] || st.event_type)}</td>
            <td class="ta-c num">${st.horizon_days}天</td>
            <td class="ta-r num">${st.total_samples}</td>
            <td class="ta-r num">${st.completed_samples}</td>
            <td class="ta-r num">${fmt(st.avg_total_return_pct, "%")}</td>
            <td class="ta-r num">${fmt(st.positive_return_rate_pct, "%", 1)}</td>
            <td class="ta-r num">${fmt(st.avg_mae_pct, "%")}</td>
            <td class="ta-r num">${fmt(st.next_fy_no_cut_rate_pct, "%", 1)}</td>
            <td style="color:${st.sample_sufficient ? "#166534" : "#64748b"}">${esc(st.note || "样本充足")}</td>
          </tr>`).join("")}</tbody></table></div>` : '<div style="padding:18px;color:#64748b;text-align:center;">尚无后验评估记录，先执行一次更新建立首日冻结基线。</div>'}
      </div>
      <div class="card table-card">
        <div class="table-head-bar"><span class="table-title">冻结信号事件明细（共 ${events.length} 条）</span></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>日期</th><th>股票</th><th>事件</th><th class="ta-r">当时价</th><th class="ta-r">股息率</th><th class="ta-r">股息5Y分位</th><th class="ta-c">五维分</th><th>质量</th><th>规则版本</th><th>说明</th></tr></thead>
          <tbody>${events.length ? events.map((e) => `<tr>
            <td class="num">${esc(e.event_date)}</td>
            <td><span class="stock-link" data-open="${esc(e.code)}">${esc(e.name)}</span><span class="code-sub num">${esc(e.code)}</span></td>
            <td><span class="tag-mini t-chg">${esc(EV_LBL[e.event_type] || e.event_type)}</span></td>
            <td class="ta-r num">${fmt(e.price)}</td>
            <td class="ta-r num">${fmt(e.dy_fy_pct, "%")}</td>
            <td class="ta-r num">${fmt(e.dy_pct_rank_5y, "%", 1)}</td>
            <td class="ta-c num">${fmt(e.score, "", 1)}</td>
            <td>${statusTag(e.score_quality === "ok" ? "pass" : (e.score_quality === "partial" ? "partial" : "missing"))}</td>
            <td style="color:#64748b">${esc(e.rule_version)}</td>
            <td style="color:#475569">${esc(e.details || "-")}</td>
          </tr>`).join("") : '<tr><td colspan="10" class="ta-c" style="padding:28px;color:#94a3b8;">暂无冻结信号事件</td></tr>'}</tbody>
        </table></div>
      </div>`;
    root.querySelectorAll("[data-open]").forEach((el) => { el.onclick = () => helpers.openDetail(el.dataset.open); });
  }

  function renderDataOverviewSection(ov) {
    if (!ov) return '<div class="card"><div style="color:#64748b;font-size:12px;">正在读取数据源健康概览…</div></div>';
    const cal = ov.calendar || {};
    const sq = ov.score_quality_counts || {};
    const nf = ov.notifier || {};
    const runs = ov.recent_runs || [];
    const warns = ov.warnings || [];
    return `<div class="card">
      <div class="table-title" style="margin-bottom:8px;">只读数据能力与运行健康概览（脱敏，不含密钥）</div>
      <div class="ov-grid">
        <div class="kv-box"><div class="k">A股交易日历 / 阶段</div><div class="v">${esc(cal.source || "-")} ｜ ${esc(cal.market_phase || "-")} ｜ 最近收盘 ${esc(cal.last_completed_trade_date || "-")}</div></div>
        <div class="kv-box"><div class="k">评分完整度（ok / partial / missing）</div><div class="v num">${sq.ok || 0} / ${sq.partial || 0} / ${sq.missing || 0}（含硬筛选缺项标的 ${ov.filter_missing_stocks || 0} 只）</div></div>
        <div class="kv-box"><div class="k">边缘告警渠道</div><div class="v">企业微信：${nf.wechat_configured ? "已配置" : "未配置"} ｜ 飞书：${nf.feishu_configured ? "已配置" : "未配置"} ｜ 冷却 ${nf.cooldown_days || 7} 天</div></div>
        <div class="kv-box"><div class="k">健康警告</div><div class="v" style="color:${warns.length ? "#a34e10" : "#166534"}">${warns.length ? esc(warns.join("；")) : "全部正常"}</div></div>
      </div>
      <div style="margin-top:10px;" class="table-wrap"><table class="data-table">
        <thead><tr><th>trace_id</th><th>模式</th><th>状态</th><th class="ta-r">总标的</th><th class="ta-r">分红更新</th><th class="ta-r">last-good兜底</th><th class="ta-r">耗时(s)</th><th>完成时间</th></tr></thead>
        <tbody>${runs.length ? runs.map((r) => `<tr>
          <td class="num">${esc(r.trace_id)}</td><td>${esc(r.mode)}</td><td>${statusTag(r.status)}</td>
          <td class="ta-r num">${r.total_codes}</td><td class="ta-r num">${r.updated_div_codes}</td>
          <td class="ta-r num">${r.stale_div_codes}</td><td class="ta-r num">${fmt(r.duration_sec, "", 1)}</td>
          <td class="num">${esc(r.finished_at)}</td>
        </tr>`).join("") : '<tr><td colspan="8" class="ta-c" style="padding:14px;color:#94a3b8;">尚无 V4 运行诊断记录</td></tr>'}</tbody>
      </table></div>
      <div class="form-row" style="margin-top:10px;">
        <button class="btn btn-sm btn-outline-blue" id="dmAlertDryRun">预览边际异动告警（dry-run 不发送）</button>
        <span id="dmAlertMsg" style="font-size:12px;color:#64748b"></span>
      </div>
      <pre id="dmAlertPreview" class="log-box hidden" style="margin-top:8px;"></pre>
    </div>`;
  }

  window.DividendV4Pages = { renderRuleChecksCard, renderAnnouncementBox, renderTimelineCard, renderSignalsPage, renderDataOverviewSection, statusTag, EV_LBL };
})();
