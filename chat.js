const log = document.getElementById("log");
const form = document.getElementById("composer");
const input = document.getElementById("msg");
const ring = document.getElementById("ring");
const state = document.getElementById("state");
const newChat = document.getElementById("new");
let convId = null;

function setState(name, label) {
  ring.className = "ring " + name;
  state.textContent = label;
}

function showEmpty() {
  const p = document.createElement("p");
  p.className = "empty";
  p.textContent = "Ask Cyprus anything.";
  log.replaceChildren(p);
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

async function loadHistory() {
  try {
    const res = await fetch("/api/history");
    if (res.status === 401) { location.href = "/login"; return; }
    if (!res.ok) return;
    const data = await res.json();
    convId = data.conversation_id;
    data.messages.forEach((m) => add(m.content, m.role === "user" ? "me" : "jarvis"));
  } catch (err) { /* start with an empty chat */ }
}

newChat.addEventListener("click", () => {
  convId = null;
  showEmpty();
  input.focus();
});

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
      body: JSON.stringify({ message: text, conversation_id: convId }),
    });
    if (res.status === 401) { location.href = "/login"; return; }
    const data = await res.json();
    if (data.conversation_id) convId = data.conversation_id;
    add(data.reply || data.error || "Something went wrong.", "jarvis");
  } catch (err) {
    add("Could not reach the server. Check your connection and try again.", "jarvis");
  }
  setState("idle", "Ready");
});

loadHistory();
