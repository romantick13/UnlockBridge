/**
 * parser.js — парсер блоков mcp-call + форматтер tool-result.
 * v1.3.2: два формата блока:
 *   1) КАНОНИЧЕСКИЙ для чатов: [mcp-call] \n JSON \n [/mcp-call]
 *      — скобки выживают при markdown-рендере и копировании
 *   2) legacy: ```mcp-call \n JSON \n ``` — для страниц без рендера (мок)
 * STRICT (общий): ровно один блок; до блока можно текст; после — нельзя.
 * Незакрытый блок (стриминг) → "unterminated" — ждать, не ошибка.
 */
"use strict";

const MCP_FENCE_RE = /```[ \t]*mcp-call[ \t]*\r?\n([\s\S]*?)\r?\n[ \t]*```/g;
const MCP_FENCE_MARKER_RE = /```[ \t]*mcp-call\b/;

const MCP_TAG_RE = /\[mcp-call\][ \t]*\r?\n([\s\S]*?)[ \t]*\[\/mcp-call\]/g;
const MCP_TAG_MARKER_RE = /\[mcp-call\]/;
const MCP_TAG_CLOSE_RE = /\[\/mcp-call\]/;

function parseMcpCall(text) {
  if (typeof text !== "string") return { kind: "none" };

  MCP_FENCE_RE.lastIndex = 0;
  const fences = [...text.matchAll(MCP_FENCE_RE)];
  MCP_TAG_RE.lastIndex = 0;
  const tags = [...text.matchAll(MCP_TAG_RE)];

  if (fences.length === 0 && tags.length === 0) {
    const marker = MCP_FENCE_MARKER_RE.test(text) || MCP_TAG_MARKER_RE.test(text);
    return marker ? { kind: "unterminated" } : { kind: "none" };
  }
  if (fences.length + tags.length > 1) {
    return { kind: "invalid", code: "INVALID_ARGUMENT",
             message: "more than one mcp-call block — send exactly one" };
  }

  const m = tags.length === 1 ? tags[0] : fences[0];
  const body = m[1];
  const tail = text.slice(m.index + m[0].length).trim();

  if (tail) {
    // пишется следующий блок → дождаться конца сообщения
    if (tail.includes("```") || MCP_TAG_MARKER_RE.test(tail)
        || MCP_TAG_CLOSE_RE.test(tail)) {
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