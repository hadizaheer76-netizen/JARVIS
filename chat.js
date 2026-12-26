const $ = (id) => document.getElementById(id);
const log = $("log"), form = $("composer"), input = $("msg"), stateEl = $("state"), side = $("side"),
  list = $("list"), core = $("core"), banner = $("banner"), themeSel = $("theme"), motionBtn = $("motion"),
  voiceBtn = $("voice"), micBtn = $("mic");
let convId = null, mode = "idle", paused = false, glow = "95,212,255", pulse = 0, t = 0;
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const synth = window.speechSynthesis || null;

function buzz(ms) { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) { /* not supported */ } }
function setState(m, label) { mode = m; stateEl.textContent = label; if (reduce) frame(); }
function settle() { if (!(synth && (synth.speaking || synth.pending))) setState("idle", "Ready"); }

/* ---------- themes ---------- */
function applyTheme(name) {
  document.documentElement.dataset.theme = name;
  themeSel.value = name;
  try { localStorage.setItem("cyprus-theme", name); } catch (e) { /* storage blocked */ }
  glow = getComputedStyle(document.documentElement).getPropertyValue("--glow").trim() || glow;
  if (three) three.recolor();
}
themeSel.addEventListener("change", () => { applyTheme(themeSel.value); buzz(8); });
motionBtn.addEventListener("click", () => {
  paused = !paused;
  motionBtn.setAttribute("aria-pressed", String(paused));
  motionBtn.textContent = paused ? "Resume motion" : "Pause motion";
});

/* ---------- 3D core (Three.js) ---------- */
let three = null;
function initThree() {
  if (!window.THREE) return;
  try {
    const canvas = document.createElement("canvas");
    canvas.id = "core3d"; canvas.setAttribute("aria-hidden", "true");
    core.after(canvas);
    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    const scene = new THREE.Scene();
    const cam = new THREE.PerspectiveCamera(40, 1, 0.1, 50);
    cam.position.z = 6.2;
    const group = new THREE.Group(); scene.add(group);

    const heart = new THREE.Mesh(
      new THREE.SphereGeometry(0.85, 48, 48),
      new THREE.MeshPhysicalMaterial({ color: 0x111827, roughness: 0.08, metalness: 0.3, clearcoat: 1, clearcoatRoughness: 0.05, emissive: 0xffffff, emissiveIntensity: 0.7 })
    );
    group.add(heart);
    const chrome = new THREE.MeshStandardMaterial({ color: 0xdfe8f5, metalness: 1, roughness: 0.18 });
    const rings = [1.5, 1.9, 2.3].map((r, i) => {
      const m = new THREE.Mesh(new THREE.TorusGeometry(r, 0.045, 24, 180), chrome);
      m.rotation.set(i * 1.0, i * 0.6, 0); group.add(m); return m;
    });
    const N = 520, pos = new Float32Array(N * 3);
    for (let i = 0; i < N; i++) {
      const u = Math.random() * 2 - 1, a = Math.random() * 6.2832, s = Math.sqrt(1 - u * u), r = 2.6 + Math.random() * 0.8;
      pos.set([s * Math.cos(a) * r, u * r, s * Math.sin(a) * r], i * 3);
    }
    const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    const dust = new THREE.Points(geo, new THREE.PointsMaterial({ size: 0.04, transparent: true, opacity: 0.8, blending: THREE.AdditiveBlending, depthWrite: false }));
    group.add(dust);
    scene.add(new THREE.AmbientLight(0xffffff, 0.45));
    const key = new THREE.PointLight(0xffffff, 2.2, 30); key.position.set(3, 3, 5); scene.add(key);
    const rim = new THREE.PointLight(0xffffff, 1.6, 30); rim.position.set(-4, -2, 3); scene.add(rim);

    function recolor() {
      const c = new THREE.Color(`rgb(${glow})`);
      heart.material.emissive.copy(c); key.color.copy(c); rim.color.copy(c); dust.material.color.copy(c);
    }
    function resize() {
      const w = canvas.clientWidth; if (!w) return;
      renderer.setSize(w, w, false);
    }
    function step() {
      const sp = { idle: 0.004, listening: 0.012, busy: 0.028, speaking: 0.012 }[mode] || 0.004;
      group.rotation.y += sp; dust.rotation.y -= sp * 0.6;
      rings.forEach((r, i) => { r.rotation.x += sp * (1.6 + i * 0.5); r.rotation.y -= sp * (1 + i * 0.4); });
      const wave = mode === "speaking" ? 0.07 * Math.sin(t * 14) + 0.16 * pulse
        : mode === "busy" ? 0.05 * Math.sin(t * 6) : mode === "listening" ? 0.04 * Math.sin(t * 3) : 0.02 * Math.sin(t * 1.5);
      heart.scale.setScalar(1 + wave);
      heart.material.emissiveIntensity = 0.55 + (mode === "speaking" ? 0.5 * Math.abs(Math.sin(t * 10)) + pulse : mode === "busy" ? 0.35 + 0.3 * Math.sin(t * 6) : 0);
      rings.forEach((r) => r.scale.setScalar(1 + (mode === "speaking" ? 0.04 * Math.sin(t * 9) + 0.1 * pulse : 0)));
      renderer.render(scene, cam);
    }
    three = { recolor, resize, step };
    recolor(); resize();
    core.hidden = true;
  } catch (e) { three = null; /* no WebGL: the flat core stays */ }
}

/* ---------- flat fallback core (2D canvas) ---------- */
const ctx = core.getContext("2d");
const pts = [];
for (let i = 0, N = 240; i < N; i++) {
  const y = 1 - (2 * (i + 0.5)) / N, r = Math.sqrt(1 - y * y), a = i * 2.399963;
  pts.push([Math.cos(a) * r, y, Math.sin(a) * r]);
}
let ang = 0, size = 0, dpr = 1;
function fit() {
  if (three) { three.resize(); frame(); return; }
  dpr = window.devicePixelRatio || 1; size = core.clientWidth;
  core.width = core.height = Math.round(size * dpr); frame();
}
function drawFlat() {
  if (!size) return;
  const c = size / 2, busy = mode === "busy" || mode === "speaking";
  const R = size * 0.3 * (1 + (busy ? Math.sin(t * 6) * 0.05 + pulse * 0.1 : Math.sin(t * 1.5) * 0.015));
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, size, size);
  const g = ctx.createRadialGradient(c, c, R * 0.1, c, c, R * 1.7);
  g.addColorStop(0, `rgba(${glow},${busy ? 0.4 : 0.22})`); g.addColorStop(1, `rgba(${glow},0)`);
  ctx.fillStyle = g; ctx.fillRect(0, 0, size, size);
  const ca = Math.cos(ang), sa = Math.sin(ang), ct = Math.cos(0.35), st = Math.sin(0.35), s = size / 300;
  for (const [x, y, z] of pts) {
    const x1 = x * ca + z * sa, z1 = -x * sa + z * ca, y2 = y * ct - z1 * st, z2 = y * st + z1 * ct, p = 3 / (3.5 - z2);
    ctx.fillStyle = `rgba(${glow},${0.2 + (z2 + 1) * 0.4})`;
    ctx.beginPath(); ctx.arc(c + x1 * R * p * 0.9, c + y2 * R * p * 0.9, (0.8 + (z2 + 1) * 0.8) * s, 0, 7); ctx.fill();
  }
}
function frame() { if (three) three.step(); else drawFlat(); }
function loop() {
  if (!paused && !reduce && !document.hidden) {
    t += 0.016; pulse *= 0.93; ang += mode === "busy" ? 0.022 : 0.004; frame();
  }
  requestAnimationFrame(loop);
}
window.addEventListener("resize", fit);

/* ---------- voice (free, built into the browser) ---------- */
let voiceOn = true, speakQ = "", voices = [], unlocked = false;
try { voiceOn = localStorage.getItem("cyprus-voice") !== "off"; } catch (e) { /* default on */ }
function paintVoice() { voiceBtn.setAttribute("aria-pressed", String(voiceOn)); voiceBtn.textContent = "Voice: " + (voiceOn ? "On" : "Off"); }
voiceBtn.addEventListener("click", () => {
  voiceOn = !voiceOn; paintVoice(); unlock();
  if (!voiceOn && synth) synth.cancel();
  try { localStorage.setItem("cyprus-voice", voiceOn ? "on" : "off"); } catch (e) { /* ignore */ }
});
if (!synth) voiceBtn.hidden = true;
else {
  const load = () => { voices = synth.getVoices(); };
  load(); synth.onvoiceschanged = load;
}
function unlock() { // phones only allow speech after a tap
  if (unlocked || !synth) return;
  unlocked = true; synth.speak(new SpeechSynthesisUtterance(""));
}
document.addEventListener("pointerdown", unlock, { once: true });
function pickVoice() {
  const lang = (navigator.language || "en-US").slice(0, 2);
  const mine = voices.filter((v) => v.lang.toLowerCase().startsWith(lang));
  const pool = mine.length ? mine : voices;
  return pool.find((v) => /natural|enhanced|premium|google|samantha|siri/i.test(v.name)) || pool[0] || null;
}
function say(text) {
  const clean = text.replace(/[*#_`>~|]/g, "").replace(/\s+/g, " ").trim();
  if (!clean || !synth) return;
  const u = new SpeechSynthesisUtterance(clean), v = pickVoice();
  if (v) { u.voice = v; u.lang = v.lang; }
  u.rate = 1.05;
  u.onstart = () => setState("speaking", "Speaking");
  u.onboundary = () => { pulse = 1; };
  u.onend = u.onerror = () => setTimeout(settle, 150);
  synth.speak(u);
}
function feedSpeech(piece) {
  if (!voiceOn || !synth) return;
  speakQ += piece;
  let m;
  while ((m = speakQ.match(/^([\s\S]*?[.!?\n])\s/))) { say(m[1]); speakQ = speakQ.slice(m[0].length); }
}
function flushSpeech() { if (voiceOn && synth && speakQ.trim()) say(speakQ); speakQ = ""; }

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!SR) micBtn.hidden = true;
else {
  let rec = null, listening = false;
  micBtn.addEventListener("click", () => {
    unlock();
    if (listening) { rec.stop(); return; }
    if (synth) synth.cancel();
    rec = new SR(); rec.lang = navigator.language || "en-US"; rec.interimResults = true; rec.continuous = false;
    let finalText = "";
    rec.onstart = () => { listening = true; micBtn.setAttribute("aria-pressed", "true"); setState("listening", "Listening"); buzz(10); };
    rec.onresult = (e) => {
      let s = ""; for (const r of e.results) s += r[0].transcript;
      input.value = s; if (e.results[e.results.length - 1].isFinal) finalText = s;
    };
    rec.onerror = () => { finalText = ""; };
    rec.onend = () => {
      listening = false; micBtn.setAttribute("aria-pressed", "false"); settle();
      if (finalText.trim()) form.requestSubmit();
    };
    try { rec.start(); } catch (e) { /* already running */ }
  });
}

/* ---------- chat ---------- */
function add(text, who) {
  const empty = log.querySelector(".empty"); if (empty) empty.remove();
  const p = document.createElement("p");
  p.className = "bubble " + who; p.textContent = text;
  log.appendChild(p); log.scrollTop = log.scrollHeight;
  return p;
}
function showEmpty() {
  const p = document.createElement("p"); p.className = "empty"; p.textContent = "Ask Cyprus anything.";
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
    const res = await api("/api/conversations"); if (!res.ok) return;
    const data = await res.json(); list.replaceChildren();
    data.conversations.forEach((c) => {
      const li = document.createElement("li"), open = document.createElement("button"), del = document.createElement("button");
      open.className = "item"; open.textContent = c.title;
      if (c.id === convId) open.setAttribute("aria-current", "true");
      open.addEventListener("click", () => openConv(c.id));
      del.className = "quiet"; del.textContent = "Delete"; del.setAttribute("aria-label", "Delete chat: " + c.title);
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
    const res = await api("/api/history" + (id ? "?id=" + id : "")); if (!res.ok) return;
    const data = await res.json(); convId = data.conversation_id; log.replaceChildren();
    if (!data.messages.length) showEmpty();
    data.messages.forEach((m) => add(m.content, m.role === "user" ? "me" : "jarvis"));
    loadList(); closeSide();
  } catch (e) { /* ignore */ }
}
$("new").addEventListener("click", () => { if (synth) synth.cancel(); convId = null; showEmpty(); loadList(); closeSide(); input.focus(); buzz(8); });
$("menu").addEventListener("click", () => { const o = side.classList.toggle("open"); $("menu").setAttribute("aria-expanded", String(o)); });

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim(); if (!text) return;
  input.value = ""; buzz(10); unlock(); if (synth) synth.cancel(); speakQ = "";
  add(text, "me"); setState("busy", "Thinking");
  const bubble = add("…", "jarvis");
  let full = "";
  try {
    const res = await api("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, conversation_id: convId }) });
    if (!(res.headers.get("content-type") || "").includes("ndjson")) {
      let msg = "Server error (" + res.status + "). Try again.";
      try { msg = (await res.json()).error || msg; } catch (x) { /* keep default */ }
      bubble.textContent = msg;
    } else {
      const reader = res.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const ln = buf.slice(0, i); buf = buf.slice(i + 1); if (!ln) continue;
          const m = JSON.parse(ln);
          if (m.t) { full += m.t; bubble.textContent = full; log.scrollTop = log.scrollHeight; feedSpeech(m.t); }
          if (m.error) bubble.textContent = full ? full + "\n\n[" + m.error + "]" : m.error;
          if (m.done) { convId = m.conversation_id; if (!full) bubble.textContent = m.reply; }
        }
      }
      flushSpeech();
    }
    loadList();
  } catch (err) {
    if (err.message !== "signed out") bubble.textContent = full || "Could not reach the server. Check your connection and try again.";
  }
  settle();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeSide();
  if (e.altKey && e.key.toLowerCase() === "n") { e.preventDefault(); $("new").click(); }
  if (e.key === "/" && document.activeElement !== input && document.activeElement.tagName !== "SELECT") { e.preventDefault(); input.focus(); }
});

(async function start() {
  let saved = "cyan";
  try { saved = localStorage.getItem("cyprus-theme") || "cyan"; } catch (e) { /* default */ }
  paintVoice(); initThree(); applyTheme(saved); fit(); loop();
  try {
    const res = await api("/api/status");
    if (res.ok && !(await res.json()).private_safe) {
      banner.textContent = "Free brain active: do not send private or sensitive information yet."; banner.hidden = false;
    }
  } catch (e) { /* ignore */ }
  openConv(null);
})();
