// background.js — единственный владелец native-порта И confirmation-токенов.
// Контент-скрипт (страница чата) полу-доверен: получает ТОЛЬКО model-проекцию.
// Popup — доверенный UI. Токен странице не уходит НИКОГДА.
//
// Security-модель: nonce — НЕ секрет (попадает в DOM через prefill), а гигиена
// сессии. Граница доверия — человек в цикле (Send руками + confirm-popup).
// Content script в isolated world: page-JS не имеет доступа к browser.*.
//
// Устойчивость: экспоненциальный backoff реконнекта (1с→30с, сброс на hello);
// счётчик reconnects честный (первый старт не считается реконнектом).
const HOST_NAME = "com.example.mcp_bridge";
const TASK_CALL_LIMIT = 15;
const CALL_TIMEOUT = 30000;        // gateway-инструменты
const MCP_CALL_TIMEOUT = 180000;   // MCP/LM Studio думает долго
const TASK_TTL_MS = 30 * 60 * 1000;
const SEEN_CAP = 10000;
const GATEWAY_TOOLS = new Set(["read_file", "write_file", "stat", "list_dir", "search"]);

const EXT_ORIGIN = new URL(browser.runtime.getURL("")).origin;
const NONCE = Array.from(crypto.getRandomValues(new Uint8Array(8)))
  .map((b) => b.toString(16).padStart(2, "0")).join("");

const state = { connected: false, hello: null, lastError: null, reconnects: 0,
                lastBudgetError: null };

let port = null;
let firstConnect = true;          // первый старт ≠ reconnect
let reconnectDelay = 1000;        // экспоненциальный backoff: 1с→2с→…→30с
const pending = new Map();        // call_id → {resolve, reject, fromPage, task_id, tab_id}
const confirmations = new Map();  // call_id → {tx_id, token, tab_id, ...}
const taskCalls = new Map();      // task_id → {count, ts}
const seenCallIds = new Set();    // FIFO-cap: Set итерируется в порядке вставки
const adapterTabs = new Set();
let budgetBadgeTimer = null;

function updateBadge() {
  const n = confirmations.size;
  browser.browserAction.setBadgeText({ text: n ? String(n) : "" });
  if (n) browser.browserAction.setBadgeBackgroundColor({ color: "#c00a0a" });
}

// budget исчерпан → юзер должен узнать БЕЗ чтения чата (guardrails-ревью)
function showBudgetBadge(msg) {
  state.lastBudgetError = msg;
  browser.browserAction.setBadgeText({ text: "B" });
  browser.browserAction.setBadgeBackgroundColor({ color: "#b06000" });
  clearTimeout(budgetBadgeTimer);
  budgetBadgeTimer = setTimeout(() => {
    state.lastBudgetError = null;
    updateBadge();
  }, 10000);
}

function pageOriginOk(sender) {
  try {
    if (!sender || !sender.url) return false;
    const o = new URL(sender.url).origin;
    if (o === EXT_ORIGIN) return true;                 // свои страницы (мок в табе)
    if (o === "https://chat.z.ai") return true;        // GLM-чат: защита та же
    return /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(o); // реальные сайты
  } catch (e) {
    return false;
  }
}

function rememberSeen(callId) {
  seenCallIds.add(callId);
  if (seenCallIds.size > SEEN_CAP) {
    seenCallIds.delete(seenCallIds.values().next().value); // самый старый
  }
}

function taskUsage(task) {
  const rec = taskCalls.get(task);
  if (!rec || Date.now() - rec.ts > TASK_TTL_MS) {
    taskCalls.delete(task);
    return 0;
  }
  return rec.count;
}

function sendToTab(tabId, payload) {
  if (tabId == null) return;
  browser.tabs.sendMessage(tabId, payload)
    .catch(() => adapterTabs.delete(tabId));
}

function connect() {
  if (firstConnect) {
    firstConnect = false;              // первый старт — не «reconnect»
  } else {
    state.reconnects += 1;
  }
  port = browser.runtime.connectNative(HOST_NAME);
  port.onMessage.addListener(onHostMessage);
  port.onDisconnect.addListener(onDisconnect);
  send({ type: "hello" });
}

function send(msg) {
  if (!port) return false;
  port.postMessage(msg);
  return true;
}

function onHostMessage(msg) {
  switch (msg.type) {
    case "hello":
      state.connected = true;
      state.hello = msg;
      state.lastError = null;
      reconnectDelay = 1000;           // успех — backoff сброшен
      break;
    case "pong":
      break;
    case "result": {
      const p = pending.get(msg.call_id);
      if (!p) break;
      pending.delete(msg.call_id);
      if (!msg.ok) {
        if (p.fromPage && msg.error.code === "POLICY_DENIED"
            && /budget/i.test(msg.error.message || "")) {
          showBudgetBadge(msg.error.message);
        }
        const e = new Error(msg.error.message);
        e.code = msg.error.code;
        e.retryable = msg.error.retryable;
        p.reject(e);
        break;
      }
      const d = msg.data || {};
      if (d.control) {
        if (d.model && d.model.status === "awaiting_user_confirmation") {
          confirmations.set(msg.call_id, {
            call_id: msg.call_id,
            tx_id: d.control.tx_id,
            token: d.control.token,               // живёт ТОЛЬКО здесь
            kind: d.control.kind,
            diff: d.control.diff,
            expires_at: d.control.expires_at,
            model: d.model,
            task_id: p.task_id,
            tab_id: p.tab_id,                     // null для popup — ок
          });
          updateBadge();
        }
        p.resolve(p.fromPage ? d.model : d);      // странице — model; popup — всё
      } else {
        p.resolve(d);
      }
      break;
    }
    case "control_result": {
      const txId = msg.data && msg.data.tx_id;
      for (const [callId, c] of confirmations) {
        if (c.tx_id === txId) {
          confirmations.delete(callId);
          updateBadge();
          // АДРЕСНО в таб-источник: результат чужого чата не уедет в другой
          sendToTab(c.tab_id, {
            type: "bridge_final",
            call_id: callId,
            status: msg.ok ? msg.data.status : msg.error.code,
            reason: (msg.data && msg.data.reason) ||
                    (msg.error && msg.error.message) || null,
          });
          break;
        }
      }
      break;
    }
    case "error":
      state.lastError = msg.error || { code: "HOST_ERROR", message: "unknown" };
      break;
  }
  browser.runtime.sendMessage(msg).catch(() => {});   // popup слушает
}

function onDisconnect(p) {
  state.connected = false;
  state.hello = null;
  state.lastError = {
    code: "PORT_DISCONNECTED",
    message: (p.error && p.error.message) || "native port closed",
  };
  for (const [id, pnd] of pending) {
    pending.delete(id);
    pnd.reject(new Error("transport_lost"));
  }
  port = null;
  // backoff: при мёртвом host не DDoS-им сами себя — 1с→2с→4с→…→30с,
  // сброс при успешном hello
  setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, 30000);
  // confirmations НЕ чистим: tx и токен живут в SQLite, commit идемпотентен
}

// hello вместо ping: заодно обновляет снимок состояния (mcp_status, tools).
// host подключается к MCP асинхронно — без этого popup вечно показывает
// WAITING после того, как host уже подключился (снимок на момент порта).
setInterval(() => send({ type: "hello" }), 10000);

browser.tabs.onRemoved.addListener((tabId) => {
  adapterTabs.delete(tabId);
  for (const [id, p] of pending) {
    if (p.fromPage && p.tab_id === tabId) {
      pending.delete(id);
      p.reject(new Error("tab closed"));
    }
  }
});

browser.runtime.onMessage.addListener((m, sender) => {
  if (!m || !m.cmd) return undefined;
  const fromPage = !!(sender && sender.tab);

  if (m.cmd === "adapter_ready") {
    if (sender && sender.tab) adapterTabs.add(sender.tab.id);
    return Promise.resolve({ ok: true, nonce: NONCE });
  }

  if (m.cmd === "status") {
    return Promise.resolve({
      connected: state.connected,
      hello: state.hello,
      lastError: state.lastError,
      reconnects: state.reconnects,
      nonce: NONCE,
      lastBudgetError: state.lastBudgetError,
      confirmations: [...confirmations.values()].map((c) => ({
        call_id: c.call_id,
        kind: c.kind,
        diff: c.diff,
        expires_at: c.expires_at,
        summary: (c.model && c.model.diff_summary) || {},
      })),
    });
  }

  if (m.cmd === "call") {
    const callId = m.call_id ||
      ("call-" + Date.now() + "-" + Math.random().toString(16).slice(2, 8));
    const task = m.task_id || "task-1";
    if (fromPage) {
      if (!pageOriginOk(sender)) {
        const bad = (() => { try { return new URL(sender.url).origin; }
                             catch (e) { return String(sender.url); } })();
        return Promise.reject(Object.assign(
          new Error("origin not allowed: " + bad), { code: "POLICY_DENIED" }));
      }
      const used = taskUsage(task);
      if (used >= TASK_CALL_LIMIT) {
        return Promise.reject(new Error(
          `tool-call limit exceeded: task ${task} (${TASK_CALL_LIMIT}` +
          ` за 30 мин) — начни новую task_id или подожди`));
      }
      taskCalls.set(task, { count: used + 1, ts: Date.now() });
      if (m.nonce !== NONCE) {
        return Promise.reject(Object.assign(
          new Error("invalid session nonce"), { code: "INVALID_ARGUMENT" }));
      }
      if (seenCallIds.has(callId)) {
        return Promise.reject(Object.assign(
          new Error("duplicate call_id: " + callId), { code: "INVALID_ARGUMENT" }));
      }
    }
    return new Promise((resolve, reject) => {
      if (!port) { reject(new Error("host not connected")); return; }
      pending.set(callId, {
        resolve, reject, fromPage, task_id: task,
        tab_id: (sender && sender.tab && sender.tab.id) || null,
      });
      rememberSeen(callId);                       // только при живом порте
      const timeout = GATEWAY_TOOLS.has(m.tool) ? CALL_TIMEOUT : MCP_CALL_TIMEOUT;
      setTimeout(() => {
        if (pending.has(callId)) {
          pending.delete(callId);
          reject(new Error("timeout"));
        }
      }, timeout);
      send({ type: "call", task_id: task, call_id: callId,
             tool: m.tool, args: m.args || {} });
    });
  }

  if (m.cmd === "confirm") {
    if (fromPage) return Promise.reject(new Error("confirm — только из доверенного UI"));
    const c = confirmations.get(m.call_id);
    if (!c) return Promise.reject(new Error("нет подтверждения: " + m.call_id));
    if (!send({ type: "control",
                op: m.decision === "commit" ? "commit" : "reject",
                tx_id: c.tx_id, token: c.token })) {
      return Promise.reject(new Error("host not connected"));
    }
    return Promise.resolve({ sent: true });
  }

  return undefined;
});

connect();
updateBadge();