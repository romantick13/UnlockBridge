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

// === [A2] ГРАБЛЯ №34: маркер в середине текста — НЕ блок (bec37dd3, Session 7) ===

// 18) живой repro: подтверждение контракта с маркером в начале предложения
const becPhrase =
  "Принято. Правила держу в голове: один блок [mcp-call] на сообщение, три строки, " +
  "JSON одной строкой, call_id = call-N с инкрементом, nonce 25b6aea6112e89ee. " +
  "Результаты — только из [tool-result call_id=...] в вашем следующем сообщении. " +
  "Задачи пока не прозвучало. Что делаем?";
ok(parseMcpCall(becPhrase).kind === "none", "A2: marker mid-sentence → none, not unterminated");

// 19) валидный закрытый блок следующим сообщением — парсится (0279fd3b-кейс)
const validAfter =
  '[mcp-call]\n{"nonce":"n","task_id":"t","call_id":"call-1","tool":"list_dir","args":{"ws":"project","path":"."}}\n[/mcp-call]';
const rAfter = parseMcpCall(validAfter);
ok(rAfter.kind === "call" && rAfter.call.tool === "list_dir", "A2: valid block parses");

// 20) блок + текст с маркером после → invalid (strict: текст после закрытия),
//     НО не unterminated-вечность — диагностика доходит до модели
const blockThenQuote = validAfter + "\n\nНапоминание: один блок [mcp-call] на сообщение.";
const rQuote = parseMcpCall(blockThenQuote);
ok(rQuote.kind === "invalid" && /text after closing/.test(rQuote.message),
  "A2: block + text tail (even with marker) → invalid, not unterminated");

// 20b) ГЛАВНЫЙ фикс №34: сообщение-цитата протокола БЕЗ вызова → none
//      (не unterminated-вечность)
const quoteOnly = "Правила: один блок [mcp-call] на сообщение, три строки. " +
  "Результаты — из [tool-result call_id=...]. Жду задачу.";
ok(parseMcpCall(quoteOnly).kind === "none", "A2 core: protocol quote without block → none");

// 21) STRICT жив: два ПОЛНЫХ блока — invalid
const twoBlocks = validAfter + "\n" + validAfter.replace("call-1", "call-2");
ok(parseMcpCall(twoBlocks).kind === "invalid", "A2 STRICT: 2 full blocks → invalid");

// 22) настоящий unterminated жив: block-start на отдельной строке
ok(
  parseMcpCall('Думаю:\n[mcp-call]\n{"nonce":"n"').kind === "unterminated",
  "A2: real block-start without close → unterminated"
);

// 23) block-start с отступом — тоже unterminated
ok(
  parseMcpCall('текст\n  [mcp-call]\n{"n"').kind === "unterminated",
  "A2: indented block-start → unterminated"
);

console.log(`parser strict: ${n} asserts OK`);