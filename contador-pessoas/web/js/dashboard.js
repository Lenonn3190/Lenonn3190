// Painel: KPIs, cartões de sala, feed de eventos e câmeras.
import { api } from "./api.js";
import { animateNumber, el, fmt, guarded, timeFmt, dateTimeFmt } from "./ui.js";

const $ = (id) => document.getElementById(id);

export class Dashboard {
  constructor(chart) {
    this.chart = chart;
    this.roomNodes = new Map();
  }

  render(snapshot) {
    $("event-name").textContent = snapshot.event_name;
    document.title = `${snapshot.event_name} · Contador de Pessoas`;
    $("since").textContent = `Contando desde ${dateTimeFmt(snapshot.session.started_at)}`;
    const t = snapshot.totals;
    animateNumber($("kpi-present"), t.present);
    animateNumber($("kpi-entries"), t.entries);
    animateNumber($("kpi-exits"), t.exits);
    animateNumber($("kpi-peak"), t.peak_present);
    $("kpi-present-hint").textContent =
      snapshot.rooms.length === 1 ? `em ${snapshot.rooms[0].name}` : `em ${snapshot.rooms.length} salas`;
    this.#renderRooms(snapshot.rooms);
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
      const level = room.load === null ? null : room.load >= 1 ? "full" : room.load >= 0.8 ? "warn" : "ok";
      node.bar.parentElement.hidden = level === null;
      node.bar.style.width = `${Math.min(100, (room.load ?? 0) * 100)}%`;
      node.bar.className = `bar__fill${level === "warn" ? " is-warn" : level === "full" ? " is-full" : ""}`;
      node.badge.hidden = level === null;
      node.badge.className = `room__badge${level === "warn" ? " is-warn" : level === "full" ? " is-full" : ""}`;
      node.badge.textContent = level === "full" ? "Lotada" : level === "warn" ? "Quase cheia" : `${Math.round((room.load ?? 0) * 100)}%`;
    }
  }

  #createRoom(room) {
    const n = {};
    n.name = el("span", { class: "room__name" });
    n.badge = el("span", { class: "room__badge" });
    n.occ = el("span");
    n.cap = el("small");
    n.bar = el("div", { class: "bar__fill" });
    n.entries = el("b"); n.exits = el("b"); n.peak = el("b");
    const adjust = (delta) => guarded(() => api.adjust(room.id, delta), delta > 0 ? "Entrada manual registrada" : "Saída manual registrada");
    n.root = el("article", { class: "room" },
      el("div", { class: "room__head" }, n.name, n.badge),
      el("div", { class: "room__occ" }, n.occ, n.cap),
      el("div", { class: "bar" }, n.bar),
      el("div", { class: "room__stats" },
        el("span", {}, "Entradas ", n.entries), el("span", {}, "Saídas ", n.exits), el("span", {}, "Pico ", n.peak)),
      el("div", { class: "room__adjust" },
        el("button", { class: "btn btn--sm", title: "Corrigir: registrar uma saída", onclick: () => adjust(-1) }, "− 1"),
        el("button", { class: "btn btn--sm", title: "Corrigir: registrar uma entrada", onclick: () => adjust(1) }, "+ 1")),
    );
    return n;
  }

  setEvents(events) {
    const feed = $("feed");
    feed.replaceChildren();
    if (!events.length) feed.append(el("li", { class: "feed__empty" }, "Aguardando movimentações…"));
    for (const e of events.slice().reverse()) this.addEvent(e);
  }

  addEvent(event) {
    const feed = $("feed");
    feed.querySelector(".feed__empty")?.remove();
    const isIn = event.direction === "in";
    const origin = { camera: "câmera", transfer: "entre salas", manual: "ajuste manual" }[event.source] ?? event.source;
    feed.prepend(el("li", {},
      el("span", { class: `feed__icon ${isIn ? "in" : "out"}` }, isIn ? "↗" : "↙"),
      el("div", {},
        el("div", { class: "feed__title" }, `${isIn ? "Entrada" : "Saída"} · ${event.room_name}`),
        el("div", { class: "feed__sub" }, origin + (event.track_id ? ` · pessoa #${event.track_id}` : ""))),
      el("time", {}, timeFmt(event.ts)),
    ));
    while (feed.children.length > 40) feed.lastElementChild.remove();
  }

  clearCameras() {
    this.cameraKey = null;
    $("cameras").replaceChildren();
  }

  renderCameras(cameras) {
    const container = $("cameras");
    const key = cameras.filter((c) => c.enabled).map((c) => c.id).join("|");
    if (key === this.cameraKey && container.children.length) return; // evita reabrir os streams
    this.cameraKey = key;
    container.replaceChildren(...cameras.filter((c) => c.enabled).map((cam) => {
      const img = el("img", { alt: `Câmera ${cam.name}`, src: `/api/cameras/${encodeURIComponent(cam.id)}/stream` });
      const box = el("div", { class: "camera" }, img, el("span", { class: "camera__label" }, cam.name));
      img.addEventListener("error", () => {
        box.append(el("div", { class: "camera__err" }, "Sem imagem desta câmera. Verifique a fonte em config.yaml."));
      }, { once: true });
      return box;
    }));
    if (!cameras.length) container.append(el("p", { class: "muted" }, "Nenhuma câmera configurada."));
  }
}
