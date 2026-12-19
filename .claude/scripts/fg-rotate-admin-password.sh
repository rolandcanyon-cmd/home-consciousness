#!/bin/bash
# fg-rotate-admin-password.sh — rotate the FunkyGibbon admin password.
#
# Reads the NEW password on stdin (never as an argument, never echoed), hashes it
# with the server's own argon2 parameters, installs the hash into the launchd start
# script's ADMIN_PASSWORD_HASH, restarts the server, and verifies:
#   - the OLD password is rejected (if $OLD_PASSWORD is provided for the check)
#   - the NEW password is accepted
#   - the existing client token still works (JWT_SECRET is untouched)
# Exit non-zero on any failure BEFORE installing, and roll back if the restart
# verification fails. Designed to run under secret-drop-retrieve.mjs --run.
#
#   --dry-run   hash and report, change nothing
set -uo pipefail
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
AGENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TG="$AGENT_DIR/the-goodies-python"; SS="$TG/start_funkygibbon.sh"; PY="$TG/venv/bin/python"
URL="${FUNKYGIBBON_URL:-http://localhost:8000}"
NEW="$(cat)"; NEW="${NEW%$'\n'}"
[ -n "$NEW" ] || { echo "no password on stdin" >&2; exit 2; }
[ ${#NEW} -ge 12 ] || { echo "refusing: password shorter than 12 chars" >&2; exit 2; }
HASH="$(printf '%s' "$NEW" | "$PY" -c 'import sys; sys.path.insert(0,"."); from funkygibbon.auth.password import PasswordManager; print(PasswordManager().hash_password(sys.stdin.read()))' 2>/dev/null)" || { echo "hashing failed" >&2; exit 3; }
case "$HASH" in '$argon2id$'*) ;; *) echo "unexpected hash format" >&2; exit 3;; esac
grep -qE '^\s*export\s+ADMIN_PASSWORD_HASH=' "$SS" || { echo "no ADMIN_PASSWORD_HASH line in start script" >&2; exit 4; }
if [ $DRY = 1 ]; then echo "dry-run: hash ok (${#HASH} chars, argon2id); would install into $SS and restart"; exit 0; fi
cp -p "$SS" "$SS.bak-rotate-$(date +%s)"
"$PY" - "$SS" "$HASH" <<'PY'
import re, sys
p, h = sys.argv[1], sys.argv[2]
s = open(p).read()
new, n = re.subn(r'^(\s*export\s+ADMIN_PASSWORD_HASH=)(["\']?).*$', lambda m: m.group(1) + '"' + h + '"', s, count=1, flags=re.M)
assert n == 1, "did not find exactly one ADMIN_PASSWORD_HASH export"
open(p, 'w').write(new)
PY
launchctl unload ~/Library/LaunchAgents/com.funkygibbon.plist 2>/dev/null; sleep 2
launchctl load ~/Library/LaunchAgents/com.funkygibbon.plist
for i in $(seq 1 30); do [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$URL/health")" = "200" ] && break; sleep 1; done
code_new=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 -X POST "$URL/api/v1/auth/admin/login" -H 'Content-Type: application/json' --data-binary "$(printf '%s' "$NEW" | "$PY" -c 'import json,sys; print(json.dumps({"password": sys.stdin.read()}))')")
code_old=""; [ -n "${OLD_PASSWORD:-}" ] && code_old=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 -X POST "$URL/api/v1/auth/admin/login" -H 'Content-Type: application/json' --data-binary "$(printf '%s' "$OLD_PASSWORD" | "$PY" -c 'import json,sys; print(json.dumps({"password": sys.stdin.read()}))')")
TOKEN=$(python3 -c "import json;print(json.load(open('$HOME/.oook/config.json'))['auth_token'])" 2>/dev/null)
code_tok=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 -H "Authorization: Bearer $TOKEN" "$URL/api/v1/mcp/tools")
echo "new password login: $code_new (want 200) | old password login: ${code_old:-skipped} (want 401) | client token: $code_tok (want 200)"
if [ "$code_new" != "200" ] || [ "$code_tok" != "200" ]; then
  echo "verification FAILED — rolling back start script and restarting" >&2
  cp -p "$(ls -t "$SS".bak-rotate-* | head -1)" "$SS"; launchctl unload ~/Library/LaunchAgents/com.funkygibbon.plist 2>/dev/null; sleep 2; launchctl load ~/Library/LaunchAgents/com.funkygibbon.plist
  exit 5
fi
echo "rotation complete"
