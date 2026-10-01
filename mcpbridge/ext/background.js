// background.js — единственный владелец native-порта и confirmation-токенов.
//
// Security-модель:
// - nonce — НЕ секрет, а session hygiene;
// - popup больше не является bypass-путём исполнения;
// - clipboard не используется как user-facing transport;
// - все calls проходят nonce/dedup/rate limits;
// - origin check применяется только к page-вызовам.
//
// v1.4.1:
//  [TRACE] сквозной трейс S2/S3/S8/S9 в кольцевой буфер storage.local
//          (TRACE_CAP=300). Dump из консоли background: await __dumpTrace().
//          Content-сторона присылает свои стадии через cmd:"trace".
//  [FIX-F3] result для неизвестного call_id больше не молчит: S8-orphan
//           в трейс + console.error (раньше content ждал 30с таймаута).
//  [FIX-F5] MCP_CALL_TIMEOUT 10с → 30с: серверные батчи (read_many до 1MiB)
//           на холодной FS + Defender не влезали в 10 секунд.
const HOST_NAME = "com.example.mcp_bridge";

const RATE_TTL_MS = 30 * 60 * 1000;
const TASK_CALL_LIMIT = 15;
const TAB_CALL_LIMIT = 30;
const ORIGIN_CALL_LIMIT = 60;
const GLOBAL_CALL_LIMIT = 100;

const CALL_TIMEOUT = 30000;        // gateway-инструменты
const MCP_CALL_TIMEOUT = 30000;    // [FIX-F5] серверные: батчи/диск могут думать
const SEEN_CAP = 10000;
const GATEWAY_TOOLS = new Set(["read_file", "write_file", "stat", "list_dir", "search"]);

// === [TRACE] кольцевой буфер ===
const TRACE_KEY = "unlockbridge_trace_log";
const TRACE_CAP = 300;
let traceBuf = [];
let traceSeq = 0;
let traceSaveTimer = null;

function tlog(stage, trace, data = {}) {
  const entry = {
    ts: new Date().toISOString(),
    seq: ++traceSeq,
    stage,
    trace: String(trace || "-"),
    ...data,
  };
  traceBuf.push(entry);
  if (traceBuf.length > TRACE_CAP) {
    traceBuf.splice(0, traceBuf.length - TRACE_CAP);
  }
  console.log("[trace]", entry.seq, entry.ts, stage, entry.trace, data);
  clearTimeout(traceSaveTimer);
  traceSaveTimer = setTimeout(() => {
    browser.storage.local.set({ [TRACE_KEY]: traceBuf }).catch(() => {});
  }, 400);
}

async function loadTrace() {
  try {
    const o = await browser.storage.local.get(TRACE_KEY);
    traceBuf = Array.isArray(o[TRACE_KEY]) ? o[TRACE_KEY] : [];
  } catch (e) {
    traceBuf = [];
  }
}

// Удобный dump из Inspect-background: await __dumpTrace()
globalThis.__dumpTrace = async () => {
  const o = await browser.storage.local.get(TRACE_KEY);
  return o[TRACE_KEY] || traceBuf;
};

const EXT_ORIGIN = new URL(browser.runtime.getURL("")).origin;

// === NONCE / DEDUP STORAGE ===
// Preferred: storage.session. Fallback: storage.local + rotate on startup.
const hasSession = !!browser.storage.session;
const STORAGE = hasSession ? browser.storage.session : browser.storage.local;

const NONCE_KEY = "unlockbridge_nonce";
const SEEN_KEY = "unlockbridge_seen_call_ids";
const HISTORY_KEY = "unlockbridge_nonce_history";
const STALE_GRACE_MS = 5 * 60 * 1000;

let currentNonce = null;
let nonceHistory = []; // [{value, expiredAt}]
let seenCallIds = new Set(); // composite keys: nonce|call_id
let seenSaveTimer = null;

const state = {
  connected: false,
  hello: null,
  lastError: null,
  reconnects: 0,
  lastBudgetError: null,
};

let port = null;
let firstConnect = true;
let reconnectDelay = 1000;

const pending = new Map();        // call_id -> {resolve, reject, fromPage, task_id, tab_id, origin, ts}
const confirmations = new Map();  // call_id -> {tx_id, token, tab_id, ...}

const taskCalls = new Map();      // task_id -> {count, ts}
const tabCalls = new Map();       // tab_id -> {count, ts}
const originCalls = new Map();    // origin -> {count, ts}
let globalCalls = { count: 0, ts: 0 };

const adapterTabs = new Set();
let budgetBadgeTimer = null;

function genNonce() {
  return Array.from(crypto.getRandomValues(new Uint8Array(8)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function seenKey(nonce, callId) {
  return String(nonce) + "|" + String(callId);
}

async function persistNonceState() {
  try {
    await STORAGE.set({
      [NONCE_KEY]: currentNonce,
      [HISTORY_KEY]: nonceHistory,
    });
  } catch (e) {
    // storage может быть недоступен при reload add-on; не роняем хост.
  }
}

function scheduleSaveSeen() {
  clearTimeout(seenSaveTimer);
  seenSaveTimer = setTimeout(async () => {
    const arr = [...seenCallIds];
    const trimmed = arr.length > SEEN_CAP ? arr.slice(arr.length - SEEN_CAP) : arr;
    try {
      await STORAGE.set({
        [SEEN_KEY]: {
          ids: trimmed,
        },
      });
    } catch (e) {
      // ignore
    }
  }, 500);
}

async function loadState() {
  let stored = {};
  try {
    stored = await STORAGE.get([NONCE_KEY, SEEN_KEY, HISTORY_KEY]);
  } catch (e) {
    stored = {};
  }

  const now = Date.now();

  if (hasSession && stored[NONCE_KEY]) {
    currentNonce = stored[NONCE_KEY];
    nonceHistory = Array.isArray(stored[HISTORY_KEY])
      ? stored[HISTORY_KEY].filter(
          (h) =>
            h &&
            typeof h.value === "string" &&
            typeof h.expiredAt === "number" &&
            h.expiredAt > now
        )
      : [];
  } else {
    // Для storage.local всегда ротируем на старте, чтобы закрыть restart replay.
    currentNonce = genNonce();
    nonceHistory = [];
  }

  const seenRecord = stored[SEEN_KEY];
  const ids =
    seenRecord && Array.isArray(seenRecord.ids)
      ? seenRecord.ids.filter((x) => typeof x === "string")
      : [];

  seenCallIds = new Set(ids.slice(-SEEN_CAP));

  await persistNonceState();
}

function rotateNonce() {
  const now = Date.now();

  if (currentNonce) {
    nonceHistory.push({
      value: currentNonce,
      expiredAt: now + STALE_GRACE_MS,
    });
  }

  nonceHistory = nonceHistory.filter((h) => h.expiredAt > now);
  currentNonce = genNonce();

  // Не чистим seenCallIds: ключи composite nonce|call_id,
  // поэтому новый call-1 не конфликтует со старым call-1.
  persistNonceState();

  return currentNonce;
}

function isNonceValid(nonce) {
  if (typeof nonce !== "string" || !nonce) return false;
  if (nonce === currentNonce) return true;

  const now = Date.now();
  return nonceHistory.some((h) => h.value === nonce && h.expiredAt > now);
}

function rememberSeen(nonce, callId) {
  const key = seenKey(nonce, callId);
  if (seenCallIds.has(key)) return;

  seenCallIds.add(key);
  if (seenCallIds.size > SEEN_CAP) {
    const oldest = seenCallIds.values().next().value;
    seenCallIds.delete(oldest);
  }

  scheduleSaveSeen();
}

function hasSeen(nonce, callId) {
  return seenCallIds.has(seenKey(nonce, callId));
}

function updateBadge() {
  const n = confirmations.size;
  browser.browserAction.setBadgeText({ text: n ? String(n) : "" });
  if (n) {
    browser.browserAction.setBadgeBackgroundColor({ color: "#c00a0a" });
  }
}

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
    if (o === EXT_ORIGIN) return true;
    if (o === "https://chat.z.ai") return true;
    return /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(o);
  } catch (e) {
    return false;
  }
}

function safeOrigin(sender) {
  try {
    return new URL(sender.url).origin;
  } catch (e) {
    return "unknown";
  }
}

function safeHost(url) {
  try {
    return new URL(url).host;
  } catch (e) {
    return String(url || "unknown");
  }
}

function usage(map, key, now) {
  const rec = map.get(key);
  if (!rec || now - rec.ts > RATE_TTL_MS) {
    map.delete(key);
    return 0;
  }
  return rec.count;
}

function bump(map, key, now) {
  const rec = map.get(key);
  if (!rec || now - rec.ts > RATE_TTL_MS) {
    map.set(key, { count: 1, ts: now });
  } else {
    rec.count += 1;
  }
}

function checkAndBumpRates({ task, tabId, origin }) {
  const now = Date.now();

  if (now - globalCalls.ts > RATE_TTL_MS) {
    globalCalls = { count: 0, ts: now };
  }

  if (globalCalls.count >= GLOBAL_CALL_LIMIT) {
    return {
      code: "RATE_LIMITED",
      message: `global tool-call limit exceeded: ${GLOBAL_CALL_LIMIT} за 30 мин`,
    };
  }

  const taskUsed = usage(taskCalls, task, now);
  if (taskUsed >= TASK_CALL_LIMIT) {
    return {
      code: "RATE_LIMITED",
      message: `tool-call limit exceeded: task ${task} (${TASK_CALL_LIMIT} за 30 мин) — начни новую task_id или подожди`,
    };
  }

  if (tabId != null) {
    const tabUsed = usage(tabCalls, tabId, now);
    if (tabUsed >= TAB_CALL_LIMIT) {
      return {
        code: "RATE_LIMITED",
        message: `per-tab tool-call limit exceeded: ${TAB_CALL_LIMIT} за 30 мин`,
      };
    }
  }

  if (origin) {
    const originUsed = usage(originCalls, origin, now);
    if (originUsed >= ORIGIN_CALL_LIMIT) {
      return {
        code: "RATE_LIMITED",
        message: `per-origin tool-call limit exceeded: ${ORIGIN_CALL_LIMIT} за 30 мин`,
      };
    }
  }

  globalCalls.count += 1;
  bump(taskCalls, task, now);
  if (tabId != null) bump(tabCalls, tabId, now);
  if (origin) bump(originCalls, origin, now);

  return null;
}

function sendToTab(tabId, payload) {
  if (tabId == null) return;
  browser.tabs.sendMessage(tabId, payload).catch(() => {
    adapterTabs.delete(tabId);
  });
}

function connect() {
  if (firstConnect) {
    firstConnect = false;
  } else {
    state.reconnects += 1;
  }

  tlog("S3-port-open", "-", { attempt: state.reconnects + 1 });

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
      if (!state.connected) {
        tlog("host-hello", "-", { connected: true });
      }
      state.connected = true;
      state.hello = msg;
      state.lastError = null;
      reconnectDelay = 1000;
      break;

    case "pong":
      break;

    case "result": {
      const p = pending.get(msg.call_id);
      if (!p) {
        // [FIX-F3] осиротевший результат: раньше тихий drop — content
        // висел до 30с таймаута, «в логах пусто». Теперь виден всегда.
        tlog("S8-orphan", msg.call_id || "?", {
          ok: msg.ok,
          code: msg.error && msg.error.code,
        });
        console.error("[unlockbridge] result for unknown call_id:", msg.call_id);
        break;
      }
      pending.delete(msg.call_id);

      tlog("S8-recv", msg.call_id, {
        ok: msg.ok,
        ms: Date.now() - (p.ts || Date.now()),
        status: msg.ok
          ? (msg.data && msg.data.status)
          : (msg.error && msg.error.code),
        size: msg.ok && msg.data && msg.data.content ? msg.data.content.length : null,
      });

      if (!msg.ok) {
        if (/budget/i.test(msg.error && msg.error.message ? msg.error.message : "")) {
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
            token: d.control.token,
            kind: d.control.kind,
            diff: d.control.diff,
            expires_at: d.control.expires_at,
            model: d.model,
            task_id: p.task_id,
            tab_id: p.tab_id,
          });
          updateBadge();
        }

        p.resolve(p.fromPage ? d.model : d);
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

          tlog("S9-final", callId, {
            status: msg.ok ? msg.data.status : (msg.error && msg.error.code),
            reason: (msg.data && msg.data.reason) ||
                    (msg.error && msg.error.message) || null,
          });

          sendToTab(c.tab_id, {
            type: "bridge_final",
            call_id: callId,
            status: msg.ok ? msg.data.status : msg.error.code,
            reason:
              (msg.data && msg.data.reason) ||
              (msg.error && msg.error.message) ||
              null,
          });
          break;
        }
      }
      break;
    }

    case "error":
      tlog("host-error", "-", { error: msg.error });
      state.lastError = msg.error || { code: "HOST_ERROR", message: "unknown" };
      break;

    default:
      // [TRACE] неизвестные типы сообщений хоста — тоже не молчим
      tlog("S8-unknown-type", msg.call_id || "-", { type: msg.type });
  }

  browser.runtime.sendMessage(msg).catch(() => {});
}

function onDisconnect(p) {
  state.connected = false;
  state.hello = null;
  state.lastError = {
    code: "PORT_DISCONNECTED",
    message: (p.error && p.error.message) || "native port closed",
  };

  tlog("S3-port-lost", "-", { error: state.lastError.message });

  for (const [id, pnd] of pending) {
    pending.delete(id);
    pnd.reject(new Error("transport_lost"));
  }

  port = null;

  setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, 30000);

  // confirmations НЕ чистим: tx и токен живут в SQLite, commit идемпотентен.
}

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

async function buildSkillText() {
  if (!currentNonce) {
    currentNonce = genNonce();
    await persistNonceState();
  }

  const url = browser.runtime.getURL("skill.md");
  let resp;
  try {
    resp = await fetch(url);
  } catch (e) {
    throw new Error("fetch skill.md failed: " + (e && e.message ? e.message : String(e)));
  }

  if (!resp.ok) {
    throw new Error("skill.md not found in extension root: HTTP " + resp.status);
  }

  let text = await resp.text();

  const hello = state.hello || {};

  const workspaces = Array.isArray(hello.workspaces) && hello.workspaces.length
    ? hello.workspaces
    : ["example"];

  const tools = Array.isArray(hello.tools) && hello.tools.length
    ? hello.tools
    : ["read_file", "write_file", "list_dir", "stat", "search"];

  const wsExample = workspaces[0] || "example";

  // [v1.4.11] корень workspace из hello.workspace_roots: путь для
  // %workspace_root_example% (read_many). Fallback — имя, если хост старый.
  const roots = (hello.workspace_roots && typeof hello.workspace_roots === "object")
    ? hello.workspace_roots
    : {};
  const wsRootExample = roots[wsExample] || wsExample;

  text = text.split("%nonce%").join(currentNonce || "");
  text = text.split("%workspaces%").join(workspaces.join(", "));
  text = text.split("%workspace_example%").join(wsExample);
  text = text.split("%workspace_root_example%").join(wsRootExample);
  text = text.split("%tools%").join(tools.join(" · "));

  return text;
}

browser.runtime.onMessage.addListener(async (m, sender) => {
  if (!m || !m.cmd) return undefined;

  const fromPage = !!(sender && sender.tab);

  // [TRACE] приём стадий от content.js / popup (S1/S10 и пр.)
  if (m.cmd === "trace") {
    tlog(m.stage, m.trace, m.data || {});
    return { ok: true };
  }

  if (m.cmd === "rotate_nonce") {
    if (fromPage) {
      return Promise.reject(new Error("rotate_nonce — только из popup"));
    }

    const newNonce = rotateNonce();
    tlog("nonce-rotate", "-", { by: fromPage ? "page(!)" : "popup" });
    return { ok: true, nonce: newNonce };
  }

  if (m.cmd === "adapter_ready") {
    if (sender && sender.tab) adapterTabs.add(sender.tab.id);
    return { ok: true, nonce: currentNonce };
  }

  if (m.cmd === "status") {
    return {
      connected: state.connected,
      hello: state.hello,
      lastError: state.lastError,
      reconnects: state.reconnects,
      nonce: currentNonce,
      lastBudgetError: state.lastBudgetError,
      limits: {
        task: TASK_CALL_LIMIT,
        tab: TAB_CALL_LIMIT,
        origin: ORIGIN_CALL_LIMIT,
        global: GLOBAL_CALL_LIMIT,
        ttl_ms: RATE_TTL_MS,
      },
      confirmations: [...confirmations.values()].map((c) => ({
        call_id: c.call_id,
        kind: c.kind,
        diff: c.diff,
        expires_at: c.expires_at,
        summary: (c.model && c.model.diff_summary) || {},
      })),
    };
  }

  if (m.cmd === "insert_nonce") {
    if (fromPage) {
      return Promise.reject(new Error("insert_nonce — только из popup"));
    }

    let tab = null;
    try {
      // [fix] ищем вкладку чата НЕЗАВИСИМО от фокуса: DevTools/about:debugging
      // может перехватить "current window", и popup выберет не ту вкладку.
      // Берём последнюю вкладку chat.z.ai из всех окон.
      const chatTabs = await browser.tabs.query({ url: "https://chat.z.ai/*" });
      tab = chatTabs && chatTabs.length ? chatTabs[chatTabs.length - 1] : tab;
      // [diag] что реально выбрал query при нажатии кнопки
      console.log("[insert_nonce] active tab:", tab ? {
        id: tab.id, url: (tab.url || "").slice(0, 80),
        title: (tab.title || "").slice(0, 60),
        windowId: tab.windowId
      } : "NO TAB");
      console.log("[insert_nonce] all tabs:", JSON.stringify(
        (await browser.tabs.query({})).map(t => ({
          id: t.id, active: t.active,
          url: (t.url || "").slice(0, 60)
        })), null, 1));
      if (!tab || !tab.url) {
        return { ok: false, reason: "no_active_tab", message: "нет активной вкладки" };
      }
      if (!pageOriginOk({ url: tab.url })) {
        return { ok: false, reason: "site_not_supported",
                 message: "сайт не поддержан адаптером", host: safeHost(tab.url) };
      }
    } catch (e) {
      return { ok: false, reason: "exception",
               message: e && e.message ? e.message : String(e) };
    }

    const nonceText =
      "Новый nonce сессии: " + (currentNonce || "") + "\n" +
      "Продолжай работу с этим nonce во всех вызовах (замени им nonce в " +
      "контракте). Предыдущий nonce недействителен.";

    try {
      await browser.tabs.sendMessage(tab.id, {
        type: "insert_nonce",
        text: nonceText,
      });
      return { ok: true, host: safeHost(tab.url) };
    } catch (e) {
      return { ok: false, reason: "content_script_unreachable",
               message: (e && e.message ? e.message : String(e)) +
                 " — перезагрузи вкладку чата" };
    }
  }

  if (m.cmd === "insert_skill") {
    if (fromPage) {
      return Promise.reject(new Error("insert_skill — только из popup"));
    }

    let tab = null;
    let host = "unknown";

    try {
      const chatTabs = await browser.tabs.query({ url: "https://chat.z.ai/*" });
      if (chatTabs && chatTabs.length) {
        tab = chatTabs[chatTabs.length - 1];
      }
      if (!tab || !tab.url) {
        return {
          ok: false,
          stage: "tab_query",
          reason: "no_active_tab",
          message: "нет активной вкладки",
        };
      }

      host = safeHost(tab.url);

      if (!pageOriginOk({ url: tab.url })) {
        return {
          ok: false,
          stage: "origin_check",
          reason: "site_not_supported",
          message: "сайт не поддержан адаптером",
          host,
        };
      }
    } catch (e) {
      return {
        ok: false,
        stage: "tab_query",
        reason: "exception",
        message: e && e.message ? e.message : String(e),
      };
    }

    let text = "";
    try {
      text = await buildSkillText();
    } catch (e) {
      return {
        ok: false,
        stage: "skill_load",
        reason: "skill_md_error",
        message: e && e.message ? e.message : String(e),
        host,
      };
    }

    let res = null;
    try {
      res = await browser.tabs.sendMessage(tab.id, {
        type: "insert_skill",
        text,
      });
    } catch (e) {
      return {
        ok: false,
        stage: "content_send",
        reason: "content_script_unreachable",
        message:
          (e && e.message ? e.message : String(e)) +
          " — перезагрузи вкладку чата после загрузки расширения",
        host,
      };
    }

    return {
      ok: !!(res && res.ok),
      stage: "done",
      inserted: !!(res && res.ok),
      reason: res && res.reason ? res.reason : null,
      message: res && res.message ? res.message : null,
      selector: res && res.selector ? res.selector : null,
      box: res && res.box ? res.box : null,
      textLength: res && res.textLength ? res.textLength : text.length,
      host,
    };
  }

  if (m.cmd === "call") {
    const callId = typeof m.call_id === "string" ? m.call_id.trim() : "";
    const task = typeof m.task_id === "string" && m.task_id ? m.task_id : "task-1";
    const nonce = typeof m.nonce === "string" ? m.nonce : "";
    const tool = typeof m.tool === "string" ? m.tool : "";

    // [TRACE] S2: вход вызова. traceId = call_id (уникален в сессии благодаря
    // dedup) — сквозная корреляция с content.js и хостом.
    tlog("S2-in", callId, {
      tool,
      task,
      from: fromPage ? "page" : "popup",
      tab: (sender && sender.tab && sender.tab.id) || null,
    });

    if (!callId) {
      tlog("S2-reject", "-", { code: "INVALID_ARGUMENT", why: "no call_id" });
      return Promise.reject(
        Object.assign(new Error("call_id обязателен"), {
          code: "INVALID_ARGUMENT",
        })
      );
    }

    if (fromPage && !pageOriginOk(sender)) {
      const bad = (() => {
        try {
          return new URL(sender.url).origin;
        } catch (e) {
          return String(sender.url);
        }
      })();

      tlog("S2-reject", callId, { code: "POLICY_DENIED", origin: bad });
      return Promise.reject(
        Object.assign(new Error("origin not allowed: " + bad), {
          code: "POLICY_DENIED",
        })
      );
    }

    if (!isNonceValid(nonce)) {
      tlog("S2-reject", callId, { why: "invalid nonce" });
      return Promise.reject(
        Object.assign(
          new Error("invalid session nonce — вставь актуальный контракт через popup"),
          { code: "INVALID_ARGUMENT" }
        )
      );
    }

    if (hasSeen(nonce, callId)) {
      // [TRACE] дубли — ключевая улика для гипотезы re-render (F2)
      tlog("S2-reject", callId, { why: "duplicate call_id" });
      return Promise.reject(
        Object.assign(new Error("duplicate call_id: " + callId), {
          code: "INVALID_ARGUMENT",
        })
      );
    }

    if (!port) {
      tlog("S2-reject", callId, { why: "host not connected" });
      return Promise.reject(new Error("host not connected"));
    }

    const tabId = fromPage ? sender.tab.id : null;
    const origin = fromPage ? safeOrigin(sender) : "popup";

    const rate = checkAndBumpRates({ task, tabId, origin });
    if (rate) {
      tlog("S2-reject", callId, { code: rate.code });
      return Promise.reject(
        Object.assign(new Error(rate.message), {
          code: rate.code,
          retryable: true,
        })
      );
    }

    rememberSeen(nonce, callId);

    tlog("S2-ok", callId, { tool, task });

    return new Promise((resolve, reject) => {
      pending.set(callId, {
        resolve,
        reject,
        fromPage,
        task_id: task,
        tab_id: tabId,
        origin,
        ts: Date.now(), // [TRACE] для замера ms до S8-recv
      });

      const timeout = GATEWAY_TOOLS.has(tool) ? CALL_TIMEOUT : MCP_CALL_TIMEOUT;

      setTimeout(() => {
        if (pending.has(callId)) {
          tlog("S3-timeout", callId, { after_ms: timeout, tool });
          pending.delete(callId);
          reject(
            Object.assign(new Error("timeout — используй новый call_id"), {
              code: "TIMEOUT",
              retryable: true,
            })
          );
        }
      }, timeout);

      const payload = {
        type: "call",
        task_id: task,
        call_id: callId,
        tool,
        args: m.args || {},
      };

      const sent = send(payload);

      // [TRACE] S3: уход в native messaging (bytes ≈ длина JSON-фрейма)
      tlog("S3-send", callId, {
        tool,
        bytes: JSON.stringify(payload).length,
        sent,
      });

      if (!sent) {
        pending.delete(callId);
        seenCallIds.delete(seenKey(nonce, callId));
        scheduleSaveSeen();
        reject(new Error("host not connected"));
      }
    });
  }

  if (m.cmd === "confirm") {
    if (fromPage) {
      return Promise.reject(new Error("confirm — только из доверенного UI"));
    }

    const c = confirmations.get(m.call_id);
    if (!c) {
      return Promise.reject(new Error("нет подтверждения: " + m.call_id));
    }

    tlog("S9-confirm", m.call_id, { decision: m.decision });

    if (
      !send({
        type: "control",
        op: m.decision === "commit" ? "commit" : "reject",
        tx_id: c.tx_id,
        token: c.token,
      })
    ) {
      return Promise.reject(new Error("host not connected"));
    }

    return { sent: true };
  }

  return undefined;
});

loadState().then(() => {
  loadTrace();
  connect();
  updateBadge();
});