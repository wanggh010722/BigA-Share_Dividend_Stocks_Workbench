/* 红利研究院 V5 - 资深研究员专属 SVG 图表（10年分红周期双轴图 + 4年现金流瀑布图） */
(function () {
  const tip = () => document.getElementById("chartTooltip");
  function showTip(evt, html) {
    const el = tip();
    if (!el) return;
    el.innerHTML = html;
    el.classList.remove("hidden");
    el.style.left = Math.min(window.innerWidth - 210, evt.clientX + 12) + "px";
    el.style.top = Math.max(10, evt.clientY - 52) + "px";
  }
  function hideTip() { const el = tip(); if (el) el.classList.add("hidden"); }

  function renderDividendCycleChart(container, cycle) {
    if (!container) return;
    if (!cycle || !cycle.length) {
      container.innerHTML = '<div style="padding:26px;text-align:center;color:#94a3b8;font-size:12px;">暂无多年完整归属财年分红记录</div>';
      return;
    }
    const W = 520, H = 205, pL = 44, pR = 42, pT = 16, pB = 24;
    const pw = W - pL - pR, ph = H - pT - pB;
    const dMax = Math.max(0.1, ...cycle.map((x) => Number(x.dps || 0))) * 1.18;
    const pVals = cycle.map((x) => x.payout_pct).filter((v) => v != null && v > 0 && v < 180);
    const prMax = Math.max(60, ...(pVals.length ? pVals : [80])) * 1.1;
    const slot = pw / cycle.length;
    const bw = Math.min(28, slot * 0.56);
    const yD = (v) => pT + ph - (v / dMax) * ph;
    const yR = (v) => pT + ph - (Math.min(prMax, Math.max(0, v)) / prMax) * ph;

    const grids = [0, 0.5, 1].map((t) => {
      const y = (pT + ph * t).toFixed(1);
      return `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="#f1eceb"/>
        <text x="${pL - 5}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="#6b5e5d">${(dMax * (1 - t)).toFixed(2)}</text>
        <text x="${W - pR + 5}" y="${Number(y) + 3}" text-anchor="start" font-size="10" fill="#b45309">${(prMax * (1 - t)).toFixed(0)}%</text>`;
    }).join("");

    let lineD = "", started = false;
    const bars = cycle.map((x, i) => {
      const cx = pL + slot * (i + 0.5);
      const y = yD(x.dps);
      const col = x.is_cut ? "#d97706" : "#8f2633";
      if (x.payout_pct != null && x.payout_pct > 0 && x.payout_pct < 180) {
        lineD += `${started ? "L" : "M"}${cx.toFixed(1)},${yR(x.payout_pct).toFixed(1)} `;
        started = true;
      } else { started = false; }
      const tipTxt = `<strong>${x.fiscal_year} 财年</strong><br/>每股分红：${Number(x.dps).toFixed(4)} 元${x.dps_yoy_pct != null ? `（同比 ${x.dps_yoy_pct >= 0 ? "+" : ""}${x.dps_yoy_pct}%）` : ""}<br/>派息率：${x.payout_pct != null ? x.payout_pct + "%" : "-"} ｜ 派息 ${x.pay_count} 次${x.is_cut ? "<br/><span style='color:#fcd34d'>⚠ 较上年降息</span>" : ""}`;
      return `<rect class="dc-hit" data-tip="${tipTxt.replace(/"/g, "&quot;")}" x="${(cx - bw / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(2, pT + ph - y).toFixed(1)}" rx="2" fill="${col}"/>
        <text x="${cx.toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="#6b5e5d">${String(x.fiscal_year).slice(-2)}</text>`;
    }).join("");

    const pts = cycle.map((x, i) => {
      if (x.payout_pct == null || x.payout_pct <= 0 || x.payout_pct >= 180) return "";
      const cx = pL + slot * (i + 0.5);
      return `<circle cx="${cx.toFixed(1)}" cy="${yR(x.payout_pct).toFixed(1)}" r="2.8" fill="#b45309" stroke="#fff" stroke-width="1"/>`;
    }).join("");

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
      ${grids}${bars}${lineD ? `<path d="${lineD}" fill="none" stroke="#b45309" stroke-width="1.6" stroke-dasharray="4 2"/>` : ""}${pts}
    </svg>`;
    container.querySelectorAll(".dc-hit").forEach((el) => {
      el.addEventListener("mousemove", (evt) => showTip(evt, el.getAttribute("data-tip")));
      el.addEventListener("mouseleave", hideTip);
    });
  }

  function renderWaterfallChart(container, wf, isFin) {
    if (!container) return;
    if (!wf || !wf.length) {
      container.innerHTML = '<div style="padding:26px;text-align:center;color:#94a3b8;font-size:12px;">暂无近 4 年现金流与分红对比数据</div>';
      return;
    }
    const W = 520, H = 205, pL = 48, pR = 14, pT = 16, pB = 24;
    const pw = W - pL - pR, ph = H - pT - pB;
    const series = isFin
      ? [["rev_bn", "营业收入", "#8f2633"], ["np_bn", "归母净利", "#c59b52"], ["div_total_bn", "估算分红", "#15803d"]]
      : [["ocf_bn", "经营现金流", "#8f2633"], ["capex_bn", "资本开支", "#94a3b8"], ["fcf_bn", "自由现金流", "#c59b52"], ["div_total_bn", "估算分红", "#15803d"]];
    const vals = wf.flatMap((r) => series.map(([k]) => r[k])).filter((v) => v != null).map(Number);
    if (!vals.length) { container.innerHTML = '<div style="padding:26px;text-align:center;color:#94a3b8;font-size:12px;">无有效金额序列</div>'; return; }
    const vMin = Math.min(0, ...vals), vMax = Math.max(1, ...vals) * 1.14;
    const yOf = (v) => pT + ph - ((v - vMin) / Math.max(0.01, vMax - vMin)) * ph;
    const y0 = yOf(0);
    const slot = pw / wf.length;
    const bw = Math.min(20, (slot * 0.78) / series.length);

    const grids = [0, 0.5, 1].map((t) => {
      const val = vMax - (vMax - vMin) * t;
      const y = (pT + ph * t).toFixed(1);
      return `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="#f1eceb"/>
        <text x="${pL - 5}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="#6b5e5d">${val.toFixed(0)}亿</text>`;
    }).join("");

    const bars = wf.map((r, i) => {
      const xStart = pL + slot * i + (slot - bw * series.length - (series.length - 1) * 2) / 2;
      const rects = series.map(([k, lbl, col], j) => {
        const v = r[k];
        if (v == null) return "";
        const x = xStart + j * (bw + 2);
        const y = Math.min(y0, yOf(v));
        const h = Math.max(1.5, Math.abs(yOf(v) - y0));
        return `<rect class="wf-hit" data-tip="<strong>${r.fiscal_year} ${lbl}</strong>: ${Number(v).toFixed(2)} 亿元" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${col}"/>`;
      }).join("");
      return `${rects}<text x="${(pL + slot * (i + 0.5)).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="#6b5e5d">${r.fiscal_year}</text>`;
    }).join("");

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
      ${grids}<line x1="${pL}" y1="${y0.toFixed(1)}" x2="${W - pR}" y2="${y0.toFixed(1)}" stroke="#cbd5e1"/>${bars}
    </svg>`;
    container.querySelectorAll(".wf-hit").forEach((el) => {
      el.addEventListener("mousemove", (evt) => showTip(evt, el.getAttribute("data-tip")));
      el.addEventListener("mouseleave", hideTip);
    });
  }

  window.DividendProCharts = { renderDividendCycleChart, renderWaterfallChart };
})();
