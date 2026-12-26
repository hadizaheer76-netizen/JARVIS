const $ = (id) => document.getElementById(id);
const log = $("log"), form = $("composer"), input = $("msg"), stateEl = $("state"), side = $("side"),
  list = $("list"), core = $("core"), banner = $("banner"), themeSel = $("theme"), motionBtn = $("motion");
let convId = null, mode = "idle", paused = false, glow = "95,212,255";
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

function buzz(ms) { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) { /* not supported */ } }
function setState(m, label) { mode = m; stateEl.textContent = label; if (reduce) draw(); }

/* ---------- themes ---------- */
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  themeSel.value = t;
  try { localStorage.setItem("cyprus-theme", t); } catch (e) { /* storage blocked */ }
  glow = getComputedStyle(document.documentElement).getPropertyValue("--glow").trim() || glow;
}
themeSel.addEventListener("change", () => { applyTheme(themeSel.value); buzz(8); });
let savedTheme = "cyan";
try { savedTheme = localStorage.getItem("cyprus-theme") || "cyan"; } catch (e) { /* default */ }
applyTheme(savedTheme);

motionBtn.addEventListener("click", () => {
  paused = !paused;
  motionBtn.setAttribute("aria-pressed", String(paused));
  motionBtn.textContent = paused ? "Resume motion" : "Pause motion";
});

/* ---------- the reactive core (3D particle sphere) ---------- */
const ctx = core.getContext("2d");
const pts = [];
for (let i = 0, N = 240; i < N; i++) {
  const y = 1 - (2 * (i + 0.5)) / N, r = Math.sqrt(1 - y * y), a = i * 2.399963;
  pts.push([Math.cos(a) * r, y, Math.sin(a) * r]);
}
let ang = 0, t = 0, size = 0, dpr = 1;
function fit() {
  dpr = window.devicePixelRatio || 1;
  size = core.clientWidth;
  core.width = core.height = Math.round(size * dpr);
  draw();
}
function draw() {
  if (!size) return;
  const c = size / 2, busy = mode === "busy";
  const R = size * 0.3 * (1 + (busy ? Math.sin(t * 6) * 0.05 : Math.sin(t * 1.5) * 0.015));
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size, size);
  const g = ctx.createRadialGradient(c, c, R * 0.1, c, c, R * 1.7);
  g.addColorStop(0, `rgba(${glow},${busy ? 0.4 : 0.22})`);
  g.addColorStop(1, `rgba(${glow},0)`);
  ctx.fillStyle = g; ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = `rgba(${glow},.4)`; ctx.lineWidth = 1;
  for (const k of [0, 1]) {
    ctx.beginPath(); ctx.ellipse(c, c, R * 1.35, R * 1.35 * 0.3, t * (k ? -0.5 : 0.4) + k, 0, 7); ctx.stroke();
  }
  const ca = Math.cos(ang), sa = Math.sin(ang), ct = Math.cos(0.35), st = Math.sin(0.35);
  const s = size / 300;
  for (const [x, y, z] of pts) {
    const x1 = x * ca + z * sa, z1 = -x * sa + z * ca;
    const y2 = y * ct - z1 * st, z2 = y * st + z1 * ct;
    const p = 3 / (3.5 - z2);
    ctx.fillStyle = `rgba(${glow},${0.2 + (z2 + 1) * 0.4})`;
    ctx.beginPath();
    ctx.arc(c + x1 * R * p * 0.9, c + y2 * R * p * 0.9, (0.8 + (z2 + 1) * 0.8) * s, 0, 7);
    ctx.fill();
  }
}
function loop() {
  if (!paused && !reduce && !document.hidden) {
    ang += mode === "busy" ? 0.022 : 0.004; t += 0.016; draw();
  }
  requestAnimationFrame(loop);
}
window.addEventListener("resize", fit);

/* ---------- chat ---------- */
function add(text, who) {
  const empty = log.querySelector(".empty");
  if (empty) empty.remove();
  const p = document.createElement("p");
  p.className = "bubble " + who;
  p.textContent = text;
  log.appendChild(p);
  log.scrollTop = log.scrollHeight;
}
function showEmpty() {
  const p = document.createElement("p");
  p.className = "empty"; p.textContent = "Ask Cyprus anything.";
  log.replaceChildren(p);
}
async function api(path, opts) {
  const res = await fetch(path, opts);
  if (res.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  return res;
}
function closeSide() { side.classList.remove("open"); $("menu").setAttribute("aria-expanded", "false"); }

async function loadList() {
  try {
    const res = await api("/api/conversations");
    if (!res.ok) return;
    const data = await res.json();
    list.replaceChildren();
    data.conversations.forEach((c) => {
      const li = document.createElement("li");
      const open = document.createElement("button");
      open.className = "item"; open.textContent = c.title;
      if (c.id === convId) open.setAttribute("aria-current", "true");
      open.addEventListener("click", () => openConv(c.id));
      const del = document.createElement("button");
      del.className = "quiet"; del.textContent = "Delete";
      del.setAttribute("aria-label", "Delete chat: " + c.title);
      let armed = false;
      del.addEventListener("click", async () => {
        if (!armed) { armed = true; del.textContent = "Sure?"; setTimeout(() => { armed = false; del.textContent = "Delete"; }, 3000); return; }
        await api("/api/conversations/" + c.id, { method: "DELETE" });
        if (c.id === convId) { convId = null; showEmpty(); }
        loadList();
      });
      li.append(open, del); list.append(li);
    });
  } catch (e) { /* keep the old list */ }
}

async function openConv(id) {
  try {
    const res = await api("/api/history" + (id ? "?id=" + id : ""));
    if (!res.ok) return;
    const data = await res.json();
    convId = data.conversation_id;
    log.replaceChildren();
    if (!data.messages.length) showEmpty();
    data.messages.forEach((m) => add(m.content, m.role === "user" ? "me" : "jarvis"));
    loadList(); closeSide();
  } catch (e) { /* ignore */ }
}

$("new").addEventListener("click", () => { convId = null; showEmpty(); loadList(); closeSide(); input.focus(); buzz(8); });
$("menu").addEventListener("click", () => {
  const open = side.classList.toggle("open");
  $("menu").setAttribute("aria-expanded", String(open));
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = ""; buzz(10);
  add(text, "me");
  setState("busy", "Thinking");
  try {
    const res = await api("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, conversation_id: convId }),
    });
    const data = await res.json();
    if (data.conversation_id) convId = data.conversation_id;
    add(data.reply || data.error || "Something went wrong.", "jarvis");
    loadList();
  } catch (err) {
    if (err.message !== "signed out") add("Could not reach the server. Check your connection and try again.", "jarvis");
  }
  setState("idle", "Ready");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeSide();
  if (e.altKey && e.key.toLowerCase() === "n") { e.preventDefault(); $("new").click(); }
  if (e.key === "/" && document.activeElement !== input && document.activeElement.tagName !== "SELECT") { e.preventDefault(); input.focus(); }
});

(async function start() {
  fit(); loop();
  try {
    const res = await api("/api/status");
    if (res.ok) {
      const s = await res.json();
      if (!s.private_safe) { banner.textContent = "Free brain active: do not send private or sensitive information yet."; banner.hidden = false; }
    }
  } catch (e) { /* ignore */ }
  openConv(null);
})();
