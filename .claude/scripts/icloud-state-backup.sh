#!/bin/bash
# Nightly backup of this house agent's local config + state to iCloud Drive.
# Agent config/state is never pushed to GitHub:
# GitHub holds only shareable code; per-house config/state lives here.
#
# Includes: config.json, secrets/keys store, identity + memory files, jobs,
# skills/scripts, context, git history. Excludes regenerable bulk (logs,
# message-db mirrors, ledgers/audit, caches, node_modules, cloned repos).
# Keeps the newest $KEEP snapshots. Silent unless it fails.

set -euo pipefail

AGENT_DIR="${AGENT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
AGENTS_DIR="$(dirname "$AGENT_DIR")"
AGENT="$(basename "$AGENT_DIR")"
DEST="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Documents/${AGENT_NAME:-$AGENT}-State-Backups"
LOG="$AGENTS_DIR/$AGENT/logs/icloud-state-backup.log"
KEEP=14
STAMP="$(date +%Y-%m-%d)"
OUT="$DEST/state-$STAMP.tgz"

mkdir -p "$DEST" "$AGENTS_DIR/$AGENT/logs"
umask 077

log() { echo "$(date '+%Y-%m-%dT%H:%M:%S%z') $*" >> "$LOG"; }

TMP="$DEST/.state-$STAMP.tgz.partial"
cd "$AGENTS_DIR"
if tar czf "$TMP" \
    --exclude="$AGENT/node_modules" \
    --exclude="$AGENT/logs" \
    --exclude="$AGENT/.instar/logs" \
    --exclude="$AGENT/.instar/imessage" \
    --exclude="$AGENT/.instar/state" \
    --exclude="$AGENT/.instar/server-data" \
    --exclude="$AGENT/.instar/ledger" \
    --exclude="$AGENT/.instar/audit" \
    --exclude="$AGENT/.instar/shadow-install*" \
    --exclude="$AGENT/.instar/.backup-worktree" \
    --exclude="$AGENT/.worktrees" \
    --exclude="$AGENT/.instar/sessions" \
    --exclude="$AGENT/.instar/backups" \
    --exclude="$AGENT/.instar/bin" \
    --exclude="$AGENT/the-goodies-python" \
    --exclude="$AGENT/the-goodies-typescript" \
    --exclude="$AGENT/.playwright-mcp" \
    --exclude="$AGENT/.instar/.git" \
    --exclude="node_modules" \
    --exclude='*.sock' \
    "$AGENT" 2>>"$LOG"; then
  mv -f "$TMP" "$OUT"
  log "ok $OUT ($(du -h "$OUT" | cut -f1))"
else
  rc=$?
  rm -f "$TMP"
  log "FAILED tar exit $rc"
  exit "$rc"
fi

# Retention: keep newest $KEEP snapshots.
ls -1t "$DEST"/state-*.tgz 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r old; do
  rm -f "$old" && log "pruned $old"
done
