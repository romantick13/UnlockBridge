// chat.js — «чужой» код чата: про мост не знает ничего
const messages = document.getElementById("messages");
const input = document.getElementById("input");

function addModelMsg(text) {
  const div = document.createElement("div");
  div.className = "msg model";
  const who = document.createElement("div");
  who.className = "who"; who.textContent = "model (ты)";
  const pre = document.createElement("pre");
  div.append(who, pre);
  messages.appendChild(div);
  // имитация стриминга: адаптер обязан дождаться ЗАКРЫТОГО fence-блока
  let i = 0;
  const step = Math.max(5, Math.ceil(text.length / 40));
  const t = setInterval(() => {
    i = Math.min(text.length, i + step);
    pre.textContent = text.slice(0, i);
    messages.scrollTop = messages.scrollHeight;
    if (i >= text.length) clearInterval(t);
  }, 25);
}

function send() {
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  addModelMsg(text);
}

document.getElementById("send").addEventListener("click", send);
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});