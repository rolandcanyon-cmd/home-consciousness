---
name: project-job-cull-2026-11-14
description: Adrian approved turning off 6 jobs on 11-14; deploy skill re-asserts them off; only 8 jobs remain enabled
metadata:
  node_type: memory
  type: project
  originSessionId: 809a9de5-7e0c-4f26-a90c-12228541d5fb
  modified: 2026-11-14T16:08:25.907Z
---

2026-11-14: Adrian asked "do we need these scheduled jobs?", then said "Yes. And review all the other jobs".
Turned off: feedback-factory-{action-list,execute,triage}, script-job-supervisor, work-board-graduation (in jobs/schedule/*.json) and attribution-review (in .instar/jobs.json).
**Why:** these are dev-agent and unused-feature jobs. They were only being shed as quota retries.
**How to apply:** imessage-fork-maintenance SKILL step 7 now re-disables them after the boot regeneration. Don't re-enable without asking.
Still enabled (8): git-sync, morning-weather-report, imessage-fork-maintenance, storm-watch, templates-drift-verifier, failure-callout-investigator, health-check, promise-review. 55 others have been off since ~08-04 (reason not found).
Also found: the health-check session self-looped via ScheduleWakeup from 11-10 to 11-14 and blocked scheduled runs. I killed it. Watch whether it recurs.
Wine cabinet: Adrian said yes on 11-14 and wants the temps added to the morning weather report. The blocker is that wine-cabinet-monitor.py/ecobee-api.py have NEVER had creds (.instar/state/ecobee-* missing), so the job never worked. Sent a Secret Drop on LAN (tunnel exhausted), token 50c9c457… (fields: email, password). Next: find a way to read the sensors with that login (the ecobee public API also needs a developer key), then re-enable the job in jobs.json and add the cabinet line to the morning-weather skill.

Update 09:00 11-14: ecobee login works. The script is .claude/scripts/ecobee-web/ecobee-sensors.mjs, with a persistent profile at .instar/state/ecobee-browser. The email code went in OK, but the next screen is a ToS-acceptance prompt, and I asked Adrian before accepting. The account's email is rolandcanyon@icloud.com, and this Mac can't read it (Mail has no accounts). I offered an iCloud app-specific password → IMAP. The cleaners sometimes switch the Wine Guardian thermostat off on Wednesday mornings, which is why the >65°F alert exists. The morning-weather skill and wine-cabinet-monitor.py are already wired to the new script (untested). The job is still disabled in jobs.json.
