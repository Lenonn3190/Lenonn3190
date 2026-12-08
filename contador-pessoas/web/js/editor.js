// Editor de cercas virtuais sobre a imagem ao vivo da câmera.
import { api } from "./api.js";
import { el, guarded } from "./ui.js";

const $ = (id) => document.getElementById(id);
const HANDLE = 9;
const COLORS = { fence: "#fcd34d", selected: "#9b8cff", inside: "#34d399", draft: "#38bdf8" };

export class FenceEditor {
  constructor({ onChange }) {
    this.onChange = onChange; // recarrega a configuração após salvar
    this.config = null;
    this.cameraId = null;
    this.selected = null; // objeto da cerca (cópia editável)
    this.drawing = false;
    this.pending = null; // primeiro ponto ao desenhar
    this.cursor = null;
    this.drag = null; // {key: "p1"|"p2"}
    this.active = false;

    this.root = $("editor");
    this.img = $("editor-img");
    this.canvas = $("editor-canvas");
    this.ctx = this.canvas.getContext("2d");
    this.form = $("form-fence");

    new ResizeObserver(() => this.draw()).observe(this.canvas);
    this.canvas.addEventListener("pointerdown", (e) => this.#onDown(e));
    this.canvas.addEventListener("pointermove", (e) => this.#onMove(e));
    window.addEventListener("pointerup", () => this.#onUp());
    window.addEventListener("keydown", (e) => { if (e.key === "Escape") this.#cancelDraw(); });
    $("camera-select").addEventListener("change", (e) => this.#selectCamera(e.target.value));
    $("btn-draw").addEventListener("click", () => (this.drawing ? this.#cancelDraw() : this.#startDraw()));
    $("btn-flip").addEventListener("click", () => this.#flip());
    $("btn-delete-fence").addEventListener("click", () => this.#delete());
    this.form.addEventListener("submit", (e) => { e.preventDefault(); this.#save(); });
  }

  setConfig(config) {
    this.config = config;
    const select = $("camera-select");
    const enabled = config.cameras.filter((c) => c.enabled);
    select.replaceChildren(...enabled.map((c) => el("option", { value: c.id }, c.name)));
    const previous = this.cameraId;
    if (!enabled.some((c) => c.id === this.cameraId)) this.cameraId = enabled[0]?.id ?? null;
    select.value = this.cameraId ?? "";
    // Mantém a seleção (já salva) atualizada com os dados do servidor.
    if (this.selected?.id) {
      const fresh = config.fences.find((f) => f.id === this.selected.id);
      this.selected = fresh ? structuredClone(fresh) : null;
    }
    this.#fillRoomSelects();
    this.#renderForm();
    this.#updateAspect();
    const source = enabled.find((c) => c.id === this.cameraId)?.source;
    const sourceChanged = this.loadedSource !== undefined && source !== this.loadedSource;
    this.loadedSource = source;
    if (this.active && (previous !== this.cameraId || sourceChanged || !this.img.getAttribute("src"))) this.#loadStream();
    this.draw();
  }

  /** Liga/desliga o stream (economiza conexões quando a aba não está visível). */
  setActive(active) {
    this.active = active;
    if (active) this.#loadStream();
    else this.img.removeAttribute("src");
  }

  // ----------------------------------------------------------------- dados
  get fences() {
    if (!this.config) return [];
    const list = this.config.fences.filter((f) => f.camera_id === this.cameraId);
    if (this.selected) {
      const i = list.findIndex((f) => f.id === this.selected.id);
      if (i >= 0) list[i] = this.selected; else if (!this.selected.id) list.push(this.selected);
    }
    return list;
  }

  #selectCamera(id) {
    this.cameraId = id;
    this.loadedSource = this.config?.cameras.find((c) => c.id === id)?.source;
    this.onCameraChange?.(id);
    this.selected = null;
    this.#cancelDraw();
    this.#renderForm();
    this.#updateAspect();
    this.#loadStream();
    this.draw();
  }

  #loadStream() {
    if (!this.cameraId) { this.#message("Nenhuma câmera ativa configurada."); return; }
    this.#message(null);
    this.img.onerror = () => this.#message("Sem imagem desta câmera — verifique a fonte em config.yaml.");
    this.img.src = `/api/cameras/${encodeURIComponent(this.cameraId)}/stream?fences=false&ts=${Date.now()}`;
  }

  #updateAspect() {
    const cam = this.config?.cameras.find((c) => c.id === this.cameraId);
    const size = cam?.frame_size;
    this.root.style.aspectRatio = size ? `${size[0]} / ${size[1]}` : "16 / 9";
  }

  #fillRoomSelects() {
    const rooms = this.config.rooms;
    const roomSel = this.form.elements.room_id;
    const outSel = this.form.elements.outside_room_id;
    roomSel.replaceChildren(...rooms.map((r) => el("option", { value: r.id }, r.name)));
    outSel.replaceChildren(el("option", { value: "" }, "— Área externa (não monitorada) —"),
      ...rooms.map((r) => el("option", { value: r.id }, r.name)));
  }

  #renderForm() {
    const f = this.selected;
    $("fence-empty").hidden = !!f;
    this.form.hidden = !f;
    if (!f) return;
    this.form.elements.name.value = f.name;
    this.form.elements.room_id.value = f.room_id;
    this.form.elements.outside_room_id.value = f.outside_room_id ?? "";
    this.form.elements.enabled.checked = f.enabled;
    $("btn-delete-fence").textContent = f.id ? "Excluir cerca" : "Descartar";
  }

  #readForm() {
    const f = this.selected;
    f.name = this.form.elements.name.value.trim();
    f.room_id = this.form.elements.room_id.value;
    f.outside_room_id = this.form.elements.outside_room_id.value || null;
    f.enabled = this.form.elements.enabled.checked;
  }

  #payload(f) {
    const { id, ...body } = f;
    return body;
  }

  async #save() {
    if (!this.selected) return;
    this.#readForm();
    const f = this.selected;
    const saved = f.id
      ? await guarded(() => api.updateFence(f.id, this.#payload(f)), "Cerca salva")
      : await guarded(() => api.createFence(this.#payload(f)), "Cerca criada");
    this.selected = structuredClone(saved);
    await this.onChange();
  }

  async #persistGeometry() {
    // Arrastar pontas / inverter sentido de uma cerca já salva grava na hora.
    if (this.selected?.id) {
      await guarded(() => api.updateFence(this.selected.id, this.#payload(this.selected)));
      await this.onChange();
    }
  }

  #flip() {
    if (!this.selected) return;
    this.selected.inside_side = this.selected.inside_side === "left" ? "right" : "left";
    this.draw();
    this.#persistGeometry();
  }

  async #delete() {
    const f = this.selected;
    if (!f) return;
    if (f.id) {
      if (!confirm(`Excluir a cerca “${f.name}”?`)) return;
      await guarded(() => api.deleteFence(f.id), "Cerca excluída");
    }
    this.selected = null;
    this.#renderForm();
    await this.onChange();
  }

  // ---------------------------------------------------------------- desenho
  #startDraw() {
    if (!this.config.rooms.length) { this.#message("Cadastre uma sala antes de desenhar a cerca."); return; }
    if (!this.cameraId) return;
    this.drawing = true;
    this.pending = null;
    this.root.classList.add("is-drawing");
    $("btn-draw").textContent = "Cancelar";
    this.#message("Clique no 1º ponto da cerca");
  }

  #cancelDraw() {
    this.drawing = false;
    this.pending = null;
    this.root.classList.remove("is-drawing");
    $("btn-draw").textContent = "+ Desenhar cerca";
    this.#message(null);
    this.draw();
  }

  #message(text) {
    const msg = $("editor-msg");
    msg.hidden = !text;
    msg.textContent = text ?? "";
  }

  #norm(e) {
    const r = this.canvas.getBoundingClientRect();
    return [clamp01((e.clientX - r.left) / r.width), clamp01((e.clientY - r.top) / r.height)];
  }

  #px([x, y]) {
    return [x * this.canvas.clientWidth, y * this.canvas.clientHeight];
  }

  #onDown(e) {
    const p = this.#norm(e);
    if (this.drawing) {
      if (!this.pending) { this.pending = p; this.#message("Clique no 2º ponto"); return; }
      if (dist(this.#px(this.pending), this.#px(p)) < 12) return; // pontos iguais
      const count = this.config.fences.length + 1;
      this.selected = {
        id: null, name: `Cerca ${count}`, camera_id: this.cameraId, room_id: this.config.rooms[0].id,
        outside_room_id: null, p1: this.pending, p2: p, inside_side: "left", enabled: true,
      };
      this.#cancelDraw();
      this.#renderForm();
      this.#message("Confira a seta verde (sentido de entrada) e clique em Salvar");
      setTimeout(() => this.#message(null), 4000);
      this.form.elements.name.focus();
      return;
    }
    // Arrastar ponta da cerca selecionada ou de qualquer cerca.
    const candidates = this.selected ? [this.selected, ...this.fences] : this.fences;
    for (const f of candidates) {
      for (const key of ["p1", "p2"]) {
        if (dist(this.#px(f[key]), this.#px(p)) <= HANDLE + 4) {
          this.#select(f);
          if (this.selected?.id !== f.id) return; // usuário manteve o rascunho
          this.drag = { key, moved: false };
          this.canvas.setPointerCapture(e.pointerId);
          return;
        }
      }
    }
    // Selecionar clicando perto da linha.
    const hit = this.fences.find((f) => distToSegment(this.#px(p), this.#px(f.p1), this.#px(f.p2)) < 10);
    this.#select(hit ?? null);
  }

  #select(fence) {
    if (fence && this.selected && fence.id === this.selected.id) return;
    if (this.selected && !this.selected.id && fence !== this.selected) {
      if (!confirm("Descartar a cerca ainda não salva?")) return;
    }
    this.selected = fence ? structuredClone(fence) : null;
    this.#renderForm();
    this.draw();
  }

  #onMove(e) {
    this.cursor = this.#norm(e);
    if (this.drag && this.selected) {
      this.selected[this.drag.key] = this.cursor;
      this.drag.moved = true;
    }
    if (this.drawing || this.drag) this.draw();
  }

  #onUp() {
    if (!this.drag) return;
    const moved = this.drag.moved;
    this.drag = null;
    if (moved) this.#persistGeometry();
  }

  draw() {
    const { canvas, ctx } = this;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    for (const f of this.fences) this.#drawFence(f, this.selected && f === this.selected);
    if (this.drawing && this.pending && this.cursor) {
      ctx.setLineDash([8, 6]); ctx.strokeStyle = COLORS.draft; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.moveTo(...this.#px(this.pending)); ctx.lineTo(...this.#px(this.cursor)); ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  #drawFence(f, selected) {
    const { ctx } = this;
    const a = this.#px(f.p1), b = this.#px(f.p2);
    const color = !f.id ? COLORS.draft : selected ? COLORS.selected : COLORS.fence;
    ctx.globalAlpha = f.enabled ? 1 : 0.45;
    ctx.lineCap = "round";
    ctx.strokeStyle = "rgba(0,0,0,0.5)"; ctx.lineWidth = 7;
    ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
    ctx.strokeStyle = color; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();

    // Seta de ENTRADA: normal à direita em coordenadas de tela = (-dy, dx).
    const [mx, my] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    let [nx, ny] = [-(b[1] - a[1]) / len, (b[0] - a[0]) / len];
    if (f.inside_side === "left") [nx, ny] = [-nx, -ny];
    const L = 46;
    const tip = [mx + nx * L, my + ny * L];
    ctx.strokeStyle = COLORS.inside; ctx.fillStyle = COLORS.inside; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(mx, my); ctx.lineTo(...tip); ctx.stroke();
    const ang = Math.atan2(ny, nx);
    ctx.beginPath();
    ctx.moveTo(...tip);
    ctx.lineTo(tip[0] - 12 * Math.cos(ang - 0.45), tip[1] - 12 * Math.sin(ang - 0.45));
    ctx.lineTo(tip[0] - 12 * Math.cos(ang + 0.45), tip[1] - 12 * Math.sin(ang + 0.45));
    ctx.closePath(); ctx.fill();
    // Etiqueta "ENTRADA" logo depois da ponta, sem cobrir a seta.
    ctx.font = "700 11px Inter, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const etw = ctx.measureText("ENTRADA").width, eth = 11, epad = 6;
    const reach = 8 + Math.abs(nx) * (etw / 2 + epad) + Math.abs(ny) * (eth / 2 + epad);
    const [lx0, ly0] = [tip[0] + nx * reach, tip[1] + ny * reach];
    ctx.fillStyle = "rgba(0,0,0,0.7)";
    roundRect(ctx, lx0 - etw / 2 - epad, ly0 - eth / 2 - 4, etw + 2 * epad, eth + 8, 6); ctx.fill();
    ctx.fillStyle = COLORS.inside; ctx.fillText("ENTRADA", lx0, ly0 + 0.5);
    ctx.textBaseline = "alphabetic";

    // Pontas
    for (const p of [a, b]) {
      ctx.beginPath(); ctx.arc(...p, selected ? HANDLE : HANDLE - 3, 0, Math.PI * 2);
      ctx.fillStyle = "#0b0d14"; ctx.fill(); ctx.strokeStyle = color; ctx.lineWidth = 3; ctx.stroke();
    }
    // Rótulo
    const room = this.config.rooms.find((r) => r.id === f.room_id);
    const label = `${f.name} → ${room?.name ?? "?"}`;
    ctx.font = "600 13px Inter, sans-serif"; ctx.textAlign = "left";
    const tw = ctx.measureText(label).width;
    const lx = Math.min(a[0] + 10, this.canvas.clientWidth - tw - 16), ly = Math.max(a[1] - 14, 22);
    ctx.fillStyle = "rgba(0,0,0,0.65)"; roundRect(ctx, lx - 6, ly - 15, tw + 12, 22, 6); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.fillText(label, lx, ly);
    ctx.globalAlpha = 1;
  }
}

const clamp01 = (v) => Math.min(1, Math.max(0, Math.round(v * 10000) / 10000));
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

function distToSegment(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1];
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1)));
  return dist(p, [a[0] + t * dx, a[1] + t * dy]);
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}
