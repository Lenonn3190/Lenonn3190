// Utilitários de interface.

const numberFmt = new Intl.NumberFormat("pt-BR");
export const fmt = (n) => numberFmt.format(n ?? 0);

export const timeFmt = (ts, withSeconds = true) =>
  new Date(ts * 1000).toLocaleTimeString("pt-BR", {
    hour: "2-digit", minute: "2-digit", ...(withSeconds ? { second: "2-digit" } : {}),
  });

export const dateTimeFmt = (ts) =>
  new Date(ts * 1000).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Anima um número de um valor ao outro (ease-out). */
export function animateNumber(node, to) {
  const from = Number(node.dataset.value ?? 0);
  node.dataset.value = to;
  if (from === to) { node.textContent = fmt(to); return; }
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce) { node.textContent = fmt(to); return; }
  node.classList.remove("bump");
  void node.offsetWidth; // reinicia a animação CSS
  node.classList.add("bump");
  const start = performance.now();
  const duration = 450;
  const step = (now) => {
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - (1 - t) ** 3;
    node.textContent = fmt(Math.round(from + (to - from) * eased));
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

export function toast(message, kind = "ok") {
  const node = el("div", { class: `toast is-${kind}`, role: "status" }, message);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), 3800);
}

/** Executa uma ação da API mostrando o erro como toast. */
export async function guarded(action, successMessage) {
  try {
    const result = await action();
    if (successMessage) toast(successMessage, "ok");
    return result;
  } catch (err) {
    toast(err.message || "Falha na operação", "error");
    throw err;
  }
}
