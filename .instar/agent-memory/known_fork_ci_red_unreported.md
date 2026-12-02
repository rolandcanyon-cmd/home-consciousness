---
name: known-fork-ci-red-unreported
description: "Fork CI failed every day Nov 14-21 2026 unreported — daily sync's 15-min CI wait always times out (CI takes ~50 min); fixed by step 10a + re-placing two upgrade fragments"
metadata:
  node_type: memory
  type: project
  originSessionId: 09ca0e8a-a8c0-4609-9f15-8a1f593aeaff
  modified: 2026-11-21T18:10:53.623Z
---

2026-11-21: Adrian found from GitHub "Run failed" emails (in the iCloud inbox) that fork CI had been red daily. Every sync message said "still running".

- Real cause of the persistent unit failure: commit "docs(upgrades): move the two fragments to upgrades/next/" had, after a rebase, turned into ADDING `upgrades/docs-coverage-issue-body-truncation.md` + `upgrades/migration-consumer-lockstep-orphaned-diff-base.md` at the top level, which fails upgrade-guide-check's semver filename test. Fixed by fixup+autosquash into that commit (now eb13feb73), force-pushed b77214f8d. See [[known-instar-upgrades-next-convention]].
- One-offs that passed locally (flakes): console-chats-page "card source message navigation" (11-18/19), secret-drop-self-mint-hardening integration (11-21).
- Standards Enforcement Coverage stays red by design: [[known-instar-fork-standards-coverage-unfixable]].
- Reporting gap fixed: imessage-fork-maintenance SKILL step 10a now reports the PREVIOUS day's completed CI run, naming failing tests via the check-run annotations API.

**Why:** a 15-min wait against a ~50-min CI means "timeout" every day, which reads as benign forever.
**How to apply:** "CI still running" repeated daily is a missing signal, not good news. Check the final result.
