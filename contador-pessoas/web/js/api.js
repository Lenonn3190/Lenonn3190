// Cliente HTTP + WebSocket do backend.

const TOKEN_KEY = "contador.adminToken";

function readToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; }
}
function saveToken(token) {
  try { localStorage.setItem(TOKEN_KEY, token); } catch { /* armazenamento indisponível */ }
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** Faz a requisição; se o servidor exigir token de admin, pede uma vez e repete. */
export async function request(method, path, body, retried = false) {
  const headers = { "Content-Type": "application/json" };
  const token = readToken();
  if (token) headers["X-Admin-Token"] = token;
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 401 && !retried) {
    const typed = window.prompt("Esta ação exige o token de administrador (ADMIN_TOKEN):");
    if (typed) {
      saveToken(typed.trim());
      return request(method, path, body, true);
    }
  }
  if (!res.ok) {
    let message = `Erro ${res.status}`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
      else if (Array.isArray(data.detail)) message = data.detail.map((d) => d.msg).join("; ");
    } catch { /* corpo não-JSON */ }
    throw new ApiError(res.status, message);
  }
  return res.status === 204 ? null : res.json();
}

export const api = {
  config: () => request("GET", "/api/config"),
  stats: () => request("GET", "/api/stats"),
  saveSettings: (eventName) => request("PUT", "/api/settings", { event_name: eventName }),
  reset: (eventName) => request("POST", "/api/reset", { event_name: eventName || null }),
  adjust: (roomId, delta) => request("POST", `/api/rooms/${encodeURIComponent(roomId)}/adjust`, { delta }),
  history: () => request("GET", "/api/history"),
  events: () => request("GET", "/api/events"),
  simulate: (hours) => request("POST", "/api/simulate", { hours }),
  webcams: () => request("GET", "/api/webcams"),
  setCameraSource: (id, source) => request("PUT", `/api/cameras/${encodeURIComponent(id)}/source`, { source }),
  createRoom: (room) => request("POST", "/api/rooms", room),
  updateRoom: (id, room) => request("PUT", `/api/rooms/${encodeURIComponent(id)}`, room),
  deleteRoom: (id) => request("DELETE", `/api/rooms/${encodeURIComponent(id)}`),
  createFence: (fence) => request("POST", "/api/fences", fence),
  updateFence: (id, fence) => request("PUT", `/api/fences/${encodeURIComponent(id)}`, fence),
  deleteFence: (id) => request("DELETE", `/api/fences/${encodeURIComponent(id)}`),
};

/**
 * WebSocket com reconexão automática (backoff exponencial até 15 s).
 * onMessage recebe {type: "init"|"update"|"ping", ...}.
 */
export function connectLive({ onMessage, onStatus }) {
  let delay = 1000;
  let socket;
  const open = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${proto}://${location.host}/ws`);
    socket.onopen = () => { delay = 1000; onStatus("live"); };
    socket.onmessage = (ev) => {
      try { onMessage(JSON.parse(ev.data)); } catch (err) { console.error(err); }
    };
    socket.onclose = () => {
      onStatus("down");
      setTimeout(open, delay);
      delay = Math.min(delay * 2, 15000);
    };
    socket.onerror = () => socket.close();
  };
  open();
  return () => socket && socket.close();
}
