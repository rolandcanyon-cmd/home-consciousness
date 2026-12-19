#!/bin/bash
# fg-upgrade-verify.sh — verification gates for the-goodies upgrades (v0.7.0 shape).
#
# Read-only. Never mutates the database or the server. Each gate exits non-zero
# if any check fails, so it can be used as a hard stop between upgrade steps.
#
#   ./fg-upgrade-verify.sh baseline    # before anything — records expected counts
#   ./fg-upgrade-verify.sh quiesced    # after stopping writers
#   ./fg-upgrade-verify.sh migrated    # after migrate --apply, BEFORE starting server
#   ./fg-upgrade-verify.sh running     # after the server is back up
#   ./fg-upgrade-verify.sh soak        # after clients reconnect / periodically
#
# The baseline gate writes .instar/state/fg-upgrade-baseline.json. Every later
# gate compares against it, so "the counts are right" means "unchanged from
# before we started", not a number retyped from a document.

set -uo pipefail

AGENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DB="${FG_DB:-$AGENT_DIR/the-goodies-python/funkygibbon.db}"
BASE="$AGENT_DIR/.instar/state/fg-upgrade-baseline.json"
URL="${FG_URL:-http://localhost:8000}"
SQLITE="${SQLITE_BIN:-/usr/bin/sqlite3}"

PASS=0; FAIL=0
ok()   { printf "  \033[32mPASS\033[0m  %s\n" "$1"; PASS=$((PASS+1)); }
bad()  { printf "  \033[31mFAIL\033[0m  %s\n" "$1"; FAIL=$((FAIL+1)); }
info() { printf "        %s\n" "$1"; }

q() { "$SQLITE" "$DB" "$1" 2>/dev/null; }
http() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$1" 2>/dev/null; }

check_db_present() {
  [ -f "$DB" ] && ok "database file present" || { bad "database file missing: $DB"; return 1; }
}

check_integrity() {
  local r; r=$(q "PRAGMA integrity_check;" | head -1)
  [ "$r" = "ok" ] && ok "sqlite integrity_check = ok" || bad "integrity_check = '$r'"
}

counts() { echo "$(q 'select count(*) from entities;'):$(q 'select count(*) from entity_relationships;'):$(q 'select count(*) from blobs;')"; }

check_counts_match_baseline() {
  [ -f "$BASE" ] || { bad "no baseline recorded — run the 'baseline' gate first"; return 1; }
  local want got
  want=$(python3 -c "import json;d=json.load(open('$BASE'));print(f\"{d['entities']}:{d['relationships']}:{d['blobs']}\")" 2>/dev/null)
  got=$(counts)
  if [ "$want" = "$got" ]; then ok "counts unchanged from baseline ($got)"
  else bad "counts drifted — baseline $want, now $got"; fi
}

check_blob_bytes() {
  [ -f "$BASE" ] || return 0
  local want got
  want=$(python3 -c "import json;print(json.load(open('$BASE'))['blob_bytes'])" 2>/dev/null)
  got=$(q "select coalesce(sum(length(data)),0) from blobs;")
  [ "$want" = "$got" ] && ok "blob payload byte-identical ($got)" || bad "blob bytes changed — was $want, now $got"
}

# The split-graph detector. After migration every type must be lowercase; a
# single uppercase row means an old client wrote the retired vocabulary.
check_case() {
  local want="$1" up low
  up=$(q "select count(*) from entities where entity_type <> lower(entity_type);")
  low=$(q "select count(*) from entities where entity_type = lower(entity_type);")
  local rup rlow
  rup=$(q "select count(*) from entity_relationships where relationship_type <> lower(relationship_type);")
  rlow=$(q "select count(*) from entity_relationships where relationship_type = lower(relationship_type);")
  info "entities: $up non-lowercase / $low lowercase · relationships: $rup / $rlow"
  case "$want" in
    upper) [ "$low" = "0" ] && ok "pre-migration form (all types non-lowercase)" \
             || bad "unexpected lowercase rows before migration — already migrated, or split" ;;
    lower) if [ "$up" = "0" ] && [ "$rup" = "0" ]; then ok "post-migration form (all types lowercase)"
           else bad "SPLIT GRAPH: $up entity + $rup relationship rows still non-lowercase" ; fi ;;
  esac
}

check_no_retired_vocab() {
  local n
  n=$(q "select count(*) from entity_relationships where lower(relationship_type) in ('has_blob','part_of','controlled_by_app');")
  [ "$n" = "0" ] && ok "no retired relationship types remain" || bad "$n rows still use retired vocabulary (has_blob/part_of/controlled_by_app)"
}

check_orphan_blobs() {
  local n
  n=$(q "select count(*) from blobs b where not exists (select 1 from entity_relationships r where r.target_id = b.id or r.source_id = b.id);" 2>/dev/null)
  [ -z "$n" ] && { info "orphan-blob check skipped (schema differs)"; return 0; }
  [ "$n" = "0" ] && ok "no orphaned blobs" || info "$n blobs not referenced by an edge (may be expected post-ADR-013)"
}

check_server_down() {
  local c; c=$(http "$URL/health")
  [ "$c" != "200" ] && ok "server not serving (health=$c)" || bad "server still up — writers are not quiesced"
}

check_server_up()    { local c; c=$(http "$URL/health"); [ "$c" = "200" ] && ok "server healthy (200)" || bad "health=$c"; }
check_auth_enforced(){ local c; c=$(http "$URL/api/v1/mcp/tools"); [ "$c" = "401" ] || [ "$c" = "403" ] && ok "auth enforced on /mcp/tools (unauth=$c)" || bad "unauthenticated /api/v1/mcp/tools returned $c"; }
check_graph_rest_gone(){ local c; c=$(http "$URL/api/v1/graph/statistics"); [ "$c" = "404" ] && ok "graph REST removed (/graph/statistics=404, ADR-015)" || info "/graph/statistics=$c (expected 404 on >=v0.7.0)"; }
# ADR-004 interval edges: valid_from/valid_to present, version pins gone
check_interval_edges(){
  local cols; cols=$(q "PRAGMA table_info(entity_relationships);" | awk -F'|' '{print $2}' | tr '\n' ' ')
  case " $cols " in *" valid_from "*) ;; *) bad "entity_relationships lacks valid_from (ADR-004 migration not applied)"; return;; esac
  case " $cols " in *" valid_to "*) ;; *) bad "entity_relationships lacks valid_to"; return;; esac
  case " $cols " in *"_version "*) bad "entity_relationships still carries version pins: $cols"; return;; esac
  local nullfrom; nullfrom=$(q "select count(*) from entity_relationships where valid_from is null;")
  [ "$nullfrom" = "0" ] && ok "interval edges: valid_from/valid_to present, pins dropped, no null valid_from" || bad "$nullfrom edges have null valid_from"
}

check_db_unlocked() {
  local holders
  holders=$(lsof "$DB" 2>/dev/null | tail -n +2 | wc -l | tr -d ' ')
  [ "$holders" = "0" ] && ok "no process holding the database" || { bad "$holders process(es) still hold the database"; lsof "$DB" 2>/dev/null | tail -n +2 | awk '{print "        "$1" (pid "$2")"}' | head -5; }
}

check_tag() {
  local t; t=$(git -C "$AGENT_DIR/the-goodies-python" describe --tags 2>/dev/null || echo "none")
  info "the-goodies-python at: $t"
}

record_baseline() {
  mkdir -p "$(dirname "$BASE")"
  python3 - "$DB" "$BASE" <<'PY'
import sqlite3, sys, json, datetime
db, out = sys.argv[1], sys.argv[2]
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
g = lambda s: c.execute(s).fetchone()[0]
json.dump({
    "recorded_at": datetime.datetime.now().astimezone().isoformat(),
    "db": db,
    "entities": g("select count(*) from entities"),
    "relationships": g("select count(*) from entity_relationships"),
    "blobs": g("select count(*) from blobs"),
    "blob_bytes": g("select coalesce(sum(length(data)),0) from blobs"),
    "entity_types": dict(c.execute("select entity_type,count(*) from entities group by 1").fetchall()),
    "relationship_types": dict(c.execute("select relationship_type,count(*) from entity_relationships group by 1").fetchall()),
}, open(out, "w"), indent=2)
print(f"  baseline written: {out}")
PY
}

GATE="${1:-}"
echo
echo "=== gate: ${GATE:-<none>} · $(date '+%Y-%m-%d %H:%M:%S %Z') ==="

case "$GATE" in
  baseline)
    check_db_present || exit 1
    check_integrity; check_case upper; check_tag
    record_baseline
    check_counts_match_baseline; check_blob_bytes
    ;;
  rebaseline)
    # After real work (new entities/photos) re-record what "unchanged" means.
    check_db_present || exit 1
    check_integrity; check_case lower; check_interval_edges; check_tag
    record_baseline
    ;;
  quiesced)
    check_server_down; check_db_unlocked; check_integrity
    ;;
  migrated)
    check_integrity; check_counts_match_baseline; check_blob_bytes
    check_case lower; check_no_retired_vocab; check_interval_edges; check_orphan_blobs; check_tag
    ;;
  running)
    check_server_up; check_auth_enforced; check_graph_rest_gone
    check_integrity; check_counts_match_baseline; check_case lower; check_interval_edges
    ;;
  soak)
    check_server_up; check_auth_enforced; check_integrity
    check_case lower; check_no_retired_vocab; check_interval_edges; check_blob_bytes
    ;;
  *)
    echo "usage: $(basename "$0") {baseline|rebaseline|quiesced|migrated|running|soak}" >&2
    exit 2
    ;;
esac

echo
echo "--- $PASS passed, $FAIL failed ---"
[ "$FAIL" -eq 0 ] || { echo "STOP: do not proceed to the next step."; exit 1; }
echo "Gate clear."
