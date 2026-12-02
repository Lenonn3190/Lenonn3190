// Ponto de entrada do front-end.
import { api, connectLive } from "./api.js";
import { OccupancyChart } from "./chart.js";
import { Dashboard } from "./dashboard.js";
import { FenceEditor } from "./editor.js";
import { el, fmt, guarded } from "./ui.js";

const $ = (id) => document.getElementById(id);

const chart = new OccupancyChart($("chart"), $("chart-tip"));
const dashboard = new Dashboard(chart);
const editor = new FenceEditor({ onChange: loadConfig });
let currentView = "dashboard";
let config = null;
let sessionId = null;

// ------------------------------------------------------------------ dados
async function loadConfig() {
  config = await api.config();
  editor.setConfig(config);
  renderRoomList();
  if (document.activeElement !== $("form-event").elements.event_name) {
    $("form-event").elements.event_name.value = config.event_name;
  }
  if (currentView === "dashboard") dashboard.renderCameras(config.cameras);
}

connectLive({
  onStatus(status) {
    const pill = $("conn");
    pill.classList.toggle("is-live", status === "live");
    pill.classList.toggle("is-down", status === "down");
    pill.querySelector(".pill__label").textContent = status === "live" ? "Ao vivo" : "Reconectando…";
  },
  onMessage(msg) {
    if (msg.type === "init") {
      sessionId = msg.snapshot.session.id;
      dashboard.render(msg.snapshot);
      dashboard.setEvents(msg.events);
      chart.setPoints(msg.history);
    } else if (msg.type === "update") {
      dashboard.render(msg.snapshot);
      if (msg.snapshot.session.id !== sessionId) {
        // Contagem zerada (nova sessão): reinicia gráfico e feed.
        sessionId = msg.snapshot.session.id;
        chart.setPoints([{ ts: msg.snapshot.session.started_at, present: 0, entries: 0 }]);
        dashboard.setEvents([]);
      }
      if (msg.event) {
        dashboard.addEvent(msg.event);
        chart.push({ ts: msg.event.ts, present: msg.snapshot.totals.present, entries: msg.snapshot.totals.entries });
      }
    }
  },
});

// ------------------------------------------------------------------- abas
function showView(view) {
  currentView = view;
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.view === view;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active);
  });
  $("view-dashboard").hidden = view !== "dashboard";
  $("view-setup").hidden = view !== "setup";
  // Um stream MJPEG por vez: o navegador limita conexões simultâneas por host.
  editor.setActive(view === "setup");
  if (view === "dashboard" && config) dashboard.renderCameras(config.cameras);
  else dashboard.clearCameras();
  if (view === "dashboard") chart.draw();
  try { history.replaceState(null, "", `#${view}`); } catch { /* ignore */ }
}
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => showView(tab.dataset.view)));

// ------------------------------------------------------------- relógio/TV
const tick = () => { $("clock").textContent = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }); };
tick(); setInterval(tick, 10_000);

$("btn-tv").addEventListener("click", async () => {
  showView("dashboard");
  if (!document.fullscreenElement) await document.documentElement.requestFullscreen?.().catch(() => {});
  else await document.exitFullscreen?.();
});
document.addEventListener("fullscreenchange", () => {
  document.body.classList.toggle("tv", !!document.fullscreenElement);
  chart.draw();
});

// ------------------------------------------------------------------ evento
$("form-event").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = e.target.elements.event_name.value.trim();
  if (!name) return;
  await guarded(() => api.saveSettings(name), "Nome do evento atualizado");
  await loadConfig();
});

$("btn-reset").addEventListener("click", () => {
  const dlg = $("dlg-reset");
  dlg.querySelector("input").value = "";
  dlg.showModal();
});
$("dlg-reset").addEventListener("close", async () => {
  const dlg = $("dlg-reset");
  if (dlg.returnValue !== "confirm") return;
  await guarded(() => api.reset(dlg.querySelector("input").value.trim()), "Contagem zerada");
  await loadConfig();
});

// ------------------------------------------------------------------- salas
function renderRoomList() {
  const list = $("room-list");
  if (!config.rooms.length) {
    list.replaceChildren(el("li", {}, el("span", { class: "muted" }, "Nenhuma sala ainda.")));
    return;
  }
  list.replaceChildren(...config.rooms.map((room) => el("li", {},
    el("span", {}, room.name),
    el("small", {}, room.capacity ? `lotação ${fmt(room.capacity)}` : "sem lotação"),
    el("button", { class: "icon-btn", title: "Editar", "aria-label": `Editar ${room.name}`, onclick: () => editRoom(room) }, "✎"),
    el("button", { class: "icon-btn", title: "Excluir", "aria-label": `Excluir ${room.name}`, onclick: () => deleteRoom(room) }, "✕"),
  )));
}

async function editRoom(room) {
  const name = prompt("Nome da sala:", room.name);
  if (name === null || !name.trim()) return;
  const capText = prompt("Lotação máxima (vazio = sem limite):", room.capacity ?? "");
  if (capText === null) return;
  const capacity = capText.trim() ? Number.parseInt(capText, 10) : null;
  if (capText.trim() && !(capacity > 0)) { alert("Lotação inválida"); return; }
  await guarded(() => api.updateRoom(room.id, { name: name.trim(), capacity }), "Sala atualizada");
  await loadConfig();
}

async function deleteRoom(room) {
  if (!confirm(`Excluir a sala “${room.name}”?`)) return;
  await guarded(() => api.deleteRoom(room.id), "Sala excluída");
  await loadConfig();
}

$("form-room").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const capacity = form.elements.capacity.value ? Number.parseInt(form.elements.capacity.value, 10) : null;
  await guarded(() => api.createRoom({ name: form.elements.name.value.trim(), capacity }), "Sala criada");
  form.reset();
  await loadConfig();
});

// ------------------------------------------------------------------ início
await loadConfig();
showView(location.hash === "#setup" ? "setup" : "dashboard");
setInterval(() => loadConfig().catch(() => {}), 15_000); // status das câmeras
