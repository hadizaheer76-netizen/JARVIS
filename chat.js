const log = document.getElementById("log");
const form = document.getElementById("composer");
const input = document.getElementById("msg");
const ring = document.getElementById("ring");
const state = document.getElementById("state");

function setState(name, label) {
  ring.className = "ring " + name;
  state.textContent = label;
}

function add(text, who) {
  const empty = log.querySelector(".empty");
  if (empty) empty.remove();
  const p = document.createElement("p");
  p.className = "bubble " + who;
  p.textContent = text;
  log.appendChild(p);
  log.scrollTop = log.scrollHeight;
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  add(text, "me");
  setState("busy", "Thinking");
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    if (res.status === 401) { location.href = "/login"; return; }
    const data = await res.json();
    add(data.reply || data.error || "Something went wrong.", "jarvis");
  } catch (err) {
    add("Could not reach the server. Check your connection and try again.", "jarvis");
  }
  setState("idle", "Ready");
});
