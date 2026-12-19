#!/bin/bash
# imessage-db-mirror.sh — Publish a live, consistent mirror of the Messages
# database for the instar iMessage adapter to poll.
#
# WHY THIS EXISTS
# ---------------
# The adapter used to poll `.instar/imessage/chat.db`, a HARDLINK to
# ~/Library/Messages/chat.db (the trick that lets a non-FDA process read
# Messages). That is broken in two compounding ways:
#
#   1. chat.db is in WAL mode. New messages live in ~/Library/Messages/chat.db-wal
#      until Messages.app checkpoints, which it does on its own irregular
#      schedule. A hardlink of chat.db ALONE therefore exposes only checkpointed
#      pages — measured 2026-08-26 running 3+ messages and many minutes behind,
#      with no upper bound.
#   2. Opening that hardlink creates a SECOND, private chat.db-wal/-shm pair.
#      SQLite decides whether its cached pages are still valid from the wal-index
#      in the shm file, and the private one never changes — so a long-lived
#      handle caches pages forever and goes PERMANENTLY blind. Observed: the
#      adapter reported "connected" while its poll offset sat unmoved for hours,
#      and historically produced ~96k "database disk image is malformed" poll
#      errors from the same cause.
#
# THE FIX
# -------
# Hardlink all THREE files (db + wal + shm) into live/, so a reader sees exactly
# what Messages.app sees. Read that view with a short-lived, strictly READ-ONLY
# sqlite3 connection (mode=ro never writes to or checkpoints the user's real
# Messages database) and copy a consistent snapshot into a normal, unshared
# mirror db. The adapter polls the mirror, where it and this script are two
# ordinary SQLite clients of the same file with the same sidecars — the case
# SQLite's locking actually supports.
#
# Node never touches the real Messages database, and Full Disk Access is never
# required or granted (link() needs no read permission on the file's contents).
#
# Usage: imessage-db-mirror.sh [--loop]

set -uo pipefail

AGENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REAL_DB="${HOME}/Library/Messages/chat.db"
LIVE_DIR="${AGENT_DIR}/.instar/imessage/live"
MIRROR="${AGENT_DIR}/.instar/imessage/chat-mirror.db"
STAGE="${AGENT_DIR}/.instar/imessage/.chat-mirror.stage.db"
SQLITE="${SQLITE_BIN:-/usr/bin/sqlite3}"
INTERVAL="${MIRROR_INTERVAL_SECONDS:-5}"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }
inode() { stat -f %i "$1" 2>/dev/null || echo "none"; }

# Keep live/ as hardlinks to the real db + wal + shm. SQLite deletes and
# recreates the -wal/-shm on checkpoint or when Messages.app quits, which would
# silently strand our link on an orphaned inode — so re-link on inode drift.
sync_links() {
  mkdir -p "$LIVE_DIR"
  local suffix
  for suffix in "" "-wal" "-shm"; do
    local real="${REAL_DB}${suffix}" link="${LIVE_DIR}/chat.db${suffix}"
    if [ ! -e "$real" ]; then
      # Real sidecar is gone (clean checkpoint). Drop our stale link rather than
      # serve orphaned WAL frames on top of a newer main database.
      [ -e "$link" ] && rm -f "$link"
      continue
    fi
    if [ "$(inode "$real")" != "$(inode "$link")" ]; then
      # Re-linking needs a TCC grant that a launchd-spawned process does NOT have
      # (an interactive session does). If we cannot re-link, keep serving the
      # EXISTING link rather than failing outright — it is stale-but-consistent —
      # and say so loudly enough that the drift gets repaired.
      if ln -f "$real" "${link}.new" 2>/dev/null; then
        mv -f "${link}.new" "$link"
      else
        rm -f "${link}.new"
        if [ -e "$link" ]; then
          [ -z "${LINK_WARNED:-}" ] && log "WARN: cannot re-link ${real} (no TCC grant in this context); serving existing link, which may now be stale"
          LINK_WARNED=1
        else
          log "ERROR: no link for ${real} and cannot create one — run this script once from an interactive session to repair"
          return 1
        fi
      fi
    fi
  done
  return 0
}

refresh() {
  sync_links || return 1
  [ -f "${LIVE_DIR}/chat.db" ] || { log "ERROR: live view missing"; return 1; }

  rm -f "$STAGE" "$STAGE-wal" "$STAGE-shm"
  # mode=ro: reads the WAL, never writes or checkpoints the real database.
  if ! "$SQLITE" "file:${LIVE_DIR}/chat.db?mode=ro" ".backup '$STAGE'" 2>/dev/null; then
    rm -f "$STAGE" "$STAGE-wal" "$STAGE-shm"
    return 1   # torn read mid-checkpoint: leave the mirror as-is and retry
  fi
  if [ "$("$SQLITE" "$STAGE" "PRAGMA quick_check;" 2>/dev/null | head -1)" != "ok" ]; then
    rm -f "$STAGE" "$STAGE-wal" "$STAGE-shm"
    return 1
  fi
  # Publish INTO the existing mirror file: a SQLite backup rather than mv/cp so
  # the mirror's inode stays stable (the adapter holds an open handle on it) and
  # the normal write lock invalidates the adapter's cached pages.
  if ! "$SQLITE" "$STAGE" ".backup '$MIRROR'" 2>/dev/null; then
    rm -f "$STAGE" "$STAGE-wal" "$STAGE-shm"
    return 1
  fi
  rm -f "$STAGE" "$STAGE-wal" "$STAGE-shm"
  # Bound the mirror's WAL. The mirror inherits WAL mode from the source, and
  # the adapter holds a long-lived handle on it, so nothing ever checkpoints
  # on its own: every 5s republish appended another whole copy of the database
  # to chat-mirror.db-wal, which reached 112 GB / 58 GB per day before this was
  # caught (2026-09-12) and would have filled the disk in ~1 day. TRUNCATE
  # after each publish keeps it at zero. Best-effort: a blocked checkpoint is
  # retried on the next cycle, never a reason to fail the refresh.
  "$SQLITE" "$MIRROR" "PRAGMA busy_timeout=5000; PRAGMA wal_checkpoint(TRUNCATE);" >/dev/null 2>&1 || true
  return 0
}

if [ "${1:-}" = "--loop" ]; then
  log "mirror loop starting (interval ${INTERVAL}s, mirror ${MIRROR})"
  fails=0
  while true; do
    if refresh; then
      fails=0
    else
      fails=$((fails + 1))
      # Quiet about transient misses; complain only if genuinely stuck.
      [ $((fails % 60)) -eq 1 ] && log "WARN: ${fails} consecutive refresh failures"
    fi
    sleep "$INTERVAL"
  done
else
  refresh && log "mirror refreshed" || { log "refresh failed"; exit 1; }
fi
