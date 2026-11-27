# Known False Signals

Monitoring readings that **look like a problem and are not**. Every entry here has cost a
full re-investigation at least once. Read this before reporting anything as an issue.

**How to use this file:** if your finding matches an entry below, it is NOT a finding — stay
silent. If you discover a NEW false signal, add it here rather than patching one job's
instructions, so the next diagnostic job inherits it too.

Last verified: 2026-08-02 (all five entries re-checked against live state on this date).

---

## 1. `GET /health` → `status: "degraded"` is a dead constant

`status` has read `degraded` continuously since 2026-07-13 because of an accepted SecretStore
dual-key (keychain-vs-file) divergence Adrian deliberately chose to leave as-is.

- **Do NOT branch on `status`.** It has been `degraded` for weeks and will stay that way.
- **Do NOT branch on the `degradations` count either.** It is not even stable — it read 26 on
  2026-07-31 and 18 on 2026-08-02, while reducing to **exactly 1 distinct string** both times.
  A count that moves still proves nothing.
- **Correct read:** reduce `degradationSummary` to its **distinct** entries, then drop any
  mentioning SecretStore / dualKeyRead / master key divergence. If nothing distinct remains,
  health is fine. A genuine 27th problem would otherwise be one line hidden among 26 identical ones.
- A server that does not respond at all, or genuinely low disk, is still a real finding.

## 2. `.instar/logs/server-launchd.log` has NO timestamps and spans weeks

The file is ~352MB and its lines carry no dates. A `tail`-based frequency count therefore
reads as *live* activity when it may be weeks stale.

- This made `dashboard-link-refresh` (37k skip + 34k retry lines) look like an active retry
  storm. `GET /jobs` showed `enabled: false`, `lastRun 2026-07-28` — fixed long ago.
- **Never date a claim from this log.** Corroborate against a timestamped source
  (`.instar/logs/activity-*.jsonl`) or a live API read before reporting frequency or recency.

## 3. A gated job with a past `nextScheduled` and a stale `lastRun` is NORMAL

When a job's `gate` exits 1 the job **skips** — and for most gated jobs exit 1 means
*"queue is empty, nothing to do"*, i.e. **healthy**. A skip does not advance `nextScheduled`
to the next cron slot; the scheduler retries the same slot on a doubling ladder.

Observed ladder (measured from `job_gate_skip` inter-arrival times, 2026-08-01):
`+70s, +310s, +910s, +1810s, +3610s, +7210s` — i.e. ~1m, 5m, 15m, 30m, 1h, 2h — then it
re-anchors to the next cron slot. (It does **not** continue to +4h.)

- So "nextScheduled is in the past" on a **gated** job is not a wedge.
- Any frozen-`nextScheduled` wedge detector **must exclude gated jobs**, or it false-positives
  on every healthy empty-queue skip.
- Gate exit 1 on its own proves nothing either way — it is the normal healthy path.

**Before calling any past-due `nextScheduled` a wedge, run these two checks (2026-08-03):**

1. **Look for recent `job_gate_skip` records for that slug** in `.instar/logs/activity-*.jsonl`.
   ⚠ The slug lives at **`.metadata.slug`, NOT top-level `.slug`** — a naive `.slug` read returns
   `null` for every gate-skip record and makes a healthy gated job look dead. On 2026-08-03
   `evolution-proposal-evaluate` and `evolution-proposal-implement` were both past-due and both
   provably alive via gate-skip records at 14:52/15:00/15:01Z.
2. **Compare against other jobs firing at the same minute.** A genuine silent miss is **per-job,
   not scheduler-wide.** When `imessage-fork-maintenance` (cron `30 7 * * *` = 14:30Z) silently
   did not run on 2026-08-03, the scheduler spawned `health-check` and `scheduler-health-notify`
   within 0.4s of that same 14:30:00 tick. **If siblings fired, stop investigating the scheduler
   and investigate the single job entry.** Last `scheduler_start` was 08:04:51Z, hours earlier —
   so it was not a restart race either.

A genuine silent miss looks like: `state.lastRun` frozen on the prior day, `state.nextScheduled`
frozen at the already-passed slot, `consecutiveFailures: 0`, **zero** activity-log records, and no
`job-<slug>-*` session in `GET /sessions?include=all`. Restarting the server clears it.

Side effect worth knowing: gate skips ride the retry ladder, so one skip generates ~6 job attempts
over ~112 min. Cheap (shell, no LLM) but it pollutes the retry-exhaustion telemetry that
`scheduler-health-notify` keys on.

## 4. `GET /jobs` top-level `lastRun` / `nextScheduled` are ALWAYS null

Verified 2026-08-02: **0 of 52** jobs populate the top-level fields; **34 of 52** populate
`state.lastRun` / `state.nextScheduled`.

- Read `job.state.lastRun` and `job.state.nextScheduled`, never `job.lastRun`.
- The naive top-level read makes every job look as if it has never run — i.e. total scheduler
  failure — and simultaneously defeats any wedge detector built on those fields.

## 5. Cron fires in LOCAL time; logs and the API report UTC

Schedules in job definitions are evaluated in machine-local time (currently PDT, UTC-7), while
`activity-*.jsonl` timestamps and every API `lastRun`/`nextScheduled` are UTC.

- **The real UTC slot is the cron hour + the local offset** (currently +7).
- Worked example verified 2026-08-02: `evolution-proposal-implement` has cron
  `0 1,7,13,19 * * *`; it last ran `02:00Z` (= 19:00 local) and is next due `08:00Z` (= 01:00 local).
- Comparing a cron hour directly against a UTC log time is the frame error behind repeated
  false "job wedged" / "job fired at the wrong time" diagnoses.

## 6. Editing a job's `.md` usually changes NOTHING — every file in `.instar/jobs/user/` is dead

Audited 2026-08-03: **all 20 `.md` files under `.instar/jobs/user/` never execute.** That is the
directory you would naturally edit to customise a job, and it is entirely inert.

Each of those files now opens with an inline `⛔ DEAD FILE` banner naming its real prompt source,
so the warning is visible in the editor at the moment of the edit (EVO-059). `tcc-permission-check.md`
was deleted — no such job exists anywhere.

A job's real prompt comes from one of three places. **These are ordered by precedence, not
alternatives — check 1 first and stop if it matches.**

1. **`.instar/jobs/schedule/<slug>.json` has `execute.type: "agentmd"`** → the body is
   `.instar/jobs/<origin>/<slug>.md`, where `origin` is a field *in that manifest*. It is
   `instar` for every agentmd job here, so the **`instar/` copy executes and the `user/` copy is
   a shadow.** ⚠ Those `instar/` files are regenerated from the shipped template on every
   update, so an edit there is reverted by the next daily deploy — put the repair in the deploy
   (see the `REPAIRED_MD` block in the `imessage-fork-maintenance` skill), not just in the file.
2. **The slug is in legacy `.instar/jobs.json`** (`execute.type: "prompt"`) → that `execute.value`
   string is the prompt **only if rule 1 did not already match**. The `.md` is documentation only.

   ⚠ **Rule 1 beats rule 2, and 13 slugs match both.** Measured 2026-08-03 by diffing
   `.instar/jobs.json` against live `GET /jobs`: **13 of 32** `jobs.json` entries declare
   `execute.type: "prompt"` while the loaded job runs `execute.type: "agentmd"` — their
   `execute.value` is dead code. They are `health-check`, `reflection-trigger`,
   `relationship-maintenance`, `insight-harvest`, `evolution-overdue-check`, `identity-review`,
   `evolution-proposal-evaluate`, `evolution-proposal-implement`, and all five `overseer-*`.
   All 13 have a `schedule/<slug>.json` declaring `agentmd`. Editing the `jobs.json` prompt for
   any of them changes nothing and raises no error.
3. **Neither** → the job does not exist at all (e.g. `user/tcc-permission-check.md`).

This cost real time twice: a health-check fix applied to `user/health-check.md` on 2026-08-02 had
**never once run**, and this file's own pointer had to be re-applied to `jobs.json` and
`jobs/instar/` after the first attempt silently did nothing.

**Verify, never assume:** after any job edit, read the loaded prompt back from
`GET /jobs` (`execute.value`, falling back to `body`) *after a restart* and confirm your text is
actually in it. Job definitions load at server start — there is no hot reload.

---

## 7. Every outbound channel here reads healthy while its WRITE is broken

The paths by which I surface something to Adrian are degraded, and each degrades *without
erroring at the point of use*. Reading the surface tells you nothing:

- **Attention queue — WRITE-DEAD.** `POST /attention` returns `503 {"error":"Telegram not
  configured"}`; the handler gates on Telegram before storage, and this agent runs
  whatsapp (logged out) + imessage. So **`GET /attention` returning 0 items means nothing can
  be *written*, not that nothing needed attention.** Every built-in guard that escalates this
  way — guard-posture tripwire, sentinel escalations, resume-queue give-ups, burn detection,
  duplicate reconciler, scope-accretion holds, machine-coherence, load-bearing gaps — is a
  silent no-op here. Filed `fb-bbe74c6b-96c`.
- **Feedback ring — 99% flood.** The store holds 1000 entries, which looks full and healthy;
  ~993 are the same `[DEGRADATION] SecretStore.dualKeyRead` report, leaving ~8 distinct titles.
  At ~814/day the ring recycles about daily, so anything real filed there is destroyed within
  ~24h. Filed `fb-af466c05-2b1`.
- **Tunnel — INTERMITTENT, not dead.** A `url` field is often populated even when the link is
  unreachable, and it genuinely does work in stretches. Do not tell Adrian remote links are
  impossible; **re-read `GET /tunnel` at the moment you need one.** Filed `fb-955877a3-429`.

**The rule:** when something needs Adrian, send iMessage — the only channel verified to work.
Never `POST /attention` and assume it landed. And if an escalation *write* fails, that failure
**outranks** whatever was being escalated; report the broken channel first, not as a footnote.

`guardian-pulse` runs `.claude/scripts/outbound-channel-check.py` every 8h to catch relapses
(write-probe and distinct-value checks only, deduped to once per channel per day). Do not
re-file the three `fb-*` reports above — they are the durable upstream record.

---

## 8. `{"result":"queued"}` with no session for MINUTES is normal — the job queue is SERIALIZED

`POST /jobs/<slug>/trigger` returns `{"result":"queued"}` and the job may not spawn for many
**minutes**. The queue drains one job at a time through `.instar/state/active-job.json`.
Measured 2026-08-03: a manual trigger at 15:03 sat behind `job-insight-harvest` and did not
drain until 15:09:37 — six minutes. This was briefly misread as reproducing the silent
slot-miss bug (§3). It was not.

**Machine load and session count are NOT the constraint.** During that wait, load was fine
(76% idle, 2 running sessions) — the queue was simply serialized. Do not cite load.

**How to wait correctly:** grep the slug in `.instar/logs/activity-*.jsonl`. Do *not* poll
`GET /sessions` for ~60s and call the absence a failure.

⚠ **Observability hole that makes this genuinely ambiguous:** a `job_triggered` record is
written at **drain** time, not at enqueue time, and **there is no enqueue event at all**. So a
job that was enqueued and then dropped is indistinguishable in the logs from a job that was
never enqueued. That gap is why the 14:30 scheduled miss in §3 is hard to attribute — the
evidence to tell the two apart does not exist. Say "cannot attribute", not "dropped".

---

## 9. A suppressed error channel manufactures a healthy signal

Three incidents, all the same defect: an error was routed to `/dev/null` or a suppressed
stderr, so a hard failure became a **false success** — strictly worse than the failure, because
the failure would have been noticed.

- **`reflection-trigger`** suppressed stderr on a `jq` filter that does not compile. Every run
  fed an Opus session an empty activity feed and reported healthy. Ran blind for weeks.
- **Filing EVO-062** POSTed `type: "process"`, which is not in the enum. The server returned
  **400 and created nothing**; the response was piped to `/dev/null`, so the job believed it
  had filed. Valid types: `capability`, `infrastructure`, `voice`, `workflow`, `philosophy`,
  `integration`, `performance`. A rejected enum value is the common cause.
- **`PATCH /evolution/...`** silently drops unknown fields and still returns `ok:true` — the
  same class, with the suppression built into the server rather than the caller.

**TELL:** any `curl` in a job script ending in `>/dev/null` or `2>/dev/null` **on a write call**.

**THE RULE: silence is not confirmation.** Let write responses print and check `ok`/`id` in
them. Note the second incident happened *inside the job that was harvesting the first one* —
knowing about this class does not protect you from it; only reading the response does.

---

## 10. The deploy-canary `-p "reply OK"` spawn often does NOT contain the literal word "OK"

The imessage-fork-maintenance verify step spawns `claude --dangerously-skip-permissions
--model haiku -p "reply OK"` in a scratch tmux session and greps the output for `OK`
(case-insensitive) as proof the build/OAuth-key path works. In practice the spawned
session frequently ignores the literal instruction and instead produces a full
identity-oriented greeting (e.g. "Ready. I'm Roland, your house consciousness agent...
What's the task?") — because this agent's CLAUDE.md + SessionStart hooks inject a large
block of identity/orientation context ahead of the `-p` prompt, and the model prioritizes
orienting over a terse literal reply. None of that greeting text contains the substring
"OK", so the grep fails even though the spawn genuinely succeeded (exit 0, correct
`CLAUDE_CODE_OAUTH_TOKEN` env var consumed, coherent on-brand response).

**TELL:** `/tmp/canary.txt` has real, coherent, on-topic text and the process exited 0,
but `grep -qi "OK"` still reports FAIL.

**THE RULE:** treat a canary "failure" as real only if the output is EMPTY, an error
message, or an auth/key failure — not merely because it lacks the literal word "OK". A
substantive on-brand response is itself the proof the session spawn + key routing works;
the literal-string check is a heuristic that this agent's own verbose hooks defeat.

---

## 11. `GET /health` LLM reliability raw error counts (e.g. `UnjustifiedStopGate: 169/169`) are historical totals, not current rates

The `/health` response's `llmReliability` section shows raw lifetime error/call counts *without a
time window*. A gate showing `errors: 169, realCalls: 169, errorRate: 1` looks like a
catastrophic 100% failure **today**, but those may be historical counters from a transient
outage **weeks ago** that has long since healed.

Verified by incident: UnjustifiedStopGate showed `169/169` on 2026-07-31 (100% failure),
recovered by 2026-08-02 (4% over 24h), but `/health` still showed the raw `169` count weeks
later (on 2026-10-05 health checks). The health endpoint does not reset lifetime counters.

- **Do NOT treat a raw count as a current rate.**
- **The only authoritative current rate is `GET /metrics/features?feature=<name>`** (windowed:
  24h, 6h, 1h).
- `/health` is useful for checking whether a gate exists and has *any* activity; it is not
  useful for diagnosing its current health.

---

## Three general rules that produced most of the above

- **An API read is implicitly "now".** Do not compare a live API read against pre-restart log
  lines; check the most recent `scheduler_start` first, or the mismatch is an artifact.
- **A constant is not a signal.** Before reporting a field, ask whether it has *ever* held a
  different value. If it cannot vary, it cannot be evidence.
- **An absent error is not a passing result.** Distinguish "the check ran and found nothing"
  from "the check could not report". Absence of a complaint is only evidence if the complaint
  channel is known to work (§7, §9).

## 6. `df -h` shows 98% on CoreSimulator / VidyoConnect volumes is not disk pressure (verified 2026-11-07)

`df -h` lists several small mounts at 98% capacity: `/Library/Developer/CoreSimulator/Volumes/iOS_*`,
`/Library/Developer/CoreSimulator/Cryptex/Images/...`, `/Volumes/VidyoConnect Installer`.

- They are read-only, sealed disk images (`mount` shows `sealed, read-only` / `read-only`). Full by design.
- The real data volume (`/`, `/System/Volumes/Data`) is the one to judge: at last check it was 87% used with ~120Gi free.
- Time Machine local snapshot mounts show the same capacity as the data volume and are not extra space.
- Only the data volume dropping to low free space is a real disk finding.

## 7b. `df -h` shows 100% on `/dev` is devfs, not disk pressure (verified 2026-11-10)

`/dev` is a devfs mount. It reports 100% capacity with 0 bytes available by design, because it
holds device nodes, not data. Judge only the data volume (`/`), which was 12% used with 103Gi free
on 2026-11-10. The `/dev` line is never a disk finding.

## 12. `df -h` prints `getattrlist failed ... AppTranslocation: Permission denied` on stderr (verified 2026-11-16)

A `df` run can emit this warning for `/private/var/folders/.../AppTranslocation/...` (a
quarantined app launched from a translocated path, e.g. VidyoConnect). It is a sandboxing
artifact of `df` walking a path it cannot stat, not a disk or server problem. Its `/`,
`/System/Volumes/Data` and Time Machine lines are the only ones to read. On 2026-11-16 the data
volume was 13% used on `/` with 93Gi free, so there was no disk finding.

## 13. A `Shell cwd was reset to ...` line in `/health` degradationSummary is a harness notice, not a degradation (verified 2026-11-20)

After the SecretStore divergence is dropped, `GET /health` → `degradationSummary` can still show one
distinct entry reading `Shell cwd was reset to /Users/rolandcanyon/.instar/agents/Roland`. That is the
shell harness reporting that the working directory was reset between commands. It is informational:
no service is failing and nothing needs Adrian. On 2026-11-20 the server answered `/health` with 200,
the only other distinct entry was the accepted SecretStore divergence, and `/` was 15% used with 77Gi free.

- Drop it when reducing `degradationSummary` to distinct entries, alongside the SecretStore entries.
- Only a real service degradation (a named subsystem failing, a repeated error) is a finding.

## 14. `df -h` shows `/Library/Developer/CoreSimulator/...` volumes at 98% — sealed read-only simulator images (verified 2026-11-21)

The `df -h` lines for `/Library/Developer/CoreSimulator/Volumes/iOS_*` and `.../Cryptex/Images/bundle/SimRuntimeBundle-*` read 98% used with well under 1Gi free. These are iOS simulator runtime images mounted by Xcode. `mount` shows them as `sealed` or `read-only`, so they are full by construction and cannot be cleaned up or grown. They are not a disk finding. Judge disk health from `/` and `/System/Volumes/Data` only. On 2026-11-21 `/` was 16% used with 71Gi free and the Data volume had 71Gi free.

## 15. `GET /health` → `degradationSummary` "Recovery keypress sent ... Auto-resent Enter after detecting stuck input" is a self-recovered notice (verified 2026-11-22)

After the SecretStore divergence is dropped, `degradationSummary` can carry one distinct entry reading "Recovery keypress sent; outcome reported by the verification pass that follows. Using Auto-resent Enter after detecting stuck input in the meantime — everything else is working fine."

- It describes an automatic nudge the stuck-input watchdog already sent to a session. It is not a failing service and needs no action from Adrian.
- The matching records in `.instar/stuck-input-events.jsonl` are `ghost-text-skip` outcomes (skipped, not failed). The latest one on 2026-11-21 was 19:23Z, about 20 hours before the 2026-11-22 check.
- Drop it when reducing `degradationSummary` to distinct entries, as with §13. Re-open only if the watchdog is seen failing to unstick a live session, e.g. a recovery attempt with `outcome: failed` or a session still frozen after a nudge.

## 16. `df -h` shows a small `/Volumes/<App> Local Preview` volume near full — a read-only app disk image (verified 2026-11-25)

`/Volumes/ruPro 0.2.0 Local Preview` read 79% used with ~174Mi free. `mount` shows it as `read-only, nodev, nosuid` (a mounted app installer/preview image, not a writable data volume). It is full by construction and cannot be cleaned up by the agent. Judge disk health from `/` and `/System/Volumes/Data` only. On 2026-11-25 `/` had 50Gi free and the Data volume had 50Gi available.

## 17. `GET /health` → `degradationSummary` "Message still unsubmitted — NOT recovered by the in-process verifier" can be dim ghost text (verified 2026-11-27)

A distinct `degradationSummary` entry reading "Message still unsubmitted — NOT recovered by the in-process verifier. Using Persistent StuckInputSentinel continues recovery..." can fire while the session's input box is actually empty. Claude Code draws its grey autocomplete suggestion in the prompt box, and the stuck-input watchdog correctly logs it as `ghost-text-skip` (outcome `skipped`, not `failed`).

- Tell real text from ghost text with `tmux capture-pane -p -e -t <session>`. Ghost text is wrapped in SGR dim (`ESC[2m`). Real typed text is not dimmed.
- On 2026-11-27 the iMessage session `Roland-im-b93de418` showed "turn off secret scan on the fork" with `ESC[2m`, so it was a suggestion and not an unsent message. The session had already answered that request.
- Re-open only if the input text is NOT dimmed, the matching `.instar/stuck-input-events.jsonl` rows show `outcome: failed`, or the session stays frozen after a nudge.
