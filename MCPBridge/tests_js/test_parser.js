// node tests_js/test_parser.js   — или вставить в консоль Firefox
"use strict";
const { parseMcpCall, formatToolResult } = require("../ext/adapters/parser.js");
let n = 0;
function ok(cond, name) { if (!cond) { console.error("FAIL:", name); process.exit(1); } n++; }

ok(parseMcpCall("just a normal answer").kind === "none", "no fence");
const t1 = '```mcp-call\n{"nonce":"ab12","task_id":"t","call_id":"c1","tool":"stat","args":{"ws":"p","path":"x"}}\n```\nПояснение после.';
const r1 = parseMcpCall(t1);
ok(r1.kind === "call" && r1.call.call_id === "c1", "valid call");
ok(r1.warnings.length === 1, "trailing text = warning");
const r2 = parseMcpCall(t1 + '\n```mcp-call\n{"nonce":"x"}\n```');
ok(r2.kind === "call" && r2.call.call_id === "c1" && r2.warnings.length === 2, "second fence ignored");
ok(parseMcpCall("```mcp-call\n{broken\n```").kind === "invalid", "bad json");
ok(parseMcpCall('```mcp-call\n{"nonce":"a"}\n```').kind === "invalid", "missing fields");
ok(parseMcpCall('```mcp-call\n{"nonce":"a","call_id":"c","tool":"t","args":[1]}\n```').kind === "invalid", "args not object");
const tr = formatToolResult({ call_id: "c1", status: "ok",
  meta: { tool: "read_file", path: "src/main.py" }, data: "hello" });
ok(tr.startsWith("[tool-result call_id=c1]\nstatus: ok\ntool: read_file · path: src/main.py\n<<<BEGIN DATA>>>\nhello\n<<<END DATA>>>"), "tool-result format");
console.log(`parser: ${n} asserts OK`);