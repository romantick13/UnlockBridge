/**
 * parser.js — парсер блоков mcp-call + форматтер tool-result.
 * v1.5.3 [A2]: false-unterminated fix (Session 7, кейс bec37dd3, грабля №34).
 *   Модель упомянула "[mcp-call]" ВНУТРИ предложения («один блок [mcp-call]
 *   на сообщение...») → старый marker-детект давал unterminated → мост висел,
 *   а валидный закрытый блок в СЛЕДУЮЩЕМ сообщении не парсился никогда.
 *   Правила:
 *   1) block-start — только маркер В НАЧАЛЕ СТРОКИ (отступ допустим).
 *      Маркер в середине строки = обычный текст (kind: none).
 *   2) Полный закрытый блок парсится, даже если после него в хвосте есть
 *      ПОЛУОТКРЫТЫЙ маркер-подобный обрывок (цитата протокола) — это текст.
 *   STRICT-ядро НЕ ослаблено: ровно один ПОЛНЫЙ блок, валидный JSON,
 *   обязательные поля, args-объект; 2+ полных блока → invalid;
 *   настоящий текст после закрывающего тега → invalid.
 *   Канон формы: маркер на своей строке, JSON — одной строкой между ними.
 *   Два формата: [mcp-call] (markdown-safe) + ```mcp-call (мок/копипаст).
 */
"use strict";

const MCP_FENCE_RE = /```[ \t]*mcp-call[ \t]*\r?\n([\s\S]*?)\r?\n[ \t]*```/g;
const MCP_FENCE_MARKER_RE = /```[ \t]*mcp-call\b/;

const MCP_TAG_RE = /\[mcp-call\][ \t]*\r?\n([\s\S]*?)[ \t]*\[\/mcp-call\]/g;
const MCP_TAG_MARKER_RE = /\[mcp-call\]/;
const MCP_TAG_CLOSE_RE = /\[\/mcp-call\]/;

// [A2 v1.5.3] block-start: маркер ТОЛЬКО в начале строки (отступ допустим).
const MCP_TAG_START_RE = /(^|\r?\n)[ \t]*\[mcp-call\]/;
const MCP_FENCE_START_RE = /(^|\r?\n)[ \t]*```[ \t]*mcp-call\b/;

function parseMcpCall(text) {
  if (typeof text !== "string") return { kind: "none" };

  MCP_FENCE_RE.lastIndex = 0;
  const fences = [...text.matchAll(MCP_FENCE_RE)];
  MCP_TAG_RE.lastIndex = 0;
  const tags = [...text.matchAll(MCP_TAG_RE)];

  if (fences.length === 0 && tags.length === 0) {
    // [A2] маркер-подобный обрывок: unterminated только для block-start
    // (маркер в начале строки). Маркер в середине предложения — текст.
    const isMarker = MCP_FENCE_MARKER_RE.test(text) || MCP_TAG_MARKER_RE.test(text);
    if (!isMarker) return { kind: "none" };
    const isBlockStart =
      MCP_TAG_START_RE.test(text) || MCP_FENCE_START_RE.test(text);
    return isBlockStart ? { kind: "unterminated" } : { kind: "none" };
  }

  if (fences.length + tags.length > 1) {
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: "more than one mcp-call block — send exactly one" };
  }

  const m = tags.length === 1 ? tags[0] : fences[0];
  const body = m[1];
  const tail = text.slice(m.index + m[0].length).trim();

  if (tail) {
    // [A2] семантика хвоста:
    //  - полный второй блок в хвосте        → invalid (more than one)
    //  - block-start в начале строки хвоста → unterminated (пишется второй блок)
    //  - маркер ВНУТРИ строки текста хвоста → текст-мусор, блок парсим (№34)
    //  - обычный текст после закрытия       → invalid (strict)
    const hasFullSecond = (() => {
      MCP_TAG_RE.lastIndex = 0;
      MCP_FENCE_RE.lastIndex = 0;
      const full = MCP_TAG_RE.test(tail) || MCP_FENCE_RE.test(tail);
      MCP_TAG_RE.lastIndex = 0;
      MCP_FENCE_RE.lastIndex = 0;
      return full;
    })();
    if (hasFullSecond) {
      return { kind: "invalid", code: "INVALID_ARGUMENT",
               message: "more than one mcp-call block — send exactly one" };
    }
    const isWritingNext =
      MCP_TAG_START_RE.test(tail) || MCP_FENCE_START_RE.test(tail);
    if (isWritingNext) {
      return { kind: "unterminated" };
    }
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: "text after closing marker — nothing allowed after the block" };
  }

  let obj;
  try {
    obj = JSON.parse(body);
  } catch (e) {
    return { kind: "invalid", code: "INVALID_JSON",
             message: `mcp-call: malformed JSON: ${e.message}` };
  }
  const missing = ["nonce", "task_id", "call_id", "tool", "args"]
    .filter((k) => !(k in obj));
  if (missing.length) {
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: `mcp-call: missing fields: ${missing.join(", ")}` };
  }
  if (typeof obj.args !== "object" || obj.args === null
      || Array.isArray(obj.args)) {
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: "mcp-call: args must be an object" };
  }
  if (typeof obj.call_id !== "string" || !obj.call_id) {
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: "mcp-call: call_id must be a non-empty string" };
  }
  return { kind: "call", call: obj };
}

function formatToolResult({ call_id, status, meta = {}, data = "" }) {
  const lines = [`[tool-result call_id=${call_id}]`, `status: ${status}`];
  const metaLine = Object.entries(meta)
    .map(([k, v]) => `${k}: ${v}`).join(" · ");
  if (metaLine) lines.push(metaLine);
  return lines.concat(["<<<BEGIN DATA>>>", data, "<<<END DATA>>>"]).join("\n");
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { parseMcpCall, formatToolResult };
}