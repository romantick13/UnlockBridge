// popup.js — статус тянет из background раз в секунду.
// M4.1: MCP-статус + health-сверка тулов + ⏰ expired + budget-error.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

async function refresh() {
  const s = await browser.runtime.sendMessage({ cmd: "status" });
  if (s.connected) {
    $("state").innerHTML =
      '<span class="ok">● connected</span> · reconnects: ' + s.reconnects;
  } else {
    $("state").innerHTML =
      '<span class="err">○ disconnected</span> · reconnects: ' + s.reconnects +
      (s.lastError
        ? '<br><span class="err">' + esc(s.lastError.code) + ": " +
          esc(s.lastError.message) + "</span>"
        : "");
  }

  if (s.hello) {
    let mcpLine;
    if (s.hello.mcp) {
      mcpLine = "MCP: connected" +
        (s.hello.mcp_version ? " (server v" + s.hello.mcp_version + ")" : "");
      if (s.hello.mcp_health === "degraded") {
        mcpLine += '\n<span class="warn">⚠️ HEALTH: нет тулов: ' +
          esc((s.hello.mcp_missing || []).join(", ")) + "</span>";
      }
    } else if (s.hello.mcp_status === "waiting") {
      mcpLine = 'MCP: <span class="warn">WAITING — запусти ContextBridge!</span>';
    } else {
      mcpLine = "MCP: off (mcp_url не задан)";
    }
    // innerHTML со своими span'ами + esc() на все внешние строки
    $("mcp").innerHTML = mcpLine;
    $("tools").textContent =
      "workspaces: " + s.hello.workspaces.join(", ") +
      "\ntools: " + s.hello.tools.join(", ");
  }
  $("budget").textContent = s.lastBudgetError
    ? "⚠️ BUDGET: " + s.lastBudgetError : "";

  renderConfirms(s.confirmations || []);
}

function renderConfirms(list) {
  const box = $("confirms");
  if (!list.length) {
    box.innerHTML = "<i>нет ожидающих подтверждений</i>";
    return;
  }
  box.innerHTML = "";
  for (const c of list) {
    const d = document.createElement("div");
    d.className = "confirm";
    const sum = c.summary || {};
    const left = Math.max(0, Math.round((c.expires_at || 0) - Date.now() / 1000));
    const expired = left <= 0;
    const head = document.createElement("div");
    head.innerHTML = "<b>" + esc(sum.path || "?") + "</b> · " +
      esc(sum.kind || c.kind || "?") + " · +" +
      (sum.added_lines != null ? sum.added_lines : "?") + "/-" +
      (sum.removed_lines != null ? sum.removed_lines : "?") + " · " +
      (expired
        ? '<span class="warn">⏰ истёк — отклонится при попытке</span>'
        : "TTL " + left + "с");
    const pre = document.createElement("pre");
    pre.textContent = c.diff || "";
    const ok = document.createElement("button");
    ok.textContent = "Применить";
    ok.disabled = expired;
    ok.onclick = () => decide(c.call_id, "commit");
    const no = document.createElement("button");
    no.textContent = "Отклонить";
    no.onclick = () => decide(c.call_id, "reject");
    d.append(head, pre, ok, no);
    box.appendChild(d);
  }
}

async function decide(callId, decision) {
  try {
    await browser.runtime.sendMessage({ cmd: "confirm", call_id: callId, decision });
    $("out").textContent = decision + " → отправлено, смотри чат";
  } catch (e) {
    $("out").textContent = "ERROR: " + e.message;
  }
  refresh();
}

 $("openmock").addEventListener("click", async () => {
  await browser.tabs.create({ url: browser.runtime.getURL("mock.html") });
  window.close();
});

 $("test").addEventListener("click", async () => {
  $("out").textContent = "calling list_dir…";
  try {
    const s = await browser.runtime.sendMessage({ cmd: "status" });
    const wsList = (s.hello && s.hello.workspaces) || [];
    if (!wsList.length) {
      $("out").textContent = "нет workspace'ов в конфиге";
      return;
    }
    const ws = wsList[0];   // первый доступный (сейчас MDC)
    const data = await browser.runtime.sendMessage({
      cmd: "call", tool: "list_dir", args: { ws: ws, path: "." },
    });
    $("out").textContent =
      `ws: ${ws}\n` +
      (data.entries || []).slice(0, 20)
        .map(([name, kind]) => kind.padEnd(6) + " " + name).join("\n") +
      (data.truncated ? "\n…(truncated)" : "");
  } catch (e) {
    $("out").textContent = "ERROR: " + e.message;
  }
});

// ==================== Clipboard-мост: чат <-> расширение ====================
// Цикл: выделил mcp-call в чате → Ctrl+C → [Выполнить из буфера] →
// → strict-парсер → background → host → ContextBridge → result в память →
// → [Скопировать result в буфер] → Ctrl+V в чат → модель продолжает.

let clipResult = null;   // последний tool-result (текст)
let clipCallId = null;

function cbLog(msg, isErr = false) {
  $("cbStatus").textContent = msg;
  $("cbStatus").style.color = isErr ? "#c00000" : "";
}

 $("clipRun").addEventListener("click", async () => {
  try {
    cbLog("читаю буфер…");
    const raw = await navigator.clipboard.readText();
    if (!raw || !raw.trim()) { cbLog("буфер пуст", true); return; }

    // Тот же strict-парсер, что и у живого сайта (adapters/parser.js)
    const r = parseMcpCall(raw);
    if (r.kind === "none") {
      cbLog("в буфере нет mcp-call блока — выдели блок в чате и Ctrl+C", true);
      return;
    }
    if (r.kind === "unterminated") {
      cbLog("блок незакрыт (стриминг?) — скопируй завершённый", true);
      return;
    }
    if (r.kind === "invalid") {
      clipResult = formatToolResult({
        call_id: "unknown", status: "error",
        meta: { code: r.code }, data: r.message + "\nretry: yes",
      });
      cbLog("битый блок — result сформирован, скопируй в чат", true);
      return;
    }

    // kind === "call" — выполняем через background (тот же путь, что и сайт)
    const c = r.call;
    cbLog("выполняю: " + c.tool + " · call_id=" + c.call_id);
    try {
      const data = await browser.runtime.sendMessage({
        cmd: "call",
        nonce: c.nonce,
        task_id: c.task_id || "task-1",
        call_id: c.call_id,
        tool: c.tool,
        args: c.args || {},
      });
      clipResult = formatToolResultFor(c.call_id, data);
      clipCallId = c.call_id;
      cbLog("готово — жми [Скопировать result в буфер]");
    } catch (e) {
      clipResult = formatToolResult({
        call_id: c.call_id, status: "error",
        meta: { code: e.code || "TRANSPORT" },
        data: e.message + "\nretry: " + (e.retryable ? "yes" : "no"),
      });
      cbLog("ошибка вызова — result сформирован, скопируй в чат", true);
    }
  } catch (e) {
    cbLog("clipboard error: " + e.message + " (нужно кликнуть по кнопке," +
          " чтобы браузер дал доступ к буферу)", true);
  }
});

 $("clipCopy").addEventListener("click", async () => {
  if (!clipResult) { cbLog("нечего копировать — сначала выполни", true); return; }
  try {
    await navigator.clipboard.writeText(clipResult);
    cbLog("result в буфере — вставь в чат (Ctrl+V) и отправь");
  } catch (e) {
    cbLog("clipboard write error: " + e.message, true);
  }
});

// Форматирование результата — 1:1 с content.js (единый конверт)
function formatToolResultFor(callId, data) {
  if (data && data.model && data.control) data = data.model;
  if (data && data.status === "awaiting_user_confirmation") {
    const s = data.diff_summary || {};
    return "[tool-result call_id=" + callId + "]\n" +
      "status: awaiting_user_confirmation\n" +
      "path: " + s.path + " · kind: " + s.kind +
      " · +" + s.added_lines + "/-" + s.removed_lines + "\n" +
      "diff — в доверенном UI расширения (иконка MCP Bridge)";
  }
  if (data && data.tool === "read_file") {
    return "[tool-result call_id=" + callId + "]\n" +
      "status: " + data.status + "\n" +
      "tool: read_file · path: " + data.path + "\n" +
      "lines: " + (data.offset + 1) + "-" + (data.offset + data.returned_lines) +
      " · truncated: " + data.truncated +
      " · next_offset: " + data.next_offset + "\n" +
      "<<<BEGIN DATA>>>\n" + data.content + "<<<END DATA>>>";
  }
  if (data && data.kind === "untrusted-data" && data.content !== undefined) {
    return "[tool-result call_id=" + callId + "]\n" +
      "status: " + data.status + "\n" +
      "tool: " + data.tool + "\n" +
      "<<<BEGIN DATA>>>\n" + data.content + "<<<END DATA>>>";
  }
  return "[tool-result call_id=" + callId + "]\n" + JSON.stringify(data, null, 2);
}

// финал 2PC: обновить буфер результатом для чата
browser.runtime.onMessage.addListener((m) => {
  if (m && m.type === "control_result" && m.ok && m.data && m.data.status
      && clipCallId) {
    clipResult = "[tool-result call_id=" + clipCallId + "]\nstatus: "
      + m.data.status
      + (m.data.reason ? "\nreason: " + m.data.reason : "");
    cbLog("«" + m.data.status + "» — жми [Скопировать result в буфер]");
  }
});

refresh();
setInterval(refresh, 1000);