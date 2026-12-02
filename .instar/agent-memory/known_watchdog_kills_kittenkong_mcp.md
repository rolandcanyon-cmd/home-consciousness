---
name: known-watchdog-kills-kittenkong-mcp
description: Session watchdog SIGINTs the KittenKong MCP server ~3 min into every session as a "stuck command"; KittenKong tools vanish; fb-e7a7831e-59d
metadata:
  type: project
---
The instar session watchdog (stuck-command-judge) kills `node .../kittenkong/dist/mcp-server.js` about 3 minutes after a session starts, classifying it as processRole "user-command". 15 interventions logged by 2026-11-20 in .instar/watchdog-interventions.jsonl. After the kill, all mcp__kittenkong__* tools are gone for that session.

**Why:** watchdog doesn't recognise Claude Code's stdio MCP servers as long-lived by design. Reported upstream as fb-e7a7831e-59d (2026-11-20).

**How to apply:** a watchdog notice about the kittenkong mcp-server is a false positive, not a real hang — don't re-diagnose. If a session needs KittenKong (room walks, FunkyGibbon graph edits), expect the tools to disappear mid-session; a fresh session restores them. Related: [[project_goodies_v080_upgrade_done]].
