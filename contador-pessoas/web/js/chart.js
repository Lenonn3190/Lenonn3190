// Gráfico de linhas em degrau (canvas puro, sem dependências).
import { timeFmt, fmt } from "./ui.js";

const COLORS = { present: "#9b8cff", entries: "#34d399", grid: "rgba(255,255,255,0.06)", text: "#8d93a8" };

export class OccupancyChart {
  constructor(canvas, tip) {
    this.canvas = canvas;
    this.tip = tip;
    this.ctx = canvas.getContext("2d");
    this.points = []; // {ts, present, entries}
    this.hoverX = null;
    new ResizeObserver(() => this.draw()).observe(canvas);
    canvas.addEventListener("mousemove", (e) => { this.hoverX = e.offsetX; this.draw(); });
    canvas.addEventListener("mouseleave", () => { this.hoverX = null; this.tip.hidden = true; this.draw(); });
    setInterval(() => this.draw(), 5000); // mantém o eixo do tempo andando
  }

  setPoints(points) { this.points = points.slice(); this.draw(); }

  push(point) {
    this.points.push(point);
    if (this.points.length > 3000) this.points.splice(0, this.points.length - 3000);
    this.draw();
  }

  draw() {
    const { canvas, ctx } = this;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 44, r: 12, t: 12, b: 26 };
    const now = Date.now() / 1000;
    const pts = this.points.length ? [...this.points, { ...this.points.at(-1), ts: now }] : [];
    if (pts.length < 2) {
      ctx.fillStyle = COLORS.text; ctx.font = "13px Inter, sans-serif"; ctx.textAlign = "center";
      ctx.fillText("Sem dados ainda", w / 2, h / 2);
      return;
    }
    const t0 = pts[0].ts, t1 = Math.max(now, t0 + 60);
    const maxY = Math.max(4, ...pts.map((p) => Math.max(p.present, p.entries)));
    const yStep = niceStep(maxY / 4);
    const niceMax = yStep * 4;
    const x = (ts) => pad.l + ((ts - t0) / (t1 - t0)) * (w - pad.l - pad.r);
    const y = (v) => h - pad.b - (v / niceMax) * (h - pad.t - pad.b);

    // Grade + eixo Y
    ctx.font = "11px Inter, sans-serif"; ctx.fillStyle = COLORS.text; ctx.textAlign = "right"; ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const v = yStep * i, yy = y(v);
      ctx.strokeStyle = COLORS.grid; ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(w - pad.r, yy); ctx.stroke();
      ctx.fillText(fmt(Math.round(v)), pad.l - 8, yy);
    }
    // Eixo X
    ctx.textBaseline = "top";
    const withSeconds = t1 - t0 < 300;
    const ticks = w < 520 ? 2 : 4; // telas estreitas: menos rótulos para não sobrepor
    for (let i = 0; i <= ticks; i++) {
      const ts = t0 + ((t1 - t0) / ticks) * i;
      ctx.textAlign = i === 0 ? "left" : i === ticks ? "right" : "center";
      ctx.fillText(timeFmt(ts, withSeconds), x(ts), h - pad.b + 8);
    }

    this.#series(pts, "entries", COLORS.entries, x, y, h - pad.b, false);
    this.#series(pts, "present", COLORS.present, x, y, h - pad.b, true);

    // Tooltip
    if (this.hoverX !== null && this.hoverX >= pad.l) {
      const ts = t0 + ((this.hoverX - pad.l) / (w - pad.l - pad.r)) * (t1 - t0);
      let p = pts[0];
      for (const q of pts) { if (q.ts <= ts) p = q; else break; }
      ctx.strokeStyle = "rgba(255,255,255,0.25)"; ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(this.hoverX, pad.t); ctx.lineTo(this.hoverX, h - pad.b); ctx.stroke(); ctx.setLineDash([]);
      this.tip.hidden = false;
      this.tip.style.left = `${this.hoverX}px`;
      this.tip.style.top = `${y(p.present)}px`;
      this.tip.innerHTML = `<b>${timeFmt(ts)}</b><br>Presentes: <b>${fmt(p.present)}</b> · Entradas: <b>${fmt(p.entries)}</b>`;
    }
  }

  #series(pts, key, color, x, y, baseY, fill) {
    const { ctx } = this;
    ctx.beginPath();
    pts.forEach((p, i) => {
      if (i === 0) ctx.moveTo(x(p.ts), y(p[key]));
      else { ctx.lineTo(x(p.ts), y(pts[i - 1][key])); ctx.lineTo(x(p.ts), y(p[key])); }
    });
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.stroke();
    if (fill) {
      ctx.lineTo(x(pts.at(-1).ts), baseY); ctx.lineTo(x(pts[0].ts), baseY); ctx.closePath();
      const grad = ctx.createLinearGradient(0, 0, 0, baseY);
      grad.addColorStop(0, "rgba(155,140,255,0.35)"); grad.addColorStop(1, "rgba(155,140,255,0)");
      ctx.fillStyle = grad; ctx.fill();
    }
  }
}

/** Passo "redondo" e inteiro (1, 2, 5, 10, 20, 50…) para o eixo Y. */
function niceStep(v) {
  if (v <= 1) return 1;
  const exp = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 5, 10]) if (m * exp >= v) return m * exp;
  return 10 * exp;
}
