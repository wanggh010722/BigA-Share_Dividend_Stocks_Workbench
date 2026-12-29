/* 红利研究院 V5 - 零依赖金融级交互式 SVG 红利 K 线图（蜡烛图 + 均线 + 买点目标价线 + 除权标 + 成交量与回撤副图） */
(function () {
  const MA_COLORS = { ma5: "#d97706", ma20: "#d97706", ma60: "#2563eb", ma120: "#7c3aed", ma250: "#0f766e" };

  function fmtVol(v) {
    if (v == null || Number.isNaN(Number(v))) return "-";
    const n = Number(v);
    if (n >= 1e8) return (n / 1e8).toFixed(2) + "亿股";
    if (n >= 1e4) return (n / 1e4).toFixed(1) + "万股";
    return n.toFixed(0);
  }

  function renderKlineChart(container, payload, opts = {}) {
    if (!container) return;
    const bars = (payload && payload.bars) || [];
    if (bars.length < 3) {
      container.innerHTML = '<div style="padding:36px;text-align:center;color:#94a3b8;font-size:12px;">暂无历史日 K 数据</div>';
      return;
    }

    const showMA = opts.showMA !== false;
    const showBuyLine = opts.showBuyLine !== false;
    const showDiv = opts.showDiv !== false;
    const maKeys = (payload.ma_keys || ["ma20", "ma60", "ma250"]).slice(0, 3);
    const ref = payload.ref_lines || {};
    const markers = payload.div_markers || [];

    const W = 940, H_MAIN = 265, H_GAP = 14, H_VOL = 88, PAD_L = 54, PAD_R = 56, PAD_T = 16, PAD_B = 24;
    const H = PAD_T + H_MAIN + H_GAP + H_VOL + PAD_B;
    const PW = W - PAD_L - PAD_R;
    const N = bars.length;
    const step = PW / N;
    const cw = Math.max(1.5, Math.min(10, step * 0.68));

    // 计算主图价格极值（兼顾均线；买点线仅在合理区间内才拉伸视野避免压扁K线）
    const pVals = [];
    bars.forEach((b) => {
      if (b.h != null) pVals.push(b.h);
      if (b.l != null) pVals.push(b.l);
      if (showMA) maKeys.forEach((k) => { if (b[k] != null) pVals.push(b[k]); });
    });
    let pMin = Math.min(...pVals), pMax = Math.max(...pVals);
    const buyPx = (showBuyLine && ref.buy_target_price != null && payload.adjust === "none") ? Number(ref.buy_target_price) : null;
    if (buyPx != null && buyPx >= pMin * 0.72 && buyPx <= pMax * 1.28) {
      pMin = Math.min(pMin, buyPx);
      pMax = Math.max(pMax, buyPx);
    }
    const padSpan = Math.max(0.1, (pMax - pMin) * 0.06);
    pMin = Math.max(0.01, pMin - padSpan);
    pMax = pMax + padSpan;

    const xOf = (i) => PAD_L + (i + 0.5) * step;
    const yP = (v) => PAD_T + H_MAIN - ((v - pMin) / Math.max(0.001, pMax - pMin)) * H_MAIN;

    // 副图：成交量 + 区间动态回撤
    const vTop = PAD_T + H_MAIN + H_GAP;
    const vMax = Math.max(1, ...bars.map((b) => Number(b.v || 0)));
    const ddMin = Math.min(-5, ...bars.map((b) => Number(b.dd || 0)));
    const yV = (v) => vTop + H_VOL - (Number(v || 0) / vMax) * (H_VOL - 6);
    const yDD = (dd) => vTop + 4 + (Math.abs(Math.min(0, Number(dd || 0))) / Math.max(5, Math.abs(ddMin))) * (H_VOL - 8);

    // 网格与价格刻度
    const grids = [0, 0.25, 0.5, 0.75, 1].map((t) => {
      const y = (PAD_T + H_MAIN * t).toFixed(1);
      const pv = (pMax - (pMax - pMin) * t).toFixed(2);
      return `<line x1="${PAD_L}" y1="${y}" x2="${W - PAD_R}" y2="${y}" stroke="#f1eceb" stroke-width="1"/>
        <text x="${PAD_L - 6}" y="${Number(y) + 3}" text-anchor="end" font-size="10" fill="#6b5e5d">${pv}</text>`;
    }).join("");

    // 蜡烛图与成交量柱
    const candleSvg = [];
    const volSvg = [];
    for (let i = 0; i < N; i++) {
      const b = bars[i];
      const cx = xOf(i);
      const up = b.c >= b.o;
      const color = up ? "#b91c1c" : "#15803d";
      const yH = yP(b.h), yL = yP(b.l), yO = yP(b.o), yC = yP(b.c);
      const bodyY = Math.min(yO, yC);
      const bodyH = Math.max(1, Math.abs(yC - yO));
      candleSvg.push(`<line x1="${cx.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${color}" stroke-width="1"/>`);
      if (up) {
        candleSvg.push(`<rect x="${(cx - cw / 2).toFixed(1)}" y="${bodyY.toFixed(1)}" width="${cw.toFixed(1)}" height="${bodyH.toFixed(1)}" fill="${cw >= 3 ? "#fff5f5" : color}" stroke="${color}" stroke-width="1"/>`);
      } else {
        candleSvg.push(`<rect x="${(cx - cw / 2).toFixed(1)}" y="${bodyY.toFixed(1)}" width="${cw.toFixed(1)}" height="${bodyH.toFixed(1)}" fill="${color}"/>`);
      }
      if (b.v != null && b.v > 0) {
        const vy = yV(b.v);
        volSvg.push(`<rect x="${(cx - cw / 2).toFixed(1)}" y="${vy.toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.max(1, vTop + H_VOL - vy).toFixed(1)}" fill="${color}" fill-opacity="0.45"/>`);
      }
    }

    // MA 均线折线
    const maPaths = showMA ? maKeys.map((k) => {
      let d = "", started = false;
      bars.forEach((b, i) => {
        if (b[k] != null) {
          d += `${started ? "L" : "M"}${xOf(i).toFixed(1)},${yP(b[k]).toFixed(1)} `;
          started = true;
        } else { started = false; }
      });
      return d ? `<path d="${d}" fill="none" stroke="${MA_COLORS[k] || "#64748b"}" stroke-width="1.35" stroke-opacity="0.9"/>` : "";
    }).join("") : "";

    // 副图区间动态回撤曲线
    const ddPath = bars.map((b, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yDD(b.dd).toFixed(1)}`).join(" ");
    const ddArea = `${ddPath} L${xOf(N - 1).toFixed(1)},${vTop + 4} L${xOf(0).toFixed(1)},${vTop + 4} Z`;

    // 买点目标价线（不复权口径精准对应 DPS / 目标股息率）
    let buyLineSvg = "";
    if (buyPx != null && buyPx >= pMin && buyPx <= pMax) {
      const by = yP(buyPx).toFixed(1);
      buyLineSvg = `<line x1="${PAD_L}" y1="${by}" x2="${W - PAD_R}" y2="${by}" stroke="#15803d" stroke-width="1.3" stroke-dasharray="5 3"/>
        <rect x="${W - PAD_R + 2}" y="${Number(by) - 8}" width="52" height="16" rx="2" fill="#15803d"/>
        <text x="${W - PAD_R + 28}" y="${Number(by) + 3}" text-anchor="middle" font-size="9.5" fill="#fff">买点 ${buyPx.toFixed(2)}</text>`;
    }

    // 除权分红标记映射至最邻近交易日
    const divByIdx = {};
    let divSvg = "";
    if (showDiv && markers.length) {
      markers.forEach((m) => {
        let best = -1;
        for (let i = 0; i < N; i++) {
          if (bars[i].d >= m.date) { best = i; break; }
        }
        if (best >= 0) {
          divByIdx[best] = m;
          const cx = xOf(best).toFixed(1);
          const cy = Math.min(PAD_T + H_MAIN - 8, yP(bars[best].l) + 12).toFixed(1);
          divSvg += `<circle cx="${cx}" cy="${cy}" r="6.5" fill="#b45309" stroke="#fff" stroke-width="1"/>
            <text x="${cx}" y="${Number(cy) + 3}" text-anchor="middle" font-size="8.5" font-weight="700" fill="#fff">息</text>`;
        }
      });
    }

    // X 轴日期刻度（5 个均匀点）
    const tickIdxs = [...new Set([0, Math.floor(N * 0.25), Math.floor(N * 0.5), Math.floor(N * 0.75), N - 1])];
    const xTicks = tickIdxs.map((i) => `<text x="${xOf(i).toFixed(1)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === N - 1 ? "end" : "middle"}" font-size="10" fill="#6b5e5d">${bars[i].d}</text>`).join("");

    const legendMa = maKeys.map((k) => `<span style="color:${MA_COLORS[k]};margin-right:10px;">— ${k.toUpperCase()}</span>`).join("");
    const buyNote = payload.adjust === "forward" && ref.buy_target_price
      ? `<span style="color:#6b5e5d;font-size:11px;">（切换「不复权」可叠加目标买点价线 ${Number(ref.buy_target_price).toFixed(2)} 元）</span>`
      : (ref.buy_target_price ? `<span style="color:#15803d;font-size:11px;">--- 买点价 ${Number(ref.buy_target_price).toFixed(2)}元(${ref.buy_target_yield_pct}%)</span>` : "");

    container.innerHTML = `
      <div class="kline-hud" id="klHud" style="font-size:11px;color:#443838;display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px;margin-bottom:4px;">
        <span id="klOhlcText">悬停 K 线查看详细开高低收、均线与成交量</span>
        <span>${legendMa}${buyNote}</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;user-select:none;">
        ${grids}
        <rect x="${PAD_L}" y="${PAD_T}" width="${PW}" height="${H_MAIN}" fill="none" stroke="#e8e1df"/>
        ${candleSvg.join("")}
        ${maPaths}
        ${buyLineSvg}
        ${divSvg}
        <rect x="${PAD_L}" y="${vTop}" width="${PW}" height="${H_VOL}" fill="#faf8f7" stroke="#e8e1df"/>
        <text x="${PAD_L + 4}" y="${vTop + 12}" font-size="9.5" fill="#6b5e5d">成交量</text>
        <text x="${W - PAD_R - 4}" y="${vTop + 12}" text-anchor="end" font-size="9.5" fill="#8f2633">区间回撤(最低 ${ddMin.toFixed(1)}%)</text>
        <path d="${ddArea}" fill="#8f2633" fill-opacity="0.10"/>
        <path d="${ddPath}" fill="none" stroke="#8f2633" stroke-width="1" stroke-opacity="0.65"/>
        ${volSvg.join("")}
        ${xTicks}
        <line class="kl-vx" x1="0" y1="${PAD_T}" x2="0" y2="${vTop + H_VOL}" stroke="#64748b" stroke-width="1" stroke-dasharray="3 2" visibility="hidden"/>
        <line class="kl-hy" x1="${PAD_L}" y1="0" x2="${W - PAD_R}" y2="0" stroke="#94a3b8" stroke-width="0.8" stroke-dasharray="3 2" visibility="hidden"/>
        <rect class="kl-hit" x="${PAD_L}" y="${PAD_T}" width="${PW}" height="${H_MAIN + H_GAP + H_VOL}" fill="transparent" style="cursor:crosshair;"/>
      </svg>`;

    const svg = container.querySelector("svg");
    const hit = svg.querySelector(".kl-hit");
    const vx = svg.querySelector(".kl-vx");
    const hy = svg.querySelector(".kl-hy");
    const hud = container.querySelector("#klOhlcText");
    const tip = document.getElementById("chartTooltip");

    hit.addEventListener("mousemove", (evt) => {
      const rect = svg.getBoundingClientRect();
      const rx = ((evt.clientX - rect.left) / rect.width) * W;
      const idx = Math.max(0, Math.min(N - 1, Math.floor((rx - PAD_L) / step)));
      const b = bars[idx];
      const cx = xOf(idx).toFixed(1);
      const cy = yP(b.c).toFixed(1);
      vx.setAttribute("x1", cx); vx.setAttribute("x2", cx); vx.setAttribute("visibility", "visible");
      hy.setAttribute("y1", cy); hy.setAttribute("y2", cy); hy.setAttribute("visibility", "visible");
      const pctCol = (b.pct || 0) >= 0 ? "#b91c1c" : "#15803d";
      const maStr = maKeys.map((k) => `${k.toUpperCase()}:${b[k] != null ? b[k].toFixed(2) : "-"}`).join(" ");
      hud.innerHTML = `<strong class="num">${b.d}</strong> 开:${b.o.toFixed(2)} 高:${b.h.toFixed(2)} 低:${b.l.toFixed(2)} 收:<strong>${b.c.toFixed(2)}</strong> <span style="color:${pctCol};font-weight:600">${b.pct != null ? (b.pct >= 0 ? "+" : "") + b.pct.toFixed(2) + "%" : "-"}</span> 量:${fmtVol(b.v)} 回撤:${b.dd != null ? b.dd.toFixed(1) + "%" : "-"} <span style="color:#6b5e5d">${maStr}</span>`;
      if (tip) {
        const dm = divByIdx[idx];
        tip.innerHTML = `<div><strong>${b.d}</strong>（${payload.adjust === "forward" ? "前复权" : "不复权"}）</div>
          <div>开 ${b.o.toFixed(2)} ｜ 高 ${b.h.toFixed(2)} ｜ 低 ${b.l.toFixed(2)} ｜ 收 ${b.c.toFixed(2)}</div>
          <div>涨跌 ${b.pct != null ? (b.pct >= 0 ? "+" : "") + b.pct.toFixed(2) + "%" : "-"} ｜ 量 ${fmtVol(b.v)} ｜ 区间回撤 ${b.dd != null ? b.dd.toFixed(1) + "%" : "-"}</div>
          ${dm ? `<div style="color:#fcd34d;margin-top:3px;">★ 除权派息：每股 ${dm.dps} 元（${dm.desc}）</div>` : ""}`;
        tip.classList.remove("hidden");
        tip.style.left = Math.min(window.innerWidth - 230, evt.clientX + 14) + "px";
        tip.style.top = Math.max(12, evt.clientY - 68) + "px";
      }
    });
    hit.addEventListener("mouseleave", () => {
      vx.setAttribute("visibility", "hidden");
      hy.setAttribute("visibility", "hidden");
      if (tip) tip.classList.add("hidden");
    });
  }

  window.DividendKline = { renderKlineChart };
})();
