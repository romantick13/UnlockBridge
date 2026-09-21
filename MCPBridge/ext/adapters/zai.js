"use strict";

// chat.z.ai — Svelte-форк Open WebUI (GLM-5.3-Flash).
// Селекторы подтверждены разведкой (Ctrl+S, 2026-09):
//   textarea#chat-input, button#send-message-button, .chat-assistant,
//   #messages-container, .thinking-chain-container
const SEL = {
  assistantMessages: ".chat-assistant",
  messageAnchor: "[id^='message-']",
  messagesContainer: "#messages-container",
  inputBox: "#chat-input",
  sendButton: "#send-message-button",
  streamingIndicator: null,        // уточним на живой (Stop-кнопка при генерации)
  excludeFromText: ".thinking-chain-container",
};

class ZaiAdapter extends SiteAdapter {
  get id() { return "zai"; }
  get name() { return "chat.z.ai (GLM)"; }

  isSupported(url) {
    return /^https:\/\/chat\.z\.ai(\/|$)/.test(url);
  }

  async healthcheck() {
    const problems = [];
    for (const [k, sel] of Object.entries(SEL)) {
      if (sel && !document.querySelector(sel)) {
        problems.push(`${k} not found: ${sel}`);
      }
    }
    return problems.length ? { ok: false, problems } : { ok: true };
  }

  // thinking-chain исключаем: это reasoning, не ответ; там могут быть
  // тексты, похожие на команды — strict-парсер должен видеть чистый ответ
  _cleanText(rootEl) {
    const clone = rootEl.cloneNode(true);
    clone.querySelectorAll(SEL.excludeFromText).forEach((n) => n.remove());
    return clone.textContent || "";
  }

  extractAssistantMessages() {
    return [...document.querySelectorAll(SEL.assistantMessages)]
      .map((el) => {
        const anchor = el.closest(SEL.messageAnchor);
        return { id: anchor ? anchor.id : null, text: this._cleanText(el), el };
      });
  }

  async waitForCompletion(timeoutMs = 30000) {
    const msgs = this.extractAssistantMessages();
    if (!msgs.length) return false;
    const last = msgs[msgs.length - 1];
    // stability по тексту ответа (thinking уже вычтен): GLM-5.3 с Deep Think
    // может думать долго — 2000мс тишины после последнего изменения текста
    return watchTextStable(last.el, 2000, timeoutMs);
  }

  _boxValue(box) {
    return box.tagName === "TEXTAREA" || box.tagName === "INPUT"
      ? box.value : box.textContent;
  }

  async prefill(text, opts = {}) {
    const box = document.querySelector(SEL.inputBox);
    if (!box) return false;
    if (opts.onlyIfEmpty && this._boxValue(box).trim()) return false;
    // textarea → .value + input-событие: React/Svelte-обвязка z.ai
    // реагирует именно на input, кнопку Send разблокирует
    box.value = text;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }
}

AdapterRegistry.register(new ZaiAdapter());