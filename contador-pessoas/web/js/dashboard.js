// Painel: anel de ocupação, KPIs, salas, feed, câmeras e avisos sobre o vídeo.
import { api } from "./api.js";
import { animateNumber, dateTimeFmt, el, fmt, guarded, timeFmt } from "./ui.js";

const $ = (id) => document.getElementById(id);
const RATE_WINDOW_S = 15 * 60;

/** Ícone do sprite SVG declarado no index.html. */
export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "ic");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function ringNode() {
  const wrap = el("div", { class: "ring" });
  wrap.innerHTML =
    '<svg viewBox="0 0 120 120" aria-hidden="true"><circle class="ring__track" cx="60" cy="60" r="52"/>' +
    '<circle class="ring__bar" cx="60" cy="60" r="52" pathLength="100"/></svg>';
  return wrap;
}

/** Atualiza um anel: load = ocupação/lotação (null = sem lotação definida). */
function setRing(ring, load) {
  if (load === null || load === undefined) {
    ring.dataset.level = "none";
    ring.removeAttribute("data-empty");
    ring.style.setProperty("--p", 0);
    return null;
  }
  const level = load >= 1 ? "full" : load >= 0.8 ? "warn" : "ok";
  ring.dataset.level = level;
  ring.toggleAttribute("data-empty", load <= 0);
  ring.style.setProperty("--p", Math.min(100, Math.max(load * 100, load > 0 ? 1.5 : 0)).toFixed(1));
  return level;
}

export class Dashboard {
  constructor(chart) {
    this.chart = chart;
    this.roomNodes = new Map();
    this.cameraKey = null;
  }

  render(snapshot) {
    $("event-name").textContent = snapshot.event_name;
    document.title = `${snapshot.event_name} · Contador de Pessoas`;
    $("since").textContent = `Desde ${dateTimeFmt(snapshot.session.started_at)}`;
    const t = snapshot.totals;
    animateNumber($("kpi-present"), t.present);
    animateNumber($("kpi-entries"), t.entries);
    animateNumber($("kpi-exits"), t.exits);
    animateNumber($("kpi-peak"), t.peak_present);

    // Anel principal: lotação total, se todas as salas tiverem lotação definida.
    const rooms = snapshot.rooms;
    const capacity = rooms.length && rooms.every((r) => r.capacity) ? rooms.reduce((s, r) => s + r.capacity, 0) : null;
    setRing($("hero-ring"), capacity ? t.present / capacity : null);
    $("hero-cap").textContent = capacity ? `de ${fmt(capacity)} lugares` : "pessoas";
    $("kpi-present-hint").textContent =
      rooms.length === 1 ? rooms[0].name : rooms.length ? `em ${rooms.length} salas` : "nenhuma sala cadastrada";
    this.#renderRooms(rooms);
    this.updateRate();
  }

  /** Entradas nos últimos 15 minutos, a partir da série do gráfico. */
  updateRate() {
    const points = this.chart.points;
    if (!points.length) return;
    const now = Date.now() / 1000;
    const latest = points.at(-1).entries;
    let base = points[0].entries;
    for (const p of points) {
      if (p.ts <= now - RATE_WINDOW_S) base = p.entries;
      else break;
    }
    animateNumber($("kpi-rate"), Math.max(0, latest - base));
  }

  #renderRooms(rooms) {
    const container = $("rooms");
    const ids = new Set(rooms.map((r) => r.id));
    for (const [id, node] of this.roomNodes) {
      if (!ids.has(id)) { node.root.remove(); this.roomNodes.delete(id); }
    }
    if (!rooms.length) {
      container.replaceChildren(el("p", { class: "muted" }, "Nenhuma sala cadastrada. Crie uma em “Cercas & Salas”."));
      return;
    }
    container.querySelector(":scope > p.muted")?.remove();
    for (const room of rooms) {
      let node = this.roomNodes.get(room.id);
      if (!node) { node = this.#createRoom(room); this.roomNodes.set(room.id, node); container.append(node.root); }
      node.name.textContent = room.name;
      animateNumber(node.occ, room.occupancy);
      node.cap.textContent = room.capacity ? ` / ${fmt(room.capacity)}` : "";
      node.entries.textContent = fmt(room.entries);
      node.exits.textContent = fmt(room.exits);
      node.peak.textContent = fmt(room.peak);
      const level = setRing(node.ring, room.load);
      node.badge.hidden = level === null;
      node.badge.className = `badge${level === "warn" ? " is-warn" : level === "full" ? " is-full" : ""}`;
      node.badge.textContent =
        level === "full" ? "Lotada" : level === "warn" ? "Quase cheia" : `${Math.round((room.load ?? 0) * 100)}%`;
    }
  }

  #createRoom(room) {
    const n = {};
    n.ring = ringNode();
    n.name = el("span", { class: "room__name" });
    n.badge = el("span", { class: "badge" });
    n.occ = el("span");
    n.cap = el("small", { class: "muted" });
    n.entries = el("b"); n.exits = el("b"); n.peak = el("b");
    const adjust = (delta) =>
      guarded(() => api.adjust(room.id, delta), delta > 0 ? "Entrada manual registrada" : "Saída manual registrada");
    n.root = el("article", { class: "card room" },
      n.ring,
      el("div", {},
        el("div", { class: "room__head" }, n.name, n.badge),
        el("div", { class: "room__occ" }, n.occ, n.cap)),
      el("div", { class: "room__stats" },
        el("span", {}, "Entradas ", n.entries), el("span", {}, "Saídas ", n.exits), el("span", {}, "Pico ", n.peak)),
      el("div", { class: "room__adjust" },
        el("button", { class: "btn btn--sm", title: "Corrigir: registrar uma saída", onclick: () => adjust(-1) },
          icon("minus"), "Saída"),
        el("button", { class: "btn btn--sm", title: "Corrigir: registrar uma entrada", onclick: () => adjust(1) },
          icon("plus"), "Entrada")),
    );
    return n;
  }

  // ------------------------------------------------------------------ feed
  setEvents(events) {
    const feed = $("feed");
    feed.replaceChildren();
    if (!events.length) feed.append(el("li", { class: "feed__empty" }, "Aguardando movimentações…"));
    for (const e of events.slice().reverse()) this.addEvent(e, false);
  }

  addEvent(event, live = true) {
    const feed = $("feed");
    feed.querySelector(".feed__empty")?.remove();
    const isIn = event.direction === "in";
    const origin = { camera: "câmera", transfer: "entre salas", manual: "ajuste manual", simulado: "simulação" }[event.source] ?? event.source;
    feed.prepend(el("li", {},
      el("span", { class: `feed__icon ${isIn ? "in" : "out"}` }, icon(isIn ? "in" : "out")),
      el("div", {},
        el("div", { class: "feed__title" }, `${isIn ? "Entrada" : "Saída"} · ${event.room_name}`),
        el("div", { class: "feed__sub" }, origin + (event.track_id ? ` · pessoa #${event.track_id}` : ""))),
      el("time", {}, timeFmt(event.ts)),
    ));
    while (feed.children.length > 40) feed.lastElementChild.remove();
    if (live) this.#flash(isIn, event.room_name);
  }

  /** Aviso animado sobre o vídeo ("+1 Entrada"). */
  #flash(isIn, roomName) {
    const box = $("flash");
    const item = el("div", { class: `flash__item ${isIn ? "in" : "out"}` },
      icon(isIn ? "in" : "out"), `${isIn ? "+1 Entrada" : "−1 Saída"} · ${roomName}`);
    box.prepend(item);
    while (box.children.length > 3) box.lastElementChild.remove();
    setTimeout(() => item.remove(), 3000);
  }

  // --------------------------------------------------------------- câmeras
  clearCameras() {
    this.cameraKey = null;
    $("cameras").replaceChildren();
  }

  renderCameras(cameras) {
    const container = $("cameras");
    const enabled = cameras.filter((c) => c.enabled);
    const key = enabled.map((c) => `${c.id}:${c.source}`).join("|"); // troca de webcam reabre o stream
    if (key === this.cameraKey && container.children.length) return; // não reabre os streams
    this.cameraKey = key;
    if (!enabled.length) {
      container.replaceChildren(el("div", { class: "cameras__empty muted" }, "Nenhuma câmera configurada."));
      return;
    }
    // O stream padrão já vem com as cercas e as pessoas desenhadas pelo servidor.
    container.replaceChildren(...enabled.map((cam) => {
      const img = el("img", { alt: `Câmera ${cam.name}`, src: `/api/cameras/${encodeURIComponent(cam.id)}/stream?ts=${Date.now()}` });
      const box = el("div", { class: "camera" }, img, el("span", { class: "camera__label" }, cam.name));
      img.addEventListener("error", () => {
        box.append(el("div", { class: "camera__err" }, "Sem imagem desta câmera. Verifique a fonte em config.yaml."));
      }, { once: true });
      return box;
    }));
  }
}
