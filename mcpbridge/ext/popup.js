// popup.js — статус тянет из background раз в секунду.
// v1.4.0-hotfix:
// - clipboard-мост удалён;
// - insert_skill без confirm();
// - длинные статусы переносятся;
// - nonce показывается маскированно, полный — в title.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[c]));

function maskNonce(nonce) {
  if (!nonce) return "(не задан)";
  if (nonce.length <= 10) return nonce;
  return nonce.slice(0, 6) + "…" + nonce.slice(-4);
}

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
    let serverLine;
    if (s.hello.mcp) {
      serverLine = "Server: connected" +
        (s.hello.mcp_version ? " (v" + esc(s.hello.mcp_version) + ")" : "");
      if (s.hello.mcp_health === "degraded") {
        serverLine += '\n<span class="warn">⚠️ HEALTH: нет тулов: ' +
          esc((s.hello.mcp_missing || []).join(", ")) + "</span>";
      }
    } else if (s.hello.mcp_status === "waiting") {
      serverLine = 'Server: <span class="warn">WAITING — запусти MCP-сервер!</span>';
    } else {
      serverLine = "Server: off (mcp_url не задан)";
    }

    $("mcp").innerHTML = serverLine;
    $("tools").textContent =
      "workspaces: " + (s.hello.workspaces || []).join(", ") +
      "\ntools: " + (s.hello.tools || []).join(", ");
  }

  $("budget").textContent = s.lastBudgetError
    ? "⚠️ BUDGET: " + s.lastBudgetError
    : "";

  $("nonce").textContent = maskNonce(s.nonce);
  $("nonce").title = s.nonce || "";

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
    await browser.runtime.sendMessage({
      cmd: "confirm",
      call_id: callId,
      decision,
    });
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

$("insertSkill").addEventListener("click", async () => {
  $("out").textContent = "вставляю контракт…";

  try {
    const r = await browser.runtime.sendMessage({ cmd: "insert_skill" });

    if (r && r.ok) {
      $("out").textContent =
        "Контракт вставлен в " + (r.host || "активный чат") +
        (r.inserted ? "" : "\nВнимание: поле ввода не подтвердил вставку");
    } else {
      const stage = r && r.stage ? r.stage : "unknown";
      const reason = r && r.reason ? r.reason : "";
      const message = r && r.message ? r.message : "неизвестная ошибка";
      const host = r && r.host ? "\nhost: " + r.host : "";

      $("out").textContent =
        "Не вставлено\nstage: " + stage +
        (reason ? "\nreason: " + reason : "") +
        "\nmessage: " + message +
        host;
    }
  } catch (e) {
    $("out").textContent = "ERROR: " + (e && e.message ? e.message : String(e));
  }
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

    if (!s.nonce) {
      $("out").textContent = "nonce не задан — жми Rotate";
      return;
    }

    const ws = wsList[0];
    const callId = "popup-test-" + Date.now().toString(16);

    const data = await browser.runtime.sendMessage({
      cmd: "call",
      nonce: s.nonce,
      task_id: "popup-test",
      call_id: callId,
      tool: "list_dir",
      args: { ws: ws, path: "." },
    });

    $("out").textContent =
      "ws: " + ws + "\n" +
      (data.entries || []).slice(0, 20)
        .map(([name, kind]) => String(kind).padEnd(6) + " " + name)
        .join("\n") +
      (data.truncated ? "\n…(truncated)" : "");
  } catch (e) {
    $("out").textContent =
      "ERROR: " +
      (e && e.code ? e.code + ": " : "") +
      (e && e.message ? e.message : String(e));
  }
});

$("rotateNonce").addEventListener("click", async () => {
  $("out").textContent = "ротирую nonce…";

  try {
    const r = await browser.runtime.sendMessage({ cmd: "rotate_nonce" });
    const newNonce = r && r.nonce ? r.nonce : "";

    $("out").textContent =
      "nonce ротирован\n" +
      "новый: " + newNonce + "\n" +
      "старый работает ещё 5 минут (grace)";
  } catch (e) {
    $("out").textContent = "ERROR rotate: " + (e && e.message ? e.message : String(e));
  }

  refresh();
});

 $("insertNonce").addEventListener("click", async () => {
  $("out").textContent = "вставляю nonce…";

  try {
    const s = await browser.runtime.sendMessage({ cmd: "status" });
    if (!s.nonce) {
      $("out").textContent = "nonce не задан";
      return;
    }

    const r = await browser.runtime.sendMessage({
      cmd: "insert_nonce",
      nonce: s.nonce,
    });

    if (r && r.ok) {
      $("out").textContent =
        "Новый nonce вставлен в чат (" + (r.host || "активный чат") +
        ") — жми Send";
    } else {
      $("out").textContent =
        "Не вставлено: " + ((r && r.reason) || "неизвестно") +
        ((r && r.message) ? "\n" + r.message : "");
    }
  } catch (e) {
    $("out").textContent = "ERROR: " + (e && e.message ? e.message : String(e));
  }
});

refresh();
setInterval(refresh, 1000);