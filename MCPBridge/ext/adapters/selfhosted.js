"use strict";

// ⚠️ UNVERIFIED: best-effort под Open WebUI. Healthcheck честно скажет,
// если DOM другой — пришли Ctrl+S страницы чата, поставим точные селекторы.
const SEL = {
  assistantMessages: ".chat-assistant",
  inputBox: "#chat-input",
  sendButton: "#send-message-button",   // ТОЛЬКО healthcheck, не жмём
  streamingIndicator: null,             // Stop-кнопка, если найдём
};

class SelfHostedAdapter extends SiteAdapter {
  get id() { return "selfhosted"; }
  get name() { return "Self-hosted chat UI"; }
  isSupported(url) {
    return /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?\//.test(url);
  }
  async healthcheck() {
    const problems = Object.entries(SEL)
      .filter(([, s]) => s && !document.querySelector(s))
      .map(([k, s]) => `${k} not found: ${s}`);
    if (!SEL.assistantMessages) problems.push("selectors not configured");
    return problems.length ? { ok: false, problems } : { ok: true };
  }
  extractAssistantMessages() {
    return [...document.querySelectorAll(SEL.assistantMessages)]
      .map((el) => ({ text: el.textContent, el }));
  }
  async waitForCompletion(timeoutMs = 25000) {
    const msgs = this.extractAssistantMessages();
    if (!msgs.length) return false;
    if (SEL.streamingIndicator && document.querySelector(SEL.streamingIndicator)) {
      return false;                       // ещё генерит
    }
    return watchTextStable(msgs[msgs.length - 1].el, 2000, timeoutMs);
  }
  _boxValue(box) {
    return box.tagName === "TEXTAREA" || box.tagName === "INPUT"
      ? box.value : box.textContent;
  }
  async prefill(text, opts = {}) {
    const box = document.querySelector(SEL.inputBox);
    if (!box) return false;
    if (opts.onlyIfEmpty && this._boxValue(box).trim()) return false;
    if (box.tagName === "TEXTAREA" || box.tagName === "INPUT") {
      box.value = text;
      box.dispatchEvent(new Event("input", { bubbles: true }));
    } else {
      box.focus();
      document.execCommand("insertText", false, text);
    }
    return true;
  }
}

AdapterRegistry.register(new SelfHostedAdapter());