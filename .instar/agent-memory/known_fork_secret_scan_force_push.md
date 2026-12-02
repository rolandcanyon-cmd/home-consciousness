---
name: known-fork-secret-scan-force-push
description: Upstream Secret Scan workflow (new 11-22) fails on every fork daily-sync push because the rebase is a force-push; not a leaked secret
metadata:
  type: project
---

2026-11-22: upstream added .github/workflows/secret-scan.yml (#3619). On the fork, the daily rebase force-pushes main, so `github.event.before` is not an ancestor; lint-gitleaks-allowlist-exact.mjs crashes on `git diff before...head` ("Invalid symmetric difference"). The workflow fails closed BY DESIGN, then its last step falsely says "found something that looks like a live secret". CORRECTION 11-27: the "Scan the commits" step shows green but is VACUOUS on a force-push — gitleaks logs `fatal: Invalid revision range` then `no leaks found` having scanned nothing. Real verification = run gitleaks locally: `~/homebrew/bin/gitleaks git --config .gitleaks.toml --log-opts="$(git merge-base HEAD origin/main)..HEAD" .` in ~/instar-dev (11-27: 13 commits, no leaks). On a non-force (fast-forward) push the workflow passes (e.g. 11-26 second push). Reported upstream fb-a922006d-a94. Expect a "Run failed: Secret Scan" email every day after the sync.

**Why:** the message reads like a credential leak; don't alarm Adrian or start rotating keys.
**How to apply:** treat as known noise like [[known-instar-fork-standards-coverage-unfixable]]; Adrian said "Leave for now" 11-22; the sync skill step 10a reports it as expected unless the commit-scan step itself fails (precedent: 7 of 10 fork workflows disabled, see [[feedback-build-deploy]]).
