#!/bin/bash
# Finish Phase 2 (Intently-app/tracker#416): move Respite's open issues to Intently-app/respite-tracker.
#
#   bash migrations/respite.sh            asks before every step
#   bash migrations/respite.sh --yes      no questions
#   bash migrations/respite.sh --from 3   start at step 3 (after a stop; every step is safe to run again)
#
# Run it from a clone of Intently-app/tracker, signed in to gh as the owner. Steps:
#   1. merge the six .github/ PRs that let CI close issues in any repo (and qiraat#51)
#   2. move Respite's issues: dry run, then the real run (scripts/migrate_project.py; journal + --resume)
#   3. merge respite-docs#168 (dashboard, verifier, gate Stage=Done) with gate.sh, as every respite-docs PR
#   4. reinstall the local CI so the nightly jobs and gate.sh run respite-docs main as merged in step 3
#   5. point the org Hub's Respite view at the new repo
#   6. record the move in the tracker (projects.json, migrations/respite.json) through a PR, then merge it
#   7. check: no Respite issue left in the tracker, state.py, registry check
# Nothing here deletes anything. Logs: state/respite-*.log.
set -euo pipefail

TRACKER=$(cd "$(dirname "$0")/.." && pwd)
DOCS_CHECKOUT=${LOCAL_CI_CHECKOUT_RESPITE_DOCS:-$HOME/MyLab/WellbeingApps/Respite/respite-docs}
INSTALLED_CI="$HOME/Library/Application Support/respite-ci/local-ci"
TARGET=Intently-app/respite-tracker
LOGS="$TRACKER/state"
YES=0; FROM=1
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1 ;;
    --from) FROM=$2; shift ;;
    *) echo "usage: bash migrations/respite.sh [--yes] [--from N]"; exit 2 ;;
  esac
  shift
done

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
say() { printf '  %s\n' "$*"; }
die() { printf '\n\033[31mstopped:\033[0m %s\n' "$*"; exit 1; }
ask() { # ask "question" -> 0 for yes
  [ "$YES" = 1 ] && return 0
  local a; read -r -p "  $1 [y/N] " a; [[ "$a" =~ ^[Yy] ]]
}
# With no keyboard (a "!" command in an agent session, cron, a pipe) every question would read as "no".
if [ "$YES" != 1 ] && [ ! -t 0 ]; then
  echo "This script asks before each step, but nothing can answer here (no terminal on stdin)."
  echo "Run it in your own terminal:   cd $(cd "$(dirname "$0")/.." && pwd) && bash migrations/respite.sh"
  echo "or, to run every step without questions:   bash migrations/respite.sh --yes"
  exit 2
fi
step() { [ "$1" -ge "$FROM" ]; }

mkdir -p "$LOGS"
cd "$TRACKER"
gh auth status >/dev/null 2>&1 || die "gh is not signed in (gh auth login)"
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "the tracker clone is not on main ($(git rev-parse --abbrev-ref HEAD))"
git pull -q --ff-only || die "could not fast-forward the tracker clone"
[ -d "$DOCS_CHECKOUT/.git" ] || die "no respite-docs checkout at $DOCS_CHECKOUT (set LOCAL_CI_CHECKOUT_RESPITE_DOCS)"

# ------------------------------------------------------------------------------------------------ 1
if step 1; then
  bold "1. Merge the .github/ PRs (CI closes issues in any repo; Qira'at's issue forms and PR check)"
  PRS="respite-api#22 ThinkFast-Android#34 ThinkFast-iOS#35 intently-extension#25 respite-docs#169 qiraat#51"
  for ref in $PRS; do
    repo=${ref%#*}; n=${ref#*#}
    st=$(gh pr view "$n" -R "Intently-app/$repo" --json state,title --jq '"\(.state)\t\(.title)"')
    say "$ref  $st"
  done
  if ask "Merge the open ones (squash, delete branch)?"; then
    for ref in $PRS; do
      repo=${ref%#*}; n=${ref#*#}
      [ "$(gh pr view "$n" -R "Intently-app/$repo" --json state --jq .state)" = OPEN ] || continue
      if gh pr merge "$n" -R "Intently-app/$repo" --squash --delete-branch >/dev/null 2>&1; then
        say "merged $ref"
      elif gh pr merge "$n" -R "Intently-app/$repo" --squash --delete-branch --auto >/dev/null 2>&1; then
        say "$ref: checks still running; set to merge itself when they pass"
      else
        say "$ref: GitHub refused the merge (a required check or rule). Open it and merge by hand:"
        say "  gh pr view $n -R Intently-app/$repo --web"
      fi
    done
  else
    say "skipped"
  fi
fi

# ------------------------------------------------------------------------------------------------ 2
if step 2; then
  bold "2. Move Respite's open issues: Intently-app/tracker -> $TARGET"
  left() { gh issue list -R Intently-app/tracker --label project:respite --state open --limit 500 --json number --jq length; }
  run_move() { # --apply | --resume
    python3 -u scripts/migrate_project.py respite --to "$TARGET" "$1" 2>&1 | tee "$LOGS/respite-migrate$1.log" |
      grep -E "^(moved|rewrote|re-linked|wrote|resuming)|PROBLEM|problem" | sed 's/^/  /' || true
    grep -q "; 0 problem(s)" "$LOGS/respite-migrate$1.log" ||
      die "the move reported problems or stopped; read $LOGS/respite-migrate$1.log, then run: bash migrations/respite.sh --from 2"
  }
  # A journal means an earlier run moved issues: finish them (restore, verify) even when none are left to move.
  if [ -f "$LOGS/migrate-respite.json" ] && ! grep -q "; 0 problem(s)" "$LOGS/respite-migrate--resume.log" 2>/dev/null; then
    say "an earlier run moved issues; finishing and checking them (--resume)"
    run_move --resume
  fi
  if [ "$(left)" = 0 ]; then
    say "all moved: no open project:respite issue left in the tracker"
  else
    if [ "$(left)" != 0 ]; then
      say "dry run (nothing changes) -> $LOGS/respite-dry.log"
      python3 scripts/migrate_project.py respite --to "$TARGET" > "$LOGS/respite-dry.log" 2>&1 || die "dry run failed; see $LOGS/respite-dry.log"
      head -1 "$LOGS/respite-dry.log" | sed 's/^/  /'
      say "$(grep -c ' refs #' "$LOGS/respite-dry.log") issue(s) have bare #N references; GitHub keeps them pointing where they"
      say "pointed, and the script restores text like 'Roadmap gap #3' and 'board #7'."
      say "Open PRs in Respite's code repos that name a moved issue get the new reference (and need a fresh verifier run)."
      ask "Move them now? (about 90 transfers plus restoring boards and links; roughly 20-40 minutes)" ||
        die "not moved; nothing after this step makes sense without it"
      say "running (Ctrl-C is safe: run this script again with --from 2)"
      run_move --apply
    fi
  fi
fi

# ------------------------------------------------------------------------------------------------ 3
if step 3; then
  bold "3. Merge respite-docs#168 with gate.sh (dashboard and verifier use $TARGET; gate sets Stage=Done)"
  st=$(gh pr view 168 -R Intently-app/respite-docs --json state --jq .state)
  if [ "$st" = MERGED ]; then
    say "already merged"
  elif ask "Run gate.sh respite-docs 168? (runs respite-docs' checks, then merges; a few minutes)"; then
    GATE="$INSTALLED_CI/gate.sh"; [ -f "$GATE" ] || GATE="$DOCS_CHECKOUT/scripts/local-ci/gate.sh"
    bash "$GATE" respite-docs 168 2>&1 | tee "$LOGS/respite-gate-168.log" | tail -15 ||
      die "gate.sh did not merge it; see $LOGS/respite-gate-168.log"
  else
    say "skipped (the docs dashboard keeps reading the tracker until this merges)"
  fi
fi

# ------------------------------------------------------------------------------------------------ 4
if step 4; then
  bold "4. Reinstall the local CI from respite-docs main (the nightly jobs run an installed copy)"
  if ask "Reinstall the launchd jobs from a fresh copy of respite-docs main?"; then
    git -C "$DOCS_CHECKOUT" fetch -q origin
    WT=$(mktemp -d "${TMPDIR:-/tmp}/respite-docs-main.XXXXXX"); rmdir "$WT"
    git -C "$DOCS_CHECKOUT" worktree add -q --detach "$WT" origin/main
    bash "$WT/scripts/local-ci/install-launchd.sh" 2>&1 | tail -6 | sed 's/^/  /'
    git -C "$DOCS_CHECKOUT" worktree remove --force "$WT"
    grep -q issue_set_done "$INSTALLED_CI/lib.sh" && say "installed copy has issue_set_done (Stage=Done in any repo)" ||
      say "note: the installed copy has no issue_set_done yet (respite-docs#168 not merged?)"
  else
    say "skipped"
  fi
fi

# ------------------------------------------------------------------------------------------------ 5
if step 5; then
  bold "5. Point the org Hub's Respite view at $TARGET"
  VID=$(gh api graphql -f query='{organization(login:"Intently-app"){projectV2(number:1){views(first:30){nodes{id name}}}}}' \
        --jq '.data.organization.projectV2.views.nodes[] | select(.name=="Respite") | .id')
  [ -n "$VID" ] || die "no view named Respite on the org Hub"
  gh api graphql -F v="$VID" -f query="mutation(\$v:ID!){updateProjectV2View(input:{viewId:\$v,filter:\"is:open repo:$TARGET\"}){projectV2View{filter}}}" \
    --jq '.data.updateProjectV2View.projectV2View.filter' | sed 's/^/  filter: /'
fi

# ------------------------------------------------------------------------------------------------ 6
if step 6; then
  bold "6. Record the move in the tracker (projects.json issue_repo, migrations/respite.json)"
  if git diff --quiet -- projects.json && [ -z "$(git status --porcelain -- migrations/respite.json migrations/respite.sh)" ]; then
    say "nothing to record (already on main?)"
  elif ask "Commit, open a PR and merge it once its check passes?"; then
    BR=respite-moved-$(date +%Y%m%d%H%M)
    git switch -q -c "$BR"
    git add projects.json migrations/respite.json migrations/respite.sh
    git commit -q -m "Respite's issues now live in $TARGET

migrations/respite.sh moved them (scripts/migrate_project.py); mapping in
migrations/respite.json; issue_repo set in projects.json.

Part of Intently-app/tracker#416"
    git push -q -u origin "$BR"
    URL=$(gh pr create -R Intently-app/tracker --base main --head "$BR" --title "Respite's issues now live in $TARGET" \
      --body "Recorded by \`migrations/respite.sh\`: \`issue_repo\` in projects.json, the old -> new mapping in \`migrations/respite.json\`. Part of Intently-app/tracker#416")
    say "$URL"
    sleep 15
    gh pr checks "$BR" -R Intently-app/tracker --watch --interval 10 >/dev/null 2>&1 || die "the registry check failed on $URL"
    gh pr merge "$BR" -R Intently-app/tracker --squash --delete-branch
    git switch -q main && git pull -q --ff-only
    say "merged"
  else
    say "skipped (projects.json still has Respite's issues in the tracker until this is on main)"
  fi
fi

# ------------------------------------------------------------------------------------------------ 7
if step 7; then
  bold "7. Check"
  left=$(gh issue list -R Intently-app/tracker --label project:respite --state open --json number --jq length)
  say "open project:respite issues left in the tracker: $left (want 0)"
  python3 scripts/state.py respite | sed -n 1,3p | sed 's/^/  /'
  HUB_PUBLIC_ONLY=1 python3 scripts/registry_check.py | tail -1 | sed 's/^/  registry: /'
  bold "Done. Tell the agent \"Respite is moved\" so it closes out tracker#416 (or paste the lines above)."
fi
