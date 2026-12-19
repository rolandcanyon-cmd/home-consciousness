#!/usr/bin/env python3
"""
FunkyGibbon change-detecting backup.

- WAL-checkpoints the live DB, hashes it, and only creates a new snapshot
  when the hash differs from the last backup. No change → no new file.
- Writes the snapshot to BOTH a local mirror and the iCloud mirror atomically.
- Applies retention (age + count) to both mirrors independently.

Runs from cron or launchd (hourly or daily). Safe to run while funkygibbon is
live (uses SQLite backup API, which takes a consistent snapshot across ongoing
writes). One invocation can back up every domain's database — the house and
e.g. vehicles (ADR-018) — with `--db NAME=PATH` per database; see below.

Replaces funkygibbon's built-in backup_scheduler. Set
FUNKYGIBBON_BACKUP_SCHEDULE_ENABLED=false in the daemon plist to avoid
duplicate work.
"""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import argparse
from dataclasses import dataclass

# All paths and retention values are configurable via env vars so the script
# can be pointed at iCloud Drive, Dropbox, a mounted NAS, another machine over
# SSHFS, etc. Defaults match a typical local funkygibbon checkout.
#
# One database (the original behaviour): FUNKYGIBBON_DB, FUNKYGIBBON_BACKUP_DIR
# and FUNKYGIBBON_BACKUP_MIRROR_DIR name the DB, its local backup dir and the
# mirror dir directly.
#
# Several databases (one per domain, ADR-018): pass `--db NAME=PATH` once per
# database, e.g.
#   backup-funkygibbon.py --db house=~/the-goodies/funkygibbon.db \
#                         --db vehicles=~/.funkygibbon/vehicles/vehicles.db
# Each DB then gets its own local dir (FUNKYGIBBON_BACKUP_DIR/NAME if set,
# else a `backups/` dir beside the DB) and its own mirror dir
# (FUNKYGIBBON_BACKUP_MIRROR_DIR/NAME), with independent change detection and
# retention. A named DB that does not exist yet (a domain not stood up) is
# logged and skipped, not an error.
_mirror = os.environ.get("FUNKYGIBBON_BACKUP_MIRROR_DIR", "").strip()
MIRROR_ROOT = Path(_mirror).expanduser().resolve() if _mirror else None
_local = os.environ.get("FUNKYGIBBON_BACKUP_DIR", "").strip()
LOCAL_ROOT = Path(_local).expanduser().resolve() if _local else None

LOG_FILE = Path(
    os.environ.get(
        "FUNKYGIBBON_BACKUP_LOG",
        str((LOCAL_ROOT or Path("./backups").resolve()).parent / "logs" / "backup-mirror.log"),
    )
).expanduser()

RETAIN_DAYS = int(os.environ.get("FUNKYGIBBON_BACKUP_RETENTION_DAYS", "30"))
RETAIN_MAX = int(os.environ.get("FUNKYGIBBON_BACKUP_MAX_COUNT", "50"))


@dataclass(frozen=True)
class Target:
    """One database and where its backups go."""
    name: str            # "" in single-database mode
    live_db: Path
    local_dir: Path
    mirror_dir: Path | None

    @property
    def state_file(self) -> Path:
        return self.local_dir / ".last-backup.json"

    @property
    def label(self) -> str:
        return f"[{self.name}] " if self.name else ""

    def mirrors(self) -> list[Path]:
        """The configured backup destinations. The mirror is optional — when
        unset we only write to local_dir."""
        return [self.local_dir] + ([self.mirror_dir] if self.mirror_dir else [])


def single_target() -> Target:
    return Target(
        name="",
        live_db=Path(os.environ.get("FUNKYGIBBON_DB", "./funkygibbon.db")).expanduser().resolve(),
        local_dir=LOCAL_ROOT or Path("./backups").resolve(),
        mirror_dir=MIRROR_ROOT,
    )


def named_targets(specs: list[str]) -> list[Target]:
    targets: list[Target] = []
    for spec in specs:
        name, sep, path = spec.partition("=")
        name = name.strip()
        if not sep or not name or not path.strip() or "/" in name:
            raise SystemExit(f"--db expects NAME=PATH, got {spec!r}")
        live = Path(path.strip()).expanduser().resolve()
        targets.append(Target(
            name=name,
            live_db=live,
            local_dir=(LOCAL_ROOT / name) if LOCAL_ROOT else live.parent / "backups",
            mirror_dir=(MIRROR_ROOT / name) if MIRROR_ROOT else None,
        ))
    for attr in ("name", "local_dir", "live_db"):
        seen = [getattr(t, attr) for t in targets]
        dupes = {v for v in seen if seen.count(v) > 1}
        if dupes:
            raise SystemExit(f"--db: two databases share a {attr.replace('_', ' ')}: {sorted(map(str, dupes))}")
    return targets


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{ts} {msg}\n"
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as f:
        f.write(line)


def hash_db(path: Path) -> str:
    """Hash the full file content. After a WAL checkpoint, this reflects
    every committed change in the main DB file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def checkpoint(db_path: Path) -> None:
    """TRUNCATE checkpoint folds WAL into main db file so our hash is stable."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()


def snapshot(src: Path, dst: Path) -> None:
    """Use SQLite backup API — consistent snapshot even with writers active.
    Write to a temp path first and rename at the end so partial files never
    appear in the mirror (matters extra for iCloud, where sync picks up files
    as soon as they exist)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(tmp))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    tmp.rename(dst)


def write_metadata(db_file: Path, source: Path, digest: str) -> None:
    meta = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": str(source),
        "sha256": digest,
        "size_bytes": db_file.stat().st_size,
    }
    db_file.with_suffix(".json").write_text(json.dumps(meta, indent=2))


def touch_latest_metadata(t: Target, digest: str) -> int:
    """On an unchanged run, refresh the sidecar metadata of the most recent
    backup in each mirror with a `last_verified_unchanged_at` timestamp. This
    leaves evidence that the checker ran without creating a new snapshot."""
    now = datetime.now(timezone.utc).isoformat()
    touched = 0
    for directory in t.mirrors():
        try:
            latest = max(
                directory.glob("scheduled_*.db"),
                key=lambda p: p.stat().st_mtime,
                default=None,
            )
        except Exception:
            latest = None
        if latest is None:
            continue
        sidecar = latest.with_suffix(".json")
        try:
            data = json.loads(sidecar.read_text()) if sidecar.exists() else {}
        except Exception:
            data = {}
        data["last_verified_unchanged_at"] = now
        data.setdefault("sha256", digest)
        try:
            sidecar.write_text(json.dumps(data, indent=2))
            touched += 1
        except Exception:
            pass
    return touched


def load_last_hash(t: Target) -> str | None:
    if not t.state_file.exists():
        return None
    try:
        return json.loads(t.state_file.read_text()).get("sha256")
    except Exception:
        return None


def save_last_hash(t: Target, digest: str, ts: str) -> None:
    t.state_file.write_text(json.dumps({"sha256": digest, "timestamp": ts}, indent=2))


def prune(directory: Path) -> int:
    """Delete backups older than RETAIN_DAYS AND keep at most RETAIN_MAX most
    recent. Returns number deleted. Operates on `scheduled_*.db` pairs (.db
    + matching .json) so we don't orphan sidecar metadata."""
    if not directory.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETAIN_DAYS)
    candidates = sorted(
        directory.glob("scheduled_*.db"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    deleted = 0
    for i, p in enumerate(candidates):
        # ALWAYS keep the most recent snapshot, even if it's older than
        # RETAIN_DAYS. If the DB has been quiet for months, that single file
        # is still the best restore point we have — don't evict it.
        if i == 0:
            continue
        mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        if i >= RETAIN_MAX or mtime < cutoff:
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)
            deleted += 1
    return deleted


def backup(t: Target) -> int:
    if not t.live_db.exists():
        log(f"{t.label}ERROR: live DB missing at {t.live_db}")
        return 1

    checkpoint(t.live_db)
    digest = hash_db(t.live_db)
    last = load_last_hash(t)

    if digest == last:
        # DB unchanged — don't duplicate the snapshot. Just touch the sidecar
        # metadata of the most recent backup (in both mirrors) so you can see
        # the checker is alive: `last_verified_unchanged_at`.
        touched = touch_latest_metadata(t, digest)
        log(f"{t.label}unchanged (sha256={digest[:12]}…) — touched {touched} sidecar(s)")
        return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    name = f"scheduled_{stamp}.db"
    local_path = t.local_dir / name

    # Snapshot once to local, then copy bytes to each mirror (fast + identical).
    try:
        snapshot(t.live_db, local_path)
        write_metadata(local_path, t.live_db, digest)
    except Exception as e:
        log(f"{t.label}ERROR: local snapshot failed: {e}")
        return 2

    if t.mirror_dir is not None:
        mirror_path = t.mirror_dir / name
        try:
            t.mirror_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local_path, mirror_path)
            shutil.copy2(local_path.with_suffix(".json"), mirror_path.with_suffix(".json"))
        except Exception as e:
            # Local snapshot is fine; the mirror is best-effort (sync paused,
            # network drive offline, cloud client not running, etc.)
            log(f"{t.label}WARN: mirror copy to {t.mirror_dir} failed (local snapshot still saved): {e}")

    save_last_hash(t, digest, datetime.now(timezone.utc).isoformat())

    pruned = {str(d): prune(d) for d in t.mirrors()}
    log(f"{t.label}snapshot {name} sha256={digest[:12]}… (pruned {pruned})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Change-detecting FunkyGibbon backup.")
    parser.add_argument(
        "--db", action="append", default=[], metavar="NAME=PATH",
        help="back up this database under NAME; repeat for each domain. "
             "Without --db, FUNKYGIBBON_DB names the single database.",
    )
    args = parser.parse_args(argv)

    if not args.db:
        return backup(single_target())

    worst = 0
    for t in named_targets(args.db):
        if not t.live_db.exists():
            log(f"{t.label}skipped: no database at {t.live_db} (domain not set up yet?)")
            continue
        try:
            rc = backup(t)
        except Exception as e:  # one DB failing must not stop the others
            log(f"{t.label}ERROR: {e}")
            rc = 2
        worst = max(worst, rc)
    return worst


if __name__ == "__main__":
    sys.exit(main())
