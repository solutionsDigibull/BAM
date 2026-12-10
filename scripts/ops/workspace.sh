#!/usr/bin/env bash
# BAM workspace lifecycle: audit, create temporary workspaces, reap expired ones.
# Rules live in docs/WORKSPACE-GOVERNANCE.md. Dry-run by default; nothing is deleted without --apply.
#
#   scripts/ops/workspace.sh audit                     # list violations; exit 1 if any
#   scripts/ops/workspace.sh new-tmp <purpose> [ttl_h] # make .workspace/tmp/<purpose>-<ts>/ with a lifecycle record (default ttl 24h)
#   scripts/ops/workspace.sh reap [--apply]            # remove expired tmp dirs and integrated, clean, idle worktrees
#
# Safety: state is preserved BEFORE removal (detached HEAD -> archive tag; staged+unstaged+untracked
# changes -> .workspace/recovery/snapshots/reaped-*). Only the sanctioned roots are ever reaped:
#   <canonical>/.workspace/tmp/   <canonical>/.claude/worktrees/
# Worktrees elsewhere (e.g. /dev/shm, /tmp, ~/.codex) are REPORTED by audit, never deleted here.
set -euo pipefail

ROOT="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
WS="$ROOT/.workspace"; TMP="$WS/tmp"; SNAP="$WS/recovery/snapshots"
WT_ROOT="$ROOT/.claude/worktrees"
IDLE_HOURS="${BAM_WT_IDLE_HOURS:-24}"
cmd="${1:-audit}"; shift || true
apply=0; [ "${1:-}" = "--apply" ] && apply=1
now=$(date +%s); viol=0
say() { printf '%s\n' "$*"; }
flag() { say "VIOLATION  $*"; viol=$((viol + 1)); }

worktrees() { git -C "$ROOT" worktree list --porcelain | awk '/^worktree /{p=substr($0,10)} /^HEAD /{h=$2} /^branch /{b=$2} /^detached/{b="(detached)"} /^$/{print p"\t"h"\t"b; b=""}'; }

preserve() { # path head branch -> keep everything that is not regenerable
  local path="$1" head="$2" br="$3" name out; name="$(basename "$path")"
  out="$SNAP/reaped-$(date +%Y%m%d-%H%M%S)-$name"; mkdir -p "$out"; chmod 700 "$out"
  [ "$br" = "(detached)" ] && git -C "$ROOT" tag -f "archive/wt-$name" "$head" >/dev/null
  if [ -d "$path" ] && [ -n "$(git -C "$path" status --porcelain 2>/dev/null)" ]; then
    git -C "$path" diff HEAD --binary > "$out/tracked-and-staged.patch" 2>/dev/null || true
    git -C "$path" ls-files --others --exclude-standard -z 2>/dev/null | tar --null -T - -czf "$out/untracked.tgz" -C "$path" 2>/dev/null || true
  fi
  say "  preserved -> ${out#"$ROOT"/}"
}

integrated() { # head is already contained in an integration ref (no fetch; local refs only)
  local head="$1" ref
  for ref in refs/remotes/origin/dev refs/remotes/upstream/dev refs/remotes/origin/main; do
    git -C "$ROOT" rev-parse -q --verify "$ref" >/dev/null && git -C "$ROOT" merge-base --is-ancestor "$head" "$ref" 2>/dev/null && return 0
  done; return 1
}

audit_or_reap() {
  local reap="$1"
  # 1. registry hygiene
  if [ "$reap" = 1 ] && [ "$apply" = 1 ]; then git -C "$ROOT" worktree prune -v; else
    git -C "$ROOT" worktree list --porcelain | awk '/^prunable/{f=1} END{exit !f}' && flag "prunable worktree registry entries (run: reap --apply)"; fi
  # 2. worktrees
  while IFS=$'\t' read -r path head br; do
    [ -n "$path" ] && [ "$path" != "$ROOT" ] || continue
    case "$path" in
      "$WT_ROOT"/*)
        [ -d "$path" ] || continue
        local gd idx_age; gd="$(git -C "$path" rev-parse --git-dir)"
        idx_age=$(( (now - $(stat -c %Y "$gd/index" 2>/dev/null || echo "$now")) / 3600 ))
        if [ "$reap" = 1 ] && integrated "$head" && [ "$idx_age" -ge "$IDLE_HOURS" ]; then
          say "REAPABLE   $path (integrated, idle ${idx_age}h)"
          if [ "$apply" = 1 ]; then preserve "$path" "$head" "$br"; git -C "$ROOT" worktree remove --force "$path" && say "  removed"; fi
        elif [ "$reap" = 0 ] && integrated "$head" && [ "$idx_age" -ge "$IDLE_HOURS" ]; then
          flag "integrated+idle worktree not reaped: $path (run: reap --apply)"
        fi;;
      "$TMP"/*) ;; # handled with the tmp workspaces below
      *) flag "worktree outside sanctioned root ($br): $path  -> move under .claude/worktrees/ or remove when its task ends";;
    esac
  done < <(worktrees)
  # 3. temporary workspaces
  mkdir -p "$TMP"
  local d
  for d in "$TMP"/*/; do
    [ -d "$d" ] || continue
    d="${d%/}"
    if [ ! -f "$d/.lifecycle" ]; then flag "tmp workspace without .lifecycle record: $d"; continue; fi
    local exp; exp="$(awk -F= '$1=="expires"{print $2}' "$d/.lifecycle")"
    if [ -n "$exp" ] && [ "$now" -ge "$exp" ]; then
      if [ "$reap" = 1 ]; then
        say "EXPIRED    $d"
        if [ "$apply" = 1 ]; then
          if [ -e "$d/.git" ]; then # a worktree: preserve, then unregister it properly
            preserve "$d" "$(git -C "$d" rev-parse HEAD)" "$(git -C "$d" symbolic-ref -q HEAD || echo '(detached)')"
            git -C "$ROOT" worktree remove --force "$d" && say "  removed worktree"
          else rm -r -- "${d:?}" && say "  removed"; fi # plain scratch is disposable by definition
        fi
      else flag "expired tmp workspace: $d (run: reap --apply)"; fi
    fi
  done
}

case "$cmd" in
  new-tmp)
    purpose="${1:?usage: new-tmp <purpose> [ttl_hours]}"; ttl="${2:-24}"
    case "$purpose" in *[!A-Za-z0-9._-]*|"") echo "purpose must match [A-Za-z0-9._-]+" >&2; exit 2;; esac
    dir="$TMP/$purpose-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$dir"
    printf 'purpose=%s\nowner=%s\ncreated=%s\nexpires=%s\n' "$purpose" "${BAM_AGENT_ID:-${USER:-unknown}}" "$now" "$((now + ttl * 3600))" > "$dir/.lifecycle"
    say "$dir";;
  audit)
    audit_or_reap 0
    # 4. BAM-looking directories outside the canonical workspace (names only; content checks are manual)
    while IFS= read -r p; do
      [ -n "$p" ] || continue
      case "$p" in "$ROOT"|"$ROOT"/*) continue;; esac
      grep -qxF "$p" "$ROOT/scripts/ops/workspace-allowlist.txt" 2>/dev/null || flag "BAM-named directory outside canonical workspace: $p"
    done < <(find "$HOME" /tmp /dev/shm -maxdepth 3 -type d \( -iname '*bam*' -o -iname '*bullm*' -o -iname 'cubesandbox*' \) \
               -not -path '*/node_modules/*' -not -path "$HOME/.cache/*" -not -path "$HOME/.local/share/Trash/*" \
               -not -path "$HOME/.claude*/projects/*" -not -path "$HOME/.codex/automations/*" -not -path "$HOME/.pi/*" 2>/dev/null)
    # 4b. scheduled agent automations that mention BAM must be bounded (COUNT/UNTIL) or paused
    for f in "$HOME"/.codex/automations/*/automation.toml; do
      [ -f "$f" ] || continue
      grep -qiE 'bam|sbam' "$f" || continue
      grep -q '^status = "ACTIVE"' "$f" || continue
      grep -qE '^rrule = .*(COUNT|UNTIL)=' "$f" || flag "unbounded ACTIVE automation mentioning BAM (add COUNT/UNTIL or pause): $f"
    done
    # 5. protected state must not be group/world accessible
    [ -d "$WS" ] && [ "$(stat -c %a "$WS")" != 700 ] && flag ".workspace is not mode 700"
    [ -d "$WS/state" ] && [ "$(stat -c %a "$WS/state")" != 700 ] && flag ".workspace/state is not mode 700"
    [ "$viol" -eq 0 ] && say "OK: no workspace violations" || { say "$viol violation(s)"; exit 1; };;
  reap) audit_or_reap 1; [ "$apply" = 1 ] || say "(dry run: pass --apply to act)";;
  *) sed -n '2,12p' "$0"; exit 2;;
esac
