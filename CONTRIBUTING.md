Contributing to UnlockBridge

Thanks for your interest! To keep the focus on security and quality — andto protect the maintainer's time from noise — strict rules apply. Theyfilter out 90% of noise before it reaches a human.
🚫 Auto-closed without response

    Bug reports without artifacts. "Doesn't work", "got an error" withoutlogs — closed. We don't guess. House rule: artifacts over fantasies.
    "Make a Chrome version" / "add X" without a use case. Featurerequests without a task description ("I need Y because Z") — closed.
    Questions answered in README/ARCHITECTURE/SECURITY. "How do Iinstall?" — closed with a link.
    Security arguments without a threat model. "What if a hacker..."— read SECURITY.md first (12 attack vectors, residual risks). If yourvector isn't covered there — welcome, that's valuable.
    Hate/offtopic/holy wars ("MCP?! Anthropic!") — README and LICENSEhold the legal position; repeat = block.

🐛 Bug report: required template

### Environment- Windows version:- Python: (`python --version` output)- Browser:- UnlockBridge: (popup version or git hash)### Steps(specific reproduction steps: "inserted contract, sent 'read README.md',model produced call-1 block...")### Expected(e.g.: result pre-filled in the chat input)### Actual(e.g.: silence, popup shows connected, log empty)### Artifacts (REQUIRED)1. host_debug.log tail (last 30 lines):   Get-Content mcpbridge\host_debug.log -Tail 302. Trace dump from background console (about:debugging → Inspect):   copy(JSON.stringify(await __dumpTrace(), null, 1))3. The [mcp-call] block text from the model (if any)### Security issuesDO NOT open public issues. See SECURITY.md → Reporting.

💡 Feature requests: how not to get closed

     Describe the task, not the solution. "I need X" beats "implement Y".
    We'll propose 2–3 implementation options with trade-offs.
     Check TODO.md — your feature may be queued or in "❌ Won't do"
    (yes, there are deliberate refusals — delete, auto-approve, CORS "*" —
    each discussed with a threat model).
     Cost awareness. Every feature passes security review (see mkdir:
    3 external reviewers, 12 findings). "Just add it" doesn't exist.

🧭 Philosophy (read before contributing)

     The model is an untrusted planner. Prompts are not security.
     The human is the final authority on writes. Anything weakening the
    gate is rejected regardless of implementation beauty.
     We are a lock, not a nanny. Quality of model-written code is the
    owner's responsibility.
     Artifacts over promises. Code without tests is a guess, not a patch.
    Your PRs follow the same rules: tests are mandatory.

🔀 PR rules

    One PR = one feature/fix. Explain why.
    Tests mandatory (pytest mcpbridge/tests — all green).
    Security-sensitive changes (gateway/policy/pathguard/store) —
    only via an issue with an agreed design BEFORE the PR.
    Style: code comments in Russian (project is bilingual; internal
    documentation is Russian).
    No new dependencies without discussion (currently: fastapi, uvicorn,
    sse-starlette, pyyaml, requests).

