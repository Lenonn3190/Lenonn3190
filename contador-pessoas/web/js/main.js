// Ponto de entrada do front-end.
import { api, connectLive } from "./api.js";
import { OccupancyChart } from "./chart.js";
import { Dashboard, icon } from "./dashboard.js";
import { FenceEditor } from "./editor.js";
import { el, fmt, guarded, toast } from "./ui.js";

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
  renderSourceSelect();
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
      dashboard.updateRate();
    } else if (msg.type === "update") {
      dashboard.render(msg.snapshot);
      if (msg.snapshot.session.id !== sessionId) {
        // Contagem zerada (nova sessão): reinicia gráfico e feed.
        // Contagem nova (zerada ou simulação): busca o histórico dela no servidor.
        sessionId = msg.snapshot.session.id;
        chart.setPoints([{ ts: msg.snapshot.session.started_at, present: 0, entries: 0 }]);
        dashboard.setEvents([]);
        Promise.all([api.history(), api.events()]).then(([history, events]) => {
          chart.setPoints(history);
          dashboard.setEvents(events);
          dashboard.updateRate();
        }).catch(() => {});
      }
      if (msg.event) {
        chart.push({ ts: msg.event.ts, present: msg.snapshot.totals.present, entries: msg.snapshot.totals.entries });
        dashboard.addEvent(msg.event);
        dashboard.updateRate();
      }
    }
  },
});

// ------------------------------------------------------------------- abas
function moveTabIndicator() {
  const active = document.querySelector(".tab.is-active");
  const bar = document.querySelector(".tabs__indicator");
  if (!active || !bar) return;
  bar.style.width = `${active.offsetWidth}px`;
  bar.style.transform = `translateX(${active.offsetLeft - 4}px)`;
}
window.addEventListener("resize", moveTabIndicator);
document.fonts?.ready.then(moveTabIndicator);

function showView(view) {
  currentView = view;
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.view === view;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active);
  });
  moveTabIndicator();
  $("view-dashboard").hidden = view !== "dashboard";
  $("view-setup").hidden = view !== "setup";
  // Um stream MJPEG por vez: o navegador limita conexões simultâneas por host.
  editor.setActive(view === "setup");
  if (view === "dashboard" && config) dashboard.renderCameras(config.cameras);
  else dashboard.clearCameras();
  if (view === "dashboard") chart.draw();
  const hash = document.body.classList.contains("tv") ? "tv" : view;
  try { history.replaceState(null, "", `#${hash}`); } catch { /* ignore */ }
}
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => showView(tab.dataset.view)));

// ------------------------------------------------------------- relógio
const tick = () => {
  $("clock").textContent = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
};
tick(); setInterval(tick, 10_000);
setInterval(() => dashboard.updateRate(), 30_000); // a janela de 15 min "anda"

// ---------------------------------------------------------------- tema
$("btn-theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("contador.theme", next); } catch { /* armazenamento indisponível */ }
  chart.draw();
  editor.draw();
});

// ------------------------------------------------------- modo telão (TV)
// Vídeo com a cerca + números grandes. Também abre direto por http://.../#tv
// (útil em smart TVs, onde o navegador não deixa entrar em tela cheia por script).
function setTvMode(on) {
  document.body.classList.toggle("tv", on);
  showView("dashboard");
  requestAnimationFrame(() => chart.draw());
}
$("btn-tv").addEventListener("click", async () => {
  const on = !document.body.classList.contains("tv");
  setTvMode(on);
  if (on && !document.fullscreenElement) await document.documentElement.requestFullscreen?.().catch(() => {});
  if (!on && document.fullscreenElement) await document.exitFullscreen?.().catch(() => {});
});
document.addEventListener("fullscreenchange", () => {
  if (!document.fullscreenElement && document.body.classList.contains("tv")) setTvMode(false); // saiu com Esc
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

// ------------------------------------------------------------------ webcam
// Escolhe de qual webcam (0, 1, 2...) vem a imagem da câmera aberta no editor.
let webcams = null; // resultado da última busca
editor.onCameraChange = () => renderSourceSelect();

function sourceLabel(source, cam) {
  if (source === "synthetic") return "Cena simulada (demonstração)";
  if (source === "custom") return "Outra fonte (definida no config.yaml)";
  const found = webcams?.find((w) => w.source === source);
  const size = found?.size ? ` (${found.size[0]}x${found.size[1]})` : "";
  const using = cam?.source === source ? " em uso" : "";
  return `Webcam ${source}${size}${using}`;
}

function renderSourceSelect() {
  const select = $("source-select");
  const cam = config.cameras.find((c) => c.id === editor.cameraId);
  $("source-cam-name").textContent = cam ? `(${cam.name})` : "";
  $("form-source").querySelectorAll("select, button").forEach((n) => { n.disabled = !cam; });
  if (!cam) { select.replaceChildren(); return; }
  if (document.activeElement === select) return; // não atrapalha quem está escolhendo
  const sources = new Set(webcams ? webcams.map((w) => w.source) : ["0", "1", "2"]);
  sources.add(cam.source);
  sources.add("synthetic");
  const ordered = [...sources].sort((a, b) => (Number.isNaN(+a) ? 99 : +a) - (Number.isNaN(+b) ? 99 : +b));
  select.replaceChildren(...ordered.map((s) => el("option", { value: s, disabled: s === "custom" }, sourceLabel(s, cam))));
  select.value = cam.source;
}

$("btn-scan").addEventListener("click", async () => {
  const btn = $("btn-scan");
  btn.disabled = true;
  $("source-hint").textContent = "Procurando webcams… (leva alguns segundos)";
  try {
    webcams = (await guarded(() => api.webcams())).webcams;
    $("source-hint").textContent = webcams.length
      ? `Encontrada(s): ${webcams.map((w) => `webcam ${w.source}`).join(", ")}.`
      : "Nenhuma webcam respondeu. Feche outros programas que usem a câmera (Teams, Zoom, app Câmera).";
    renderSourceSelect();
  } catch {
    $("source-hint").textContent = "Não foi possível procurar as webcams.";
  } finally {
    btn.disabled = false;
  }
});

$("form-source").addEventListener("submit", async (e) => {
  e.preventDefault();
  const cam = config.cameras.find((c) => c.id === editor.cameraId);
  const source = $("source-select").value;
  if (!cam || !source || source === cam.source) return;
  await guarded(() => api.setCameraSource(cam.id, source), "Câmera trocada; a imagem volta em alguns segundos");
  $("source-select").blur();
  await loadConfig();
});

// --------------------------------------------------------------- simulação
// Gera horas de entradas/saídas fictícias para ver os gráficos funcionando.
$("btn-simulate").addEventListener("click", async () => {
  const typed = prompt(
    "Simular quantas horas de evento? (de 0.5 a 12)\n\n" +
    "A contagem atual é zerada (fica salva no histórico). Para voltar à contagem real, use Zerar.",
    "4",
  );
  if (typed === null) return;
  const hours = Number.parseFloat(typed.replace(",", "."));
  if (!(hours >= 0.5 && hours <= 12)) { alert("Digite um número de 0.5 a 12."); return; }
  const result = await guarded(() => api.simulate(hours));
  toast(`Simulação criada: ${fmt(result.events)} movimentos em ${fmt(hours)} h`, "ok");
  await loadConfig();
  showView("dashboard");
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
    el("button", { class: "icon-btn", title: "Editar", "aria-label": `Editar ${room.name}`, onclick: () => editRoom(room) }, icon("edit")),
    el("button", { class: "icon-btn", title: "Excluir", "aria-label": `Excluir ${room.name}`, onclick: () => deleteRoom(room) }, icon("x")),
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
if (location.hash === "#tv") setTvMode(true);
else showView(location.hash === "#setup" ? "setup" : "dashboard");
setInterval(() => loadConfig().catch(() => {}), 15_000); // status das câmeras
