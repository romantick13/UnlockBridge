// node tests_js/test_parser.js
"use strict";

const { parseMcpCall, formatToolResult } = require("../ext/adapters/parser.js");

let n = 0;
function ok(cond, name) {
  if (!cond) {
    console.error("FAIL:", name);
    process.exit(1);
  }
  n++;
}

// 1) обычное сообщение — не команда
ok(parseMcpCall("just a normal answer").kind === "none", "no fence");

// 2) валидный fence-блок; текст ДО блока разрешён
const t1 =
  'Вот вызов:\n```mcp-call\n{"nonce":"ab12","task_id":"t","call_id":"c1",' +
  '"tool":"stat","args":{"ws":"p","path":"x"}}\n```';
const r1 = parseMcpCall(t1);
ok(r1.kind === "call" && r1.call.call_id === "c1", "valid fence call, prose before ok");

// 3) текст ПОСЛЕ закрытия → strict invalid
ok(parseMcpCall(t1 + "\nПояснение.").kind === "invalid", "fence trailing text = invalid");

// 4) второй закрытый блок → invalid
const r4 = parseMcpCall(
  t1 + '\n```mcp-call\n{"nonce":"x","task_id":"t","call_id":"c2","tool":"stat","args":{}}\n```'
);
ok(r4.kind === "invalid", "second fence = invalid");

// 5) незакрытый блок → unterminated
ok(
  parseMcpCall('```mcp-call\n{"nonce":"a"').kind === "unterminated",
  "unterminated while streaming"
);

// 6) закрытый блок + пишется следующий → unterminated
ok(
  parseMcpCall(t1 + "\n```mcp-call\n{").kind === "unterminated",
  "next fence writing = unterminated"
);

// 7-9) битые входы → invalid
ok(parseMcpCall("```mcp-call\n{broken\n```").kind === "invalid", "bad json");
ok(
  parseMcpCall('```mcp-call\n{"nonce":"a"}\n```').kind === "invalid",
  "missing fields"
);
ok(
  parseMcpCall(
    '```mcp-call\n{"nonce":"a","call_id":"c","tool":"t","args":[1]}\n```'
  ).kind === "invalid",
  "args not object"
);

// 10) формат tool-result
const tr = formatToolResult({
  call_id: "c1",
  status: "ok",
  meta: { tool: "read_file", path: "src/main.py" },
  data: "hello",
});
ok(
  tr.startsWith(
    "[tool-result call_id=c1]\nstatus: ok\n" +
    "tool: read_file · path: src/main.py\n" +
    "<<<BEGIN DATA>>>\nhello\n<<<END DATA>>>"
  ),
  "tool-result format"
);

// 11-15) bracket-формат
const tb =
  '[mcp-call]\n{"nonce":"n1","task_id":"t","call_id":"c9","tool":"stat",' +
  '"args":{"ws":"p","path":"x"}}\n[/mcp-call]';

const rb = parseMcpCall(tb);
ok(rb.kind === "call" && rb.call.call_id === "c9", "bracket: valid call");
ok(parseMcpCall("Вот вызов:\n" + tb).kind === "call", "bracket: prose before ok");
ok(parseMcpCall(tb + "\nхвост").kind === "invalid", "bracket: tail = invalid");
ok(
  parseMcpCall(tb + "\n[mcp-call]\n{}\n[/mcp-call]").kind === "invalid",
  "bracket: two blocks = invalid"
);
ok(
  parseMcpCall('[mcp-call]\n{"nonce":"n"').kind === "unterminated",
  "bracket: unterminated while streaming"
);

// 16-17) маркеры, приклеенные к тексту
const glued =
  'Проверяю №4 — ретрай.[mcp-call]\n{"nonce":"n","task_id":"t","call_id":"c","tool":"stat","args":{}}\n[/mcp-call]';

ok(parseMcpCall(glued).kind === "call", "glued left marker OK");
ok(
  parseMcpCall(glued.replace("[/mcp-call]", " [/mcp-call]")).kind === "call",
  "space before closing marker OK"
);

console.log(`parser strict: ${n} asserts OK`);