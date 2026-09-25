/** base.js — SiteAdapter: контракт интеграции с чат-сайтом.
 * Адаптер НЕ знает протокол; НИКОГДА не отправляет — только prefill(). */
"use strict";

class SiteAdapter {
  get id() { throw new Error("abstract"); }
  get name() { throw new Error("abstract"); }
  isSupported(/* url */) { throw new Error("abstract"); }
  /** { ok:true } | { ok:false, problems:["..."] } — никогда не бросает */
  async healthcheck() { throw new Error("abstract"); }
  /** Завершённые ассистентские сообщения, сверху вниз → [{ text, el }] */
  extractAssistantMessages() { throw new Error("abstract"); }
  /** true, когда стриминг закончился; false по timeout/если ещё идёт */
  async waitForCompletion(timeoutMs = 25000) { throw new Error("abstract"); }
  /** Вставить текст в поле ввода, НЕ отправлять. true при успехе. */
  async prefill(text, opts = {}) { throw new Error("abstract"); }
}

/** Стабилизация текста: значение getText(el) не менялось quietMs = готово.
 * v1.4.2 [FIX-DEEPTHINK]: getText — экстрактор, по которому меряется
 * стабильность. Дефолт — raw textContent. Сайты с reasoning-панелями
 * (z.ai thinking-chain) ОБЯЗАНЫ передавать cleaned-экстрактор: raw
 * мутирует во время Deep Think, и ожидание тишины становится вечным.
 * MutationObserver слушает el целиком (дёшево), но смена засчитывается
 * только если изменился getText(). */
function watchTextStable(el, quietMs = 2000, timeoutMs = 25000, getText = null) {
  return new Promise((resolve) => {
    const read = typeof getText === "function" ? getText : (n) => n.textContent;
    let last = read(el), lastChange = Date.now();
    const t0 = lastChange;
    function done(res) { obs.disconnect(); clearInterval(tick); resolve(res); }
    const obs = new MutationObserver(() => {
      const now = Date.now();
      const cur = read(el);
      if (cur !== last) { last = cur; lastChange = now; }
      if (now - lastChange >= quietMs) done(true);
      if (now - t0 > timeoutMs) done(false);
    });
    obs.observe(el, { childList: true, characterData: true, subtree: true });
    const tick = setInterval(() => {
      const now = Date.now();
      const cur = read(el);
      if (cur !== last) { last = cur; lastChange = now; }
      if (now - lastChange >= quietMs) done(true);
      else if (now - t0 > timeoutMs) done(false);
    }, 200);
  });
}

const AdapterRegistry = {
  adapters: [],
  register(a) { this.adapters.push(a); },
  forUrl(url) { return this.adapters.find((a) => a.isSupported(url)) || null; },
};