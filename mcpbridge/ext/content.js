// content.js — мост реального чат-сайта и background. Режим prefill:
// НИЧЕГО не отправляется само — tool-result кладётся в поле ввода, Send жмёшь ты.
//
// v1.5.3 [fix-41 + insert_nonce]:
//  - insert_nonce перенесён в ГЛАВНЫЙ async-listener (был вставлен в
//    не-async listener ветки no-adapter → await вне async → SyntaxError
//    всего файла → content молча умирал: __mcpContent undefined, DEAD
//    на sendMessage). Грабля №41: await в не-async контексте убивает
//    весь файл; после правок JS — консоль ВКЛАДКИ первой.
//  - insert_nonce: вставка короткого nonce-сообщения в поле ввода
//    (заполняется background'ом: «Новый nonce сессии: …») — для случая
//    Rotate без вставки всей простыни контракта.
//  - duplicate-доставка: молчаливый skip (deadlock тишины, кейс Session 8)
//    заменён доставкой ошибки модели (текст-fallback и structural обе
//    ветки); onlyIfEmpty — не затирать текст владельца.
// v1.4.9-content [rev-Kimi-6]: K-15a (tlog результата lost-placeholder),
//   K-16-1 (FIFO-эвикция), K-16-2 (detachedLogged чистится при
//   пересоздании rec). Вердикт Кими: «катить».
// v1.4.8 [rev-Kimi-5]: K-15 (lost: безусловный placeholder + markHandled
//   без tail-сверки, симметрично call/invalid), K-16 (анти-спам detach).
// v1.4.7 [rev-Kimi-4]: K-10 (no-id invalid: один prefill, без кэша),
//   K-11 (гвард пустого снапшота → S1-node-detached), K-12
//   (beforeunload best-effort), K-13 (readClean-гвард), K-14
//   (settleAfterDelivery общий для call/invalid).
// v1.4.6 [rev-Kimi-3]: K-1 (normalizeResp: 2 контракта background),
//   K-2 (scheduleRetry), K-3 (чистка undelivered на ok), K-4 (invalid
//   под стабильным id; no-id — no-requeue), K-5 (duplicate fallback),
//   K-6 (forced+call: tail-сверка), K-7 (нет init-цикла по пустому кэшу),
//   K-9 (свежий снапшот после ожидания).
// v1.4.5 [rev-Kimi-2]: markHandled после доставки, oldest→newest обход,
//   forced одноразовый, kind:none в forced не хоронится, rec.el-валидация.
// v1.4.4: пустышки не хоронятся НИКОГДА (Svelte: id переживает смерть узла).
// v1.4.1: TRACE S1/S8/S10 (dump: __dumpTrace), handled по стабильному id,
//   ошибки onlyIfEmpty.
// Матрица доставки: data → безусловно; error → onlyIfEmpty + retry;
//   delivery_lost → безусловно (последняя весть); bridge_final → безусловно.
"use strict";
(() => {
  if (window.__mcpContent) return;
  window.__mcpContent = true;

  const adapter =
    typeof AdapterRegistry !== "undefined"
      ? AdapterRegistry.forUrl(location.href)
      : null;

  if (!adapter) {
    console.warn("[unlockbridge] no adapter for", location.href);

    browser.runtime.onMessage.addListener((m) => {
      if (m && m.type === "insert_skill") {
        return Promise.resolve({
          ok: false,
          reason: "no_adapter",
          host: location.host,
          url: location.href,
        });
      }
      if (m && m.type === "insert_nonce") {
        return Promise.resolve({
          ok: false,
          reason: "no_adapter",
          host: location.host,
          url: location.href,
        });
      }
    });

    return;
  }

  // nonce используется как проверка живости background в init.
  // Валидацию nonce делает background на cmd:"call" (content — недоверенный
  // валидатор).
  let nonce = null;
  const handledEls = new WeakSet();
  const handledIds = new Set();       // ТОЛЬКО содержательные, ТОЛЬКО после доставки
  const HANDLED_IDS_CAP = 400;
  const s1Seen = new Map();           // traceKey -> {kind, since, el, forced}
  const S1_SEEN_CAP = 200;
  const pendingStubs = new Map();     // анти-спам defer-лога; НЕ handled
  const detachedLogged = new Set();   // [K-16] анти-спам S1-node-detached.
  const DETACHED_CAP = 100;           // Эвикция FIFO (вставка+удаление старейшего).
  let checking = false;
  let debounce = null;
  let retryTimer = null;

  const undelivered = new Map();      // call_id -> {text, kind}; БЕЗ ключей el#i
  const deliveryCycles = new Map();   // call_id -> тактов с недоставленным

  const STUB_MIN_LEN = 4;             // короче = пустышка (пробелы/пусто)
  const STUBS_CAP = 200;
  const STALE_PARSE_MS = 90000;       // форс-парс: одноразовый на сообщение
  const DELIVER_MAX_TRIES = { data: 5, error: 3 };
  const DELIVER_WAIT_MS = 5000;
  const DELIVER_MAX_CYCLES = 3;

  // [K-13] Безопасное чтение cleaned-текста: _cleanText приватен; у
  // будущего адаптера без него получали бы TypeError каждый такт.
  const readClean = (el) =>
    typeof adapter._cleanText === "function"
      ? adapter._cleanText(el)
      : (el && el.textContent) || "";

  function tlog(stage, trace, data = {}) {
    const payload = { stage, trace: String(trace || "-"), data };
    try {
      console.log("[trace]", stage, payload.trace, data);
      browser.runtime.sendMessage({ cmd: "trace", ...payload }).catch(() => {});
    } catch (e) { /* расширение перезагружается — молча */ }
  }

  function markHandled(m) {
    if (m.id) {
      handledIds.add(m.id);
      pendingStubs.delete(m.id);
      if (handledIds.size > HANDLED_IDS_CAP) {
        handledIds.delete(handledIds.values().next().value);
      }
    }
    handledEls.add(m.el);
  }

  function isHandled(m) {
    if (m.id && handledIds.has(m.id)) return true;
    return handledEls.has(m.el);
  }

  // [K-2] retry обязан случаться даже при молчащем MutationObserver
  // (стрим кончился, failed-prefill DOM не менял).
  function scheduleRetry() {
    if (retryTimer) return;
    retryTimer = setTimeout(() => {
      retryTimer = null;
      checkNewMessages();
    }, DELIVER_WAIT_MS);
  }

  function waitFor(fn, timeoutMs, stepMs = 500) {
    return new Promise((res) => {
      const t0 = Date.now();
      (function poll() {
        const v = fn();
        if (v) return res(v);
        if (Date.now() - t0 > timeoutMs) return res(null);
        setTimeout(poll, stepMs);
      })();
    });
  }

  function sleep(ms) { return new Promise((res) => setTimeout(res, ms)); }

  function inputSelector() {
    return (
      (typeof SEL !== "undefined" && SEL.inputBox) ||
      "textarea, [contenteditable='true']"
    );
  }

  function describeBox(box) {
    if (!box) return null;
    return {
      tag: box.tagName,
      id: box.id || null,
      className: box.className || null,
      isContentEditable: box.isContentEditable || false,
      valueLength: typeof box.value === "string" ? box.value.length : null,
      textLength: typeof box.textContent === "string" ? box.textContent.length : null,
    };
  }

  function toolResultText(callId, data) {
    if (data && data.model && data.control) data = data.model;

    if (data && data.status === "awaiting_user_confirmation") {
      const s = data.diff_summary || {};
      return (
        "[tool-result call_id=" + callId + "]\n" +
        "status: awaiting_user_confirmation\n" +
        "path: " + s.path + " · kind: " + s.kind +
        " · +" + s.added_lines + "/-" + s.removed_lines + "\n" +
        "diff — в доверенном UI расширения (иконка UnlockBridge)"
      );
    }

    if (data && data.tool === "read_file") {
      return (
        "[tool-result call_id=" + callId + "]\n" +
        "status: " + data.status + "\n" +
        "tool: read_file · path: " + data.path + "\n" +
        "lines: " + (data.offset + 1) + "-" + (data.offset + data.returned_lines) +
        " · truncated: " + data.truncated +
        " · next_offset: " + data.next_offset + "\n" +
        "<<<BEGIN DATA>>>\n" + data.content + "<<<END DATA>>>"
      );
    }

    if (data && data.kind === "untrusted-data" && data.content !== undefined) {
      return (
        "[tool-result call_id=" + callId + "]\n" +
        "status: " + data.status + "\n" +
        "tool: " + data.tool + "\n" +
        "<<<BEGIN DATA>>>\n" + data.content + "<<<END DATA>>>"
      );
    }

    return (
      "[tool-result call_id=" + callId + "]\n" +
      JSON.stringify(data, null, 2)
    );
  }

  function errorResultText(callId, err) {
    return (
      "[tool-result call_id=" + callId + "]\nstatus: error\n" +
      "code: " + (err.code || "TRANSPORT") + "\nmessage: " + err.message + "\n" +
      "retry: " + (err.retryable ? "yes" : "no")
    );
  }

  // [K-1] Объединение контрактов: структурный {ok,data} | legacy {status} | ошибка.
  function normalizeResp(resp) {
    if (resp && resp.ok === true) return { kind: "data", data: resp.data };
    if (resp && resp.ok === false && resp.error) {
      return { kind: "error", error: resp.error };
    }
    if (resp && typeof resp.status === "string") {
      return { kind: "data", data: resp };
    }
    return {
      kind: "error",
      error: {
        code: (resp && resp.code) || "TRANSPORT",
        message: (resp && (resp.message || JSON.stringify(resp).slice(0, 200))) ||
                 "no response",
        retryable: false,
      },
    };
  }

  // 'ok' | 'retry' | 'lost'.
  // [K-3] чистка кэша на ok; [K-15] lost → безусловный placeholder.
  async function deliverResult(callId, text, kind) {
    const maxTries = DELIVER_MAX_TRIES[kind] || 3;
    for (let a = 1; a <= maxTries; a++) {
      const ok = await adapter.prefill(
        text,
        kind === "error" ? { onlyIfEmpty: true } : {}
      );
      tlog("S10-prefill", callId, { ok, attempt: a, kind, len: text.length });
      if (ok) {
        undelivered.delete(callId);
        deliveryCycles.delete(callId);
        return "ok";
      }
      if (a < maxTries) await sleep(DELIVER_WAIT_MS);
    }
    undelivered.set(callId, { text, kind });
    const cycles = (deliveryCycles.get(callId) || 0) + 1;
    deliveryCycles.set(callId, cycles);
    if (cycles > DELIVER_MAX_CYCLES) {
      undelivered.delete(callId);
      deliveryCycles.delete(callId);
      tlog("S10-lost", callId, { kind, cycles });
      // [K-15] Безусловный placeholder: последняя весть модели о потере.
      // [K-15a] Результат placeholder'а логируется: lost-ветка — то место,
      // где диагностика дороже всего. Ретрай сознательно: попытки исчерпаны.
      const okLost = await adapter.prefill(
        "[tool-result call_id=" + callId + "]\nstatus: delivery_lost\n" +
        "message: результат не смог встать в поле ввода; запроси повтор вызова",
        {}
      );
      tlog("S10-lost-placeholder", callId, { ok: okLost });
      return "lost";
    }
    return "retry";
  }

  // 'ok' | 'retry' | 'lost'
  async function executeCall(c) {
    // Уже исполнен, не доставлен → из кэша, БЕЗ переисполнения
    // (background пометил call_id seen — повтор вернёт duplicate).
    if (undelivered.has(c.call_id)) {
      const u = undelivered.get(c.call_id);
      tlog("S2-cache", c.call_id, { kind: u.kind });
      return await deliverResult(c.call_id, u.text, u.kind);
    }

    tlog("S2-exec", c.call_id, {
      tool: c.tool,
      args_preview: JSON.stringify(c.args).slice(0, 160),
    });

    let resp = null;
    try {
      resp = await browser.runtime.sendMessage({
        cmd: "call",
        nonce: c.nonce,
        task_id: c.task_id,
        call_id: c.call_id,
        tool: c.tool,
        args: c.args,
      });
    } catch (e) {
      // [K-5 + v1.5.3 fix] Firefox messaging теряет e.code — fallback по
      // тексту. duplicate: модель ДОЛЖНА получить ошибку (сменит call_id
      // сама), юзер — след в инпуте. Молчаливый skip = deadlock тишины
      // (живой кейс Session 8: модель ждёт, юзер ждёт, логи — DevTools).
      if (/duplicate call_id/i.test((e && e.message) || "")) {
        tlog("S10-duplicate", c.call_id, { reason: "duplicate — delivering" });
        return await deliverResult(
          c.call_id,
          errorResultText(c.call_id, {
            code: "INVALID_ARGUMENT",
            message: "duplicate call_id — use the next call_id in sequence",
            retryable: true,
          }),
          "error"
        );
      }
      const err = {
        code: "TRANSPORT",
        message: (e && e.message) || String(e),
        retryable: false,
      };
      return await deliverResult(c.call_id, errorResultText(c.call_id, err), "error");
    }

    const n = normalizeResp(resp);

    if (n.kind === "error") {
      // [K-5 + v1.5.3 fix] structural duplicate: доставляем модели.
      if (
        n.error.code === "INVALID_ARGUMENT" &&
        /duplicate/i.test(n.error.message || "")
      ) {
        tlog("S10-duplicate", c.call_id, { reason: "duplicate (structural) — delivering" });
        return await deliverResult(
          c.call_id,
          errorResultText(c.call_id, n.error),
          "error"
        );
      }
      tlog("S8-back", c.call_id, { error: n.error.code, message: n.error.message });
      return await deliverResult(
        c.call_id, errorResultText(c.call_id, n.error), "error"
      );
    }

    const data = n.data;
    tlog("S8-back", c.call_id, {
      status: data && data.status,
      size: data && data.content ? data.content.length : null,
    });
    return await deliverResult(c.call_id, toolResultText(c.call_id, data), "data");
  }

  // [K-14] «Похоронить или дать хвосту доехать» — call и invalid после ok.
  // В forced-режиме текст мог вырасти: не хороним, следующий такт
  // перепарсит (второй блок → invalid → модель самокорректируется).
  function settleAfterDelivery(m, rec, traceKey, forced) {
    if (forced) {
      const tail = readClean(m.el);
      if (tail !== m.text) {
        tlog("S1-tail-grew", traceKey, {
          before: m.text.length,
          after: tail.length,
        });
        rec.since = Date.now();
        return;
      }
    }
    markHandled(m);
  }

  async function checkNewMessages() {
    if (checking) {
      console.log("[unlockbridge] check: SKIP — предыдущая проверка идёт");
      return;
    }

    checking = true;

    try {
      const msgs = adapter.extractAssistantMessages();
      const now = Date.now();
      const stubSeen = new Set();

      // oldest → newest: готовые старые не голодают за стримящимся новым.
      for (let i = 0; i < msgs.length; i++) {
        const m = msgs[i];
        if (isHandled(m)) continue;

        const traceKey = m.id || ("el#" + i);

        // Пустышка: отложить (анти-спам) и идти дальше. НИКОГДА не хоронить:
        // Svelte перестраивает узлы, id переживает элемент (баг из прода).
        if (m.text.trim().length < STUB_MIN_LEN) {
          stubSeen.add(traceKey);
          if (!pendingStubs.has(traceKey)) {
            if (pendingStubs.size >= STUBS_CAP) {
              pendingStubs.delete(pendingStubs.keys().next().value);
            }
            pendingStubs.set(traceKey, now);
            tlog("S1-stub-defer", traceKey, { idx: i, len: m.text.length });
          }
          continue;
        }
        if (pendingStubs.has(traceKey)) {
          tlog("S1-stub-grew", traceKey, { len: m.text.length });
          pendingStubs.delete(traceKey);
        }

        // rec хранит el: чужой узел под тем же ключом → свежая запись
        // (иначе чужой since даст ложный forced).
        let rec = s1Seen.get(traceKey);
        if (!rec || rec.el !== m.el) {
          if (rec) {
            tlog("S1-node-changed", traceKey, {});
            // [K-16-2] под этим ключом теперь ДРУГОЕ сообщение: старый
            // detach-лог не должен глушить диагностику нового узла
            detachedLogged.delete(traceKey);
          }
          rec = { kind: "new", since: now, el: m.el, forced: false };
          s1Seen.set(traceKey, rec);
          if (s1Seen.size > S1_SEEN_CAP) {
            s1Seen.delete(s1Seen.keys().next().value);
          }
          tlog("S1-scan", traceKey, {
            idx: i,
            len: m.text.length,
            preview: m.text.slice(0, 120),
          });
        }

        // Стабильность cleaned-текста / одноразовый форс-парс.
        let forced = false;
        if (!rec.forced && now - rec.since > STALE_PARSE_MS) {
          rec.forced = true;
          forced = true;
          tlog("S1-parse-forced", traceKey, { waited_ms: now - rec.since });
        } else {
          const stable = await adapter.waitForCompletion(m.el, 25000);
          if (!stable) {
            console.log("[unlockbridge] check: msg#", i, "не стабилен (стриминг)");
            break;                    // новее него — тоже стримится
          }
        }

        // [K-11] Свежий снапшот с гвардом: пусто = узел умер за время
        // ожидания → parseMcpCall("") дал бы none → хоронили бы
        // непрочитанное. Не хороним; rec.el подхватит новый узел.
        const fresh = readClean(m.el);
        if (fresh.trim().length >= STUB_MIN_LEN) {
          m.text = fresh;
        } else {
          // [K-16] анти-спам: лог один на ключ, эвикция FIFO
          if (!detachedLogged.has(traceKey)) {
            if (detachedLogged.size >= DETACHED_CAP) {
              detachedLogged.delete(detachedLogged.values().next().value);
            }
            detachedLogged.add(traceKey);
            tlog("S1-node-detached", traceKey, { waited_ms: now - rec.since });
          }
          s1Seen.delete(traceKey);
          continue;
        }

        const r = parseMcpCall(m.text);

        if (rec.kind !== r.kind) {
          rec.kind = r.kind;
          rec.since = now;
          tlog("S1-parse", traceKey, {
            kind: r.kind,
            msg: r.message || null,
            call_id: r.call ? r.call.call_id : null,
            tool: r.call ? r.call.tool : null,
            forced,
          });
        }

        if (r.kind === "unterminated") break;   // НЕ помечаем: допишут

        if (r.kind === "none") {
          if (forced) {
            rec.since = Date.now();             // модель ещё допишет
            continue;
          }
          markHandled(m);                       // осел, финальный вид, не команда
          continue;
        }

        if (r.kind === "invalid") {
          const errText = errorResultText("unknown", {
            code: r.code, message: r.message, retryable: true,
          });
          if (m.id) {
            const outcome = await deliverResult(m.id, errText, "error");
            if (outcome === "lost") {
              markHandled(m);                   // [K-15] симметрично call
            } else if (outcome === "ok") {
              settleAfterDelivery(m, rec, traceKey, forced);   // [K-14]
            }
            // 'retry' → end-of-tick scheduleRetry поднимет такт
          } else {
            // [K-10] Стабильного ключа нет: ОДИН прямой prefill, без кэша.
            // markHandled независимо от исхода — петля недопустима.
            const ok = await adapter.prefill(errText, { onlyIfEmpty: true });
            tlog("S10-prefill-once", traceKey, { ok, kind: "error", noid: true });
            markHandled(m);
          }
          break;
        }

        if (r.kind === "call") {
          const outcome = await executeCall(r.call);
          if (outcome === "lost") {
            // [K-15] lost → хороним независимо от хвоста: duplicate-путь
            // всё равно похоронил бы, а модель уже извещена placeholder'ом.
            markHandled(m);
          } else if (outcome === "ok") {
            settleAfterDelivery(m, rec, traceKey, forced);       // [K-14]
          }
          // 'retry' → кэш + scheduleRetry доставят без переисполнения
          if (outcome === "retry") scheduleRetry();
          break;
        }
      }

      for (const id of [...pendingStubs.keys()]) {
        if (!stubSeen.has(id)) pendingStubs.delete(id);
      }

      // [K-2] в кэше что-то живёт → тик само-планируется
      if (undelivered.size > 0) scheduleRetry();

    } finally {
      checking = false;
    }
  }

  new MutationObserver(() => {
    clearTimeout(debounce);
    debounce = setTimeout(checkNewMessages, 300);
  }).observe(document.body, {
    childList: true,
    characterData: true,
    subtree: true,
  });

  browser.runtime.onMessage.addListener(async (m) => {
    // [v1.5.3] insert_nonce: короткое nonce-сообщение в поле ввода
    // (Rotate без вставки простыни контракта). ЖИВЁТ В ASYNC-LISTENER:
    // await здесь легален (грабля №41 — не переносить в не-async!).
    if (m && m.type === "insert_nonce") {
      try {
        const selector = inputSelector();
        const box = document.querySelector(selector);
        const text = typeof m.text === "string" ? m.text : "";

        tlog("S10-nonce", "-", { selector, ok: !!box && !!text.trim() });

        if (!box) {
          return { ok: false, reason: "no_input_box", selector, host: location.host };
        }
        if (!text.trim()) {
          return { ok: false, reason: "empty_text", host: location.host };
        }

        const ok = await adapter.prefill(text);

        tlog("S10-nonce", "-", { ok, reason: ok ? "inserted" : "prefill_failed" });

        return {
          ok,
          reason: ok ? "inserted" : "prefill_failed",
          host: location.host,
          textLength: text.length,
        };
      } catch (e) {
        tlog("S10-nonce", "-", { exception: e && e.message });
        return { ok: false, reason: "exception",
                 message: e && e.message ? e.message : String(e),
                 host: location.host };
      }
    }

    if (m && m.type === "bridge_final") {
      tlog("S9-final", m.call_id, { status: m.status, reason: m.reason || null });
      await adapter.prefill(
        "[tool-result call_id=" + m.call_id + "]\nstatus: " + m.status +
        (m.reason ? "\nreason: " + m.reason : "")
      );
      return;
    }

    if (m && m.type === "insert_skill") {
      try {
        const selector = inputSelector();
        const box = document.querySelector(selector);

        tlog("S10-skill", "-", { selector, box: describeBox(box) });

        if (!box) {
          return { ok: false, reason: "no_input_box", selector, host: location.host };
        }

        const text = typeof m.text === "string" ? m.text : "";
        if (!text.trim()) {
          return { ok: false, reason: "empty_skill_text", host: location.host };
        }

        const ok = await adapter.prefill(text);

        return {
          ok,
          reason: ok ? "inserted" : "prefill_failed",
          selector,
          box: describeBox(box),
          host: location.host,
          textLength: text.length,
        };
      } catch (e) {
        tlog("S10-skill", "-", { exception: e && e.message });
        return {
          ok: false,
          reason: "exception",
          message: e && e.message ? e.message : String(e),
          host: location.host,
        };
      }
    }
  });

  // [K-12] Диагностика потерь при уходе со страницы: кэш в page-JS
  // умирает вместе с ней. Best-effort: beforeunload не гарантирует
  // доставку sendMessage — это лог, не транзакция.
  window.addEventListener("beforeunload", () => {
    for (const [id, u] of undelivered) {
      try {
        browser.runtime.sendMessage({
          cmd: "trace",
          stage: "S10-lost-on-reload",
          trace: id,
          data: { kind: u.kind },
        }).catch(() => {});
      } catch (e) { /* расширение уже недоступно */ }
    }
  });

  (async function init() {
    const r = await browser.runtime.sendMessage({ cmd: "adapter_ready" });
    nonce = r && r.nonce;

    const hc = await adapter.healthcheck();
    console.log("[unlockbridge] healthcheck:", hc.ok ? "OK" : hc.problems.join("; "));

    // reload-replay: DOM на момент загрузки = история. Хороним только
    // содержательные (пустышку, наполняемую тем же узлом, ловит цикл).
    for (const m of adapter.extractAssistantMessages()) {
      if (m.text.trim().length >= STUB_MIN_LEN) markHandled(m);
    }

    const boxReady = await waitFor(
      () => document.querySelector(inputSelector()),
      15000
    );

    if (!boxReady) {
      console.log("[unlockbridge] поле ввода не найдено — адаптер устарел?", inputSelector());
      return;
    }

    if (!nonce) {
      console.log("[unlockbridge] background не ответил (adapter_ready)");
      return;
    }

    console.log("[unlockbridge] auto contract disabled — use popup button");
  })();
})();