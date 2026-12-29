/* 红利研究院 - 纯离线高清 SVG 图表模块（零外部 CDN 依赖） */
(function () {
  const tip = () => document.getElementById("chartTooltip");

  function showTip(evt, html) {
    const el = tip();
    if (!el) return;
    el.innerHTML = html;
    el.classList.remove("hidden");
    const x = Math.min(window.innerWidth - 180, evt.clientX + 12);
    const y = Math.max(10, evt.clientY - 48);
    el.style.left = x + "px";
    el.style.top = y + "px";
  }
  function hideTip() {
    const el = tip();
    if (el) el.classList.add("hidden");
  }

  function renderDualAxisChart(container, series, opts = {}) {
    if (!container) return;
    const data = (series || []).filter((d) => d.close_price != null);
    if (data.length < 3) {
      container.innerHTML = '<div style="padding:26px 8px;text-align:center;color:#94a3b8;font-size:12px;">暂无历史日K通道数据</div>';
      return;
    }
    const W = opts.width || 420;
    const H = opts.height || 165;
    const padL = 40, padR = 40, padT = 10, padB = 22;
    const pw = W - padL - padR, ph = H - padT - padB;

    const pVals = data.map((d) => Number(d.close_price));
    const pMin = Math.min(...pVals) * 0.94;
    const pMax = Math.max(...pVals) * 1.04;
    const dVals = data.map((d) => (d.hist_dy != null ? Number(d.hist_dy) : null)).filter((v) => v != null && v >= 0 && v < 20);
    const dMin = dVals.length ? Math.max(0, Math.min(...dVals) * 0.85) : 0;
    const dMax = dVals.length ? Math.max(dMin + 1, Math.max(...dVals) * 1.1) : 6;

    const xOf = (i) => padL + (i / Math.max(1, data.length - 1)) * pw;
    const yP = (v) => padT + ph - ((v - pMin) / Math.max(0.01, pMax - pMin)) * ph;
    const yD = (v) => padT + ph - ((v - dMin) / Math.max(0.01, dMax - dMin)) * ph;

    const pPath = data.map((d, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yP(d.close_price).toFixed(1)}`).join(" ");
    let dPath = "";
    let started = false;
    data.forEach((d, i) => {
      if (d.hist_dy != null && d.hist_dy >= 0 && d.hist_dy < 20) {
        dPath += `${started ? "L" : "M"}${xOf(i).toFixed(1)},${yD(d.hist_dy).toFixed(1)} `;
        started = true;
      } else {
        started = false;
      }
    });

    const grids = [0, 0.5, 1].map((t) => {
      const y = (padT + ph * t).toFixed(1);
      const pv = (pMax - (pMax - pMin) * t).toFixed(1);
      const dv = (dMax - (dMax - dMin) * t).toFixed(1) + "%";
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#f1f5f9" stroke-width="1"/>
        <text x="${padL - 4}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="#6b5e5d">${pv}</text>
        <text x="${W - padR + 4}" y="${Number(y) + 3}" text-anchor="start" font-size="10" fill="#b8860b">${dv}</text>`;
    }).join("");

    const xTicks = [0, Math.floor(data.length / 2), data.length - 1].map((idx) => {
      const lbl = String(data[idx].trade_date || "").slice(0, 7);
      return `<text x="${xOf(idx).toFixed(1)}" y="${H - 5}" text-anchor="${idx === 0 ? "start" : idx === data.length - 1 ? "end" : "middle"}" font-size="10" fill="#94a3b8">${lbl}</text>`;
    }).join("");

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;" class="dual-svg">
      ${grids}${xTicks}
      <path d="${pPath}" fill="none" stroke="#8f2633" stroke-width="1.8"/>
      ${dPath ? `<path d="${dPath}" fill="none" stroke="#b8860b" stroke-width="1.5" stroke-dasharray="4 3"/>` : ""}
      <line class="hover-line" x1="0" y1="${padT}" x2="0" y2="${H - padB}" stroke="#94a3b8" stroke-width="1" stroke-dasharray="2 2" visibility="hidden"/>
      <rect x="${padL}" y="${padT}" width="${pw}" height="${ph}" fill="transparent" class="hit-area"/>
    </svg>`;

    const svg = container.querySelector("svg");
    const hit = svg.querySelector(".hit-area");
    const hLine = svg.querySelector(".hover-line");
    hit.addEventListener("mousemove", (evt) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((evt.clientX - rect.left) / rect.width) * W;
      const ratio = Math.max(0, Math.min(1, (relX - padL) / pw));
      const idx = Math.round(ratio * (data.length - 1));
      const d = data[idx];
      const cx = xOf(idx).toFixed(1);
      hLine.setAttribute("x1", cx);
      hLine.setAttribute("x2", cx);
      hLine.setAttribute("visibility", "visible");
      showTip(evt, `<div><strong>${d.trade_date}</strong></div><div>不复权价：${Number(d.close_price).toFixed(2)} 元</div><div>历史股息率：${d.hist_dy != null ? Number(d.hist_dy).toFixed(2) + "%" : "-"}</div>`);
    });
    hit.addEventListener("mouseleave", () => {
      hLine.setAttribute("visibility", "hidden");
      hideTip();
    });
  }

  function renderGroupedBarChart(container, annual, isFin, opts = {}) {
    if (!container) return;
    if (!annual || !annual.length) {
      container.innerHTML = '<div style="padding:24px 8px;text-align:center;color:#94a3b8;font-size:12px;">暂无缓存的多年年报数据</div>';
      return;
    }
    const W = opts.width || 420;
    const H = opts.height || 152;
    const padL = 44, padR = 12, padT = 10, padB = 22;
    const pw = W - padL - padR, ph = H - padT - padB;
    const k1 = isFin ? "operating_income" : "parent_net_profit";
    const k2 = isFin ? "parent_net_profit" : "fcf";
    const l1 = isFin ? "营业收入" : "归母净利";
    const l2 = isFin ? "归母净利" : "自由现金流";

    const vals = annual.flatMap((r) => [r[k1], r[k2]]).filter((v) => v != null).map((v) => Number(v) / 1e8);
    if (!vals.length) {
      container.innerHTML = '<div style="padding:24px 8px;text-align:center;color:#94a3b8;font-size:12px;">无有效金额序列</div>';
      return;
    }
    const vMin = Math.min(0, Math.min(...vals));
    const vMax = Math.max(1, Math.max(...vals) * 1.12);
    const yOf = (v) => padT + ph - ((v - vMin) / Math.max(0.01, vMax - vMin)) * ph;
    const y0 = yOf(0);
    const slot = pw / annual.length;
    const bw = Math.min(26, slot * 0.30);

    const grids = [0, 0.5, 1].map((t) => {
      const val = vMax - (vMax - vMin) * t;
      const y = (padT + ph * t).toFixed(1);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#f1f5f9" stroke-width="1"/>
        <text x="${padL - 4}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="#64748b">${val.toFixed(0)}</text>`;
    }).join("");

    const bars = annual.map((r, i) => {
      const cx = padL + slot * (i + 0.5);
      const a = r[k1] != null ? Number(r[k1]) / 1e8 : null;
      const b = r[k2] != null ? Number(r[k2]) / 1e8 : null;
      const rect1 = a != null ? `<rect class="bar-hit" data-lbl="${r.fiscal_year} ${l1}: ${a.toFixed(2)}亿" x="${(cx - bw - 2).toFixed(1)}" y="${Math.min(y0, yOf(a)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, Math.abs(y0 - yOf(a))).toFixed(1)}" rx="2" fill="#8f2633"/>` : "";
      const rect2 = b != null ? `<rect class="bar-hit" data-lbl="${r.fiscal_year} ${l2}: ${b.toFixed(2)}亿" x="${(cx + 2).toFixed(1)}" y="${Math.min(y0, yOf(b)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, Math.abs(y0 - yOf(b))).toFixed(1)}" rx="2" fill="${b < 0 ? "#6b7280" : "#c59b52"}"/>` : "";
      return `${rect1}${rect2}<text x="${cx.toFixed(1)}" y="${H - 5}" text-anchor="middle" font-size="10" fill="#64748b">${r.fiscal_year}</text>`;
    }).join("");

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
      ${grids}<line x1="${padL}" y1="${y0.toFixed(1)}" x2="${W - padR}" y2="${y0.toFixed(1)}" stroke="#cbd5e1" stroke-width="1"/>${bars}
    </svg>`;
    container.querySelectorAll(".bar-hit").forEach((el) => {
      el.addEventListener("mousemove", (evt) => showTip(evt, `<strong>${el.getAttribute("data-lbl")}</strong>`));
      el.addEventListener("mouseleave", hideTip);
    });
  }

  function renderFiveDimBars(container, s) {
    if (!container || !s) return;
    const dims = [
      ["股息利差 30%", s.score_yield],
      ["连红稳定 25%", s.score_stab],
      ["现金覆盖 20%", s.score_fcf],
      ["估值分位 15%", s.score_val],
      ["ROE质量 10%", s.score_roe],
    ];
    container.innerHTML = dims.map(([k, v]) => {
      if (v == null || Number.isNaN(Number(v))) {
        return `<div class="bar-row"><span style="color:#94a3b8">${k}</span><div class="bar-track bar-track-miss"></div><span class="num ta-r" style="color:#94a3b8">缺</span></div>`;
      }
      return `<div class="bar-row">
        <span style="color:#475569">${k}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.max(3, Math.min(100, Number(v)))}%"></div></div>
        <span class="num ta-r" style="font-weight:600;color:#1e293b">${Math.round(Number(v))}</span>
      </div>`;
    }).join("");
  }

  window.DividendCharts = { renderDualAxisChart, renderGroupedBarChart, renderFiveDimBars };
})();
