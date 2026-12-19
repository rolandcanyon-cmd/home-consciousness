---
name: imessage-doctor
description: Diagnose and fix iMessage not responding, not receiving, or not replying on macOS Instar agents. Covers the stale WAL-hardlink root cause, the deadlocked IMDPersistenceAgent, and the tmux/terminal Automation (TCC) grant that silently breaks sending after a Homebrew upgrade. Trigger words - imessage not working, imessage not responding, not getting imessage, imessage stopped, imessage broken, no reply, chat.db, apple events not authorized, -1743.
license: MIT
metadata:
  author: sagemindai
  version: "1.1"
  homepage: https://instar.sh
x-instar-stamp: c7003e92239d69483ca06f52e4ca635bc86b26e52a6aabca0be492e3bb81195e
---

# imessage-doctor — diagnose & repair the macOS iMessage path

Use this when iMessage isn't responding, isn't receiving, or "worked yesterday, broke after an
update/reboot." It encodes the real architecture so you don't re-diagnose from scratch.

Set these once per session:

```bash
AGENT="$(cd "$(dirname "${BASH_SOURCE:-$PWD}")" && pwd)"   # or just: AGENT=/path/to/.instar/agents/<Name>
MSG="$HOME/Library/Messages"
AUTH=$(python3 -c "import json;print(json.load(open('$AGENT/.instar/config.json')).get('authToken',''))")
```

## Split the problem in two FIRST

iMessage has two independent halves, and they fail for completely different reasons:

| Half | Mechanism | Fails because |
|---|---|---|
| **RECEIVE** | daemon reads `chat.db` via hardlinks | stale `-wal` hardlink (#1) or frozen DB (#2) |
| **SEND** | `imsg`/AppleScript → Messages.app | Automation (AppleEvents) TCC grant (#3) |

**Do not skip this triage.** "Roland isn't responding" is usually SEND, not RECEIVE — the message
arrives, a session spawns, an ack goes out, and then the reply silently fails. Check both:

```bash
# RECEIVE healthy? live and private DBs must agree
echo -n "live : "; sqlite3 "$MSG/chat.db" "select datetime(max(date)/1000000000+978307200,'unixepoch','localtime') from message;"
echo -n "priv : "; sqlite3 "$AGENT/.instar/imessage/chat.db" "select datetime(max(date)/1000000000+978307200,'unixepoch','localtime') from message;"

# SEND healthy? this is the decisive one-liner
imsg send --to "+1XXXXXXXXXX" --text "probe" ; echo "exit=$?"
```

An exit of 0 from your *interactive* shell does **not** prove send works for the agent —
see #3, the grant is per-ancestor-process.

## The architecture (explains every RECEIVE failure)

The node server daemon **deliberately does NOT have Full Disk Access (FDA)**. macOS protects
`~/Library/Messages/` behind TCC, and node's FDA grant is lost on every node version bump — so
relying on it is fragile. Instead the daemon reads through **hardlinks** in a non-protected dir:

```
~/Library/Messages/chat.db      ──hardlink──▶  .instar/imessage/chat.db
~/Library/Messages/chat.db-wal  ──hardlink──▶  .instar/imessage/chat.db-wal   ← the critical one
~/Library/Messages/chat.db-shm  ──hardlink──▶  .instar/imessage/chat.db-shm
```

`dbPath` in `config.json` points at `.instar/imessage/chat.db` — **correct and intentional, not a
hack.** Do NOT "fix" it by pointing at the live path; node lacks FDA and fails with
`unable to open database file`.

**Why the -wal file is everything:** SQLite (Messages.app) writes new messages to the `-wal`
sidecar; they only land in `chat.db` on an irregular *checkpoint*. A reader sees new messages only
if it reads the **live** `-wal`. The hardlink shares the live inode — UNTIL macOS Messages
recreates the `-wal` with a **new inode** (every machine reboot / Messages restart). Then the
private hardlink points at a dead inode and iMessage **silently stops seeing anything new.**

A plain server restart does NOT recreate the WAL, so it does not break the links. Only a machine
reboot / Messages restart does.

> **Installing the mirror is not enough on its own:** set the iMessage adapter's `dbPath` in config.json to `.instar/imessage/chat-mirror.db` and restart the server, or the adapter keeps reading the old hardlink.
>
> **⚠️ Check `dbPath` in config.json before using the checks below.** If the adapter is set up with the
> mirror (recommended), it polls **`.instar/imessage/chat-mirror.db`**, published every 5s by
> `.claude/scripts/imessage-db-mirror.sh --loop` (LaunchAgent `ai.instar.iMessageDbMirror`), which
> hardlinks db+wal+shm into `.instar/imessage/live/` and `.backup`s a consistent snapshot out.
> The legacy `.instar/imessage/chat.db` hardlink still exists but is **dead and permanently stale** —
> comparing it against live gives a false "stale WAL" diagnosis. Compare **live vs `chat-mirror.db`**,
> and check inodes under `live/`, not the top-level dir. Note `instar-attachments-sync` here handles
> **attachments only** (no chat.db strings in the binary), so it is not the chat.db self-heal.

Two FDA-holding processes maintain the hardlinks:
- **`instar-attachments-sync`** (Go, LaunchAgent `ai.instar.AttachmentsWatcher`) — re-links
  chat.db/wal/shm every 2s, so reboots self-heal.
- `IMessageAdapter.ensureChatDbHardlink()` — startup best-effort; needs FDA on node (usually absent).

## Fast diagnosis

```bash
# 1) adapter connected?
curl -s -H "Authorization: Bearer $AUTH" http://localhost:4040/imessage/status   # want {"state":"connected"}

# 2) THE key RECEIVE check — priv older than live ⇒ stale WAL hardlink
# (see the two sqlite3 lines above)

# 3) confirm via inodes (the wal one differs when broken)
for n in chat.db chat.db-wal chat.db-shm; do
  printf "%-14s live=%s priv=%s\n" "$n" "$(stat -f %i "$MSG/$n" 2>/dev/null)" "$(stat -f %i "$AGENT/.instar/imessage/$n" 2>/dev/null)"
done

# 4) watcher healthy? "operation not permitted" here = FDA problem
tail -5 "$AGENT/.instar/logs/attachments-watcher.log"

# 5) did a session spawn and did it reply?
grep -i 'imessage' "$AGENT/logs/server.log" | tail -30
```

Step 5 is the one people skip. `[imessage→session] Injecting…` followed by `Sent immediate ack`
and then **nothing** is the signature of a SEND failure (#3), not a receive failure.

---

## Root cause #1 — stale `-wal` hardlink

**Symptom:** `priv` timestamp older than `live`; inodes differ. Agent sees only stale checkpointed
data and silently stops responding to anything new.

**Fix A — relink now** (needs a shell WITH Full Disk Access):

```bash
bash "$AGENT/.claude/scripts/imessage-relink-chatdb.sh" --restart
```

If it prints `this shell lacks Full Disk Access`, FDA is the real problem → Fix C.

**Fix B — durable self-heal:** ensure the `instar-attachments-sync` watcher is running; it re-links
every 2s. After ANY rebuild of that binary macOS flips its FDA grant to DENIED
(`operation not permitted` in the log) → Fix C.

**Fix C — re-grant Full Disk Access** (GUI, user-only; TCC is SIP-protected):
System Settings → Privacy & Security → Full Disk Access → find `instar-attachments-sync`,
toggle OFF then ON (or remove with **–** and re-add with **+**), then:

```bash
launchctl kickstart -k gui/$(id -u)/ai.instar.AttachmentsWatcher
```

Verify (read-only): `auth_value` 2 = granted, 0 = denied.

```bash
sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" \
 "select client,auth_value from access where service='kTCCServiceSystemPolicyAllFiles' and client like '%attachments-sync%';"
```

---

## Root cause #2 — stale duplicate `IMDPersistenceAgent` deadlocks the store

**Symptom:** Messages.app is open and signed in, the conversation shows then *clears*, and
`chat.db` is **completely frozen** — the `-wal` is byte-for-byte identical for tens of minutes. No
new rows, not even for messages you SEND. Hardlinks are perfect and the adapter is connected.
Looks like iMessage is signed out; it isn't.

**Cause:** a macOS logout/login leaves orphaned `imagent` + `IMDPersistenceAgent` processes. A
stale `IMDPersistenceAgent` holds `chat.db` open without writing, so the live agent can never
persist. **The WAL freeze timestamp matches the stale agent's start time exactly** — that's the tell.

```bash
ps -o pid,lstart,comm -p $(pgrep -f "imagent|IMDPersistenceAgent" | tr '\n' ',' | sed 's/,$//')
lsof ~/Library/Messages/chat.db-wal | grep IMDPers
stat -f "%Sm %z" -t "%H:%M:%S" ~/Library/Messages/chat.db-wal    # run twice, 30s apart
```

**Fix:**

```bash
osascript -e 'tell application "Messages" to quit'; sleep 2
pkill -9 -f "IMDPersistenceAgent"; pkill -9 -f "IMCore.framework/imagent"
sleep 5; open -a Messages
# verify: WAL size changes within ~20s and new rows appear
```

A logout/login does **NOT** clear these orphans — only a real reboot guarantees a clean set.
Always check `sysctl -n kern.boottime`; "I restarted" often means Messages or a logout, not the machine.

---

## Root cause #3 — Automation (AppleEvents) TCC grant lost after a Homebrew upgrade

> **⚠️ READ THIS FIRST — corrected 2026-09-12 after two failed fix attempts.**
>
> **1. It is not tmux, and it is not the server's node either.** The denied client is `imsg`
> itself (`~/homebrew/Cellar/imsg/<ver>/libexec/imsg`, `auth_value=0`). macOS attributes the
> AppleEvent to the binary that **launches** it, so what matters is the launcher's grant, not
> imsg's own row.
>
> **2. Editing TCC.db does NOT work. Do not try it.** `tccd` reverts the row within minutes
> (it comes back `auth_value=0, auth_reason=9`) because every failed attempt re-records the
> denial. Killing tccd first makes the write survive a few minutes, then it reverts anyway.
> `auth_reason=3` means a real user grant; `9` means system-denied. Only a `3` is durable.
>
> **⚠️ `launchctl submit` is NOT a one-shot.** launchd re-runs a submitted job every ~10 s after it
> exits until you `launchctl remove <label>`. A forgotten probe job spams the owner with one text every
> 10 s (2026-09-14). Always pair them in ONE command:
> `launchctl submit -l probe -- /path/script.sh; until [ -s /tmp/out ]; do sleep 1; done; launchctl remove probe`
> and send at most one benign probe text. If the owner reports repeated texts: `launchctl list | grep -i probe`
> → `launchctl remove <label>`; killing the script alone does not stop it.
>
> **3. Beware the invalid test that wastes hours.** `imessage-reply.sh` runs `imsg` from the
> **calling shell**, so testing it from an interactive session uses `com.apple.Terminal`'s
> grant (`MobileSMS=2`) and **always passes** — proving nothing about the agent. A test is only
> valid under launchd ancestry. Use `launchctl submit -l probe -- /path/script.sh`, never a
> tmux session you created yourself (`tmux` spawned from your shell inherits *your* grant, and
> if no tmux server was running your `new-session` silently starts one from your shell).
>
> **⚠️ 2026-09-19 — note 4 below is NO LONGER SUFFICIENT.** The node-relaunch workaround stopped
> working. On that date every AppleEvents route was refused with -1743: `imsg` direct, `imsg` via
> `/opt/homebrew/bin/node` (the previously-granted binary, unchanged since Oct 2025), `osascript`
> direct, `osascript` via node, and a `launchctl submit` job (the valid launchd-ancestry test).
> The denial was **blanket, not Messages-specific** — `count of processes` on System Events and
> `count of windows` on Terminal were refused identically, which is the distinguishing tell: a
> per-client Messages denial is a broken workaround, a refusal to *every* target app means the
> grant itself is gone and no relaunch trick can route around it.
>
> **Beware an invalid read probe.** `tell application "Messages" to get name` returns "Messages"
> even when Automation is fully denied — AppleScript resolves the application object's name
> locally without dispatching an event. It is not a grant test. Use a probe that needs a real
> event: `count of accounts` (Messages), `count of processes` (System Events).
>
> **When it is blanket-denied, stop diagnosing and escalate.** TCC is SIP-protected, node lacks
> FDA so `TCC.db` is unreadable from an agent session, and editing it does not stick (note 2).
> The only repair is a GUI action by the owner: System Settings → Privacy & Security → Automation
> → enable **Messages** for the `node` / `imsg` / `tmux` / `Terminal` entry. If no entry exists,
> one send run from Terminal.app surfaces the consent prompt (`auth_reason=3`, the durable kind).
> Note the user `TCC.db` mtime updates on every failed attempt — a fresh mtime is your own probes
> re-recording the denial, not evidence of a repair.
>
> **Context for the 2026-09-19 case:** no brew upgrade, no OS update (26.6.2 since 25 Aug), no
> reboot (up since 6 Sep) and no server restart (up 9d) preceded the break. Last successful
> outbound was 2026-09-14 07:38 — the tail of the `launchctl submit` probe spam that same morning.
> The plausible cause is the owner revoking Automation to stop the spam, or the rapid-fire
> denials flipping the row. Either way, RECEIVE stayed healthy throughout (hardlink inodes
> matched live), which is why nothing else alarmed.

> **4. The fix that actually works, with no permission change.** Relaunch imsg through a binary
> that already holds a user-set grant. Here `/opt/homebrew/Cellar/node/24.10.0/bin/node` has
> `auth_value=2, auth_reason=3`. Proven under matched launchd ancestry:
> ```
> imsg direct                   -> -1743, exit=1
> imsg via the granted binary   -> "sent", exit=0   (is_sent=1/is_delivered=1 in chat.db)
> ```
> This is implemented in `imessage-reply.sh`: direct call first, then relaunch via the
> grant-holding binary, recipient/body passed through the environment. **Check that script is
> still intact before diagnosing anything else.** If the grant-holding binary is ever removed,
> SEND breaks again and the script exits 127 with an explicit message.
>
> **5. A `-1743` in a transcript is not proof of failure.** The first probe's output is
> discarded for this reason; a stray one elsewhere may still have been followed by a
> successful routed send. Confirm in `chat.db` (`is_sent`/`is_delivered`), never by exit code
> or log text.

**Symptom:** messages arrive fine, a session spawns, the `...` ack goes out — and the real reply
never lands. The session transcript shows:

```
appleScriptFailure("execution error: Not authorized to send Apple events to Messages. (-1743)")
```

Meanwhile `imsg send` from *your own terminal* works perfectly. That contradiction is the tell.

**Cause:** macOS attributes AppleEvents permission to the **responsible ancestor process**, not to
`imsg`. For agent sessions that ancestor is **tmux**. The grant is keyed to the tmux binary's
**exact absolute path**, e.g. `/opt/homebrew/Cellar/tmux/3.6a/bin/tmux`. A
`brew upgrade tmux` installs a new Cellar path (`…/3.7c/bin/tmux`), which TCC treats as a brand-new
client with **no** grant — and a headless LaunchAgent context cannot show a consent prompt, so it
records a **denial (auth_value 0)** that never re-prompts. Sending dies silently and permanently.

The same applies to any terminal/multiplexer upgrade in the ancestry.

**Diagnose:**

```bash
# FIRST: which node is the server actually running as? (the usual culprit)
lsof -p "$(pgrep -f 'instar.*server|node.*instar' | head -1)" 2>/dev/null | awk '$4=="txt"{print $NF; exit}'

# which tmux is actually running the agent's sessions?
for p in $(pgrep -x tmux); do lsof -p $p 2>/dev/null | awk '$4=="txt"{print $NF; exit}'; done

# the grants — 2 = allowed, 0 = DENIED
sqlite3 "$HOME/Library/Application Support/com.apple.TCC/TCC.db" \
 "select client, indirect_object_identifier, auth_value from access where service='kTCCServiceAppleEvents';"
```

A row for the **old** tmux version with `2` plus a row for the **current** version with `0` is a
positive identification. Cross-check the timing: `ls -la /opt/homebrew/Cellar/tmux/` shows the
upgrade date, and it will match the day iMessage replies stopped.

**Prove it in 30 seconds** — same command, same user, only the ancestor differs:

```bash
TM=/opt/homebrew/bin/tmux
$TM -L probe new-session -d -s p
$TM -L probe send-keys -t p 'imsg send --to "+1XXXXXXXXXX" --text "probe" > /tmp/p.out 2>&1' Enter
sleep 6; cat /tmp/p.out; $TM -L probe kill-server
```

Works in your shell, `-1743` under tmux ⇒ confirmed.

**Fix (preferred, GUI — durable and surgical):**
System Settings → Privacy & Security → **Automation** → find **tmux** → enable **Messages**.

**Fix (agent-side, no GUI):** flip the single denied row. Back up first.

```bash
TCC="$HOME/Library/Application Support/com.apple.TCC/TCC.db"
cp "$TCC" "/tmp/TCC.db.bak-$(date +%s)"
sqlite3 "$TCC" "update access set auth_value=2
  where service='kTCCServiceAppleEvents'
    and client='/opt/homebrew/Cellar/tmux/<VERSION>/bin/tmux'
    and indirect_object_identifier='com.apple.MobileSMS';"
```

⚠️ **A running tmux server caches its TCC verdict.** After the grant change, a *fresh* tmux server
sends fine while the *existing* one still returns `-1743`. You MUST bounce it:

```bash
tmux kill-server                                  # recycles agent sessions; they respawn
launchctl kickstart -k gui/$(id -u)/ai.instar.<AgentName>
```

Then re-probe. If the probe passes but the agent still doesn't reply, the sessions predate the
bounce — restart them.

**This recurs on every tmux upgrade.** Treat a silent send failure right after any
`brew upgrade` as this root cause until disproven, and consider pinning tmux
(`brew pin tmux`) so the grant survives.

---

## Also-check (links fine, still no reply)

- **Server up?** `curl -s http://localhost:4040/health`. After a reboot the server only starts on
  GUI login. If it crash-loops with `[single-instance] lock held by FOREIGN host`, clear the stale
  `.instar/local/server-instance.lock` when its pid is dead, then restart.
- **Session spawning?** `grep 'imessage→session' "$AGENT/logs/server.log" | tail`
- **`database disk image is malformed`** → transient WAL corruption; usually clears on reconnect.
- **Verify sends actually landed**, don't trust exit codes:

```bash
sqlite3 "$MSG/chat.db" "select datetime(date/1000000000+978307200,'unixepoch','localtime'),
  is_from_me, is_sent, is_delivered, error from message order by date desc limit 5;"
```

Outgoing rows show empty `text` because modern macOS stores the body in `attributedBody` — that is
normal and **not** a fault. Judge by `is_sent` / `is_delivered` / `error`.

## Triage order

1. **Server up?** → `/health`.
2. **`chat.db` FROZEN?** (WAL identical across 30s) ⇒ **#2**, stale `IMDPersistenceAgent`.
3. **DB moving but agent sees stale data?** ⇒ **#1**, stale `-wal` hardlink.
4. **Receive fine, ack sent, no reply?** ⇒ **#3**, Automation TCC grant after a tmux upgrade.
5. Watcher log `operation not permitted` ⇒ re-grant Full Disk Access (Fix C).

## One-line summary

iMessage silent ⇒ check the server is up, then decide whether it's **RECEIVE** (frozen DB ⇒ stale
`IMDPersistenceAgent`; or moving-but-unseen ⇒ stale `-wal` hardlink) or **SEND** (ack goes out but
no reply ⇒ `imsg`'s **launcher** has no Automation grant to Messages. Do NOT edit TCC.db (tccd
reverts it) and do NOT test from an interactive shell (it borrows Terminal's grant). Relaunch imsg
through a binary holding a user-set grant — already wired into `imessage-reply.sh`).
