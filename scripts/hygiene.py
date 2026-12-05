#!/usr/bin/env python3
"""Keep each project's open issues small and current (Intently-app/tracker#418).

  hygiene.py icebox [--days 60] [--slug S] [--apply]   P3 issues (or ones with no Priority) untouched for --days:
                                                       listed; with --apply closed as not planned, labelled icebox,
                                                       with a comment saying how to bring one back (reopen it)
  hygiene.py stale-state [--slug S]                    issues whose "## State" section is older than their newest
                                                       comment, or with 15+ comments and no State section
  hygiene.py report                                    both lists as markdown, for the weekly digest (no changes)

Skipped everywhere: chores and digests, and issues that are selected (agent:ready), blocked, or at Stage In progress
or Blocked. Only active projects. HUB_PUBLIC_ONLY=1 leaves private projects out.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import _pace, gh, issues, labels_of, load_conf  # noqa: E402

SKIP_LABELS = {"chore", "digest", "metrics-digest", "agent:ready", "blocked"}
BUSY = {"In progress", "Blocked"}
STATE_DATE = re.compile(r"^##\s*State\s*\n+_?Updated (\d{4}-\d{2}-\d{2})", re.M)
LONG_THREAD = 15


def day(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def candidates(conf, slug=None):
    """(project, repo, issue) for every open issue of every active project that hygiene may look at."""
    for p in conf["projects"]:
        if p.get("lifecycle", "active") != "active" or (slug and p["slug"] != slug):
            continue
        repo = p.get("issue_repo") or conf["repo"]
        labels = None if p.get("issue_repo") else [p["label"]]
        for i in issues(repo, states=("OPEN",), labels=labels, with_body=True):
            if labels_of(i) & SKIP_LABELS or i["issue_fields"].get("Stage") in BUSY:
                continue
            yield p, repo, i


def icebox(conf, days=60, slug=None):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return [(p, r, i) for p, r, i in candidates(conf, slug)
            if i["issue_fields"].get("Priority") in (None, "P3") and day(i["updatedAt"]) < cutoff]


def stale_state(conf, slug=None):
    out = []
    for p, r, i in candidates(conf, slug):
        m = STATE_DATE.search(i.get("body") or "")
        if m and i["lastCommentAt"] and i["lastCommentAt"][:10] > m.group(1):
            out.append((p, r, i, f"State {m.group(1)}, last comment {i['lastCommentAt'][:10]}"))
        elif not m and i["comments"] >= LONG_THREAD:
            out.append((p, r, i, f"{i['comments']} comments, no ## State section"))
    return out


def ref(repo, i):
    return f"{repo}#{i['number']}"


def report(conf):
    ice, stale = icebox(conf), stale_state(conf)
    lines = [f"## Icebox candidates ({len(ice)})",
             "_P3 or no Priority, no update in 60 days. Nothing is closed: `python3 scripts/hygiene.py icebox --apply` "
             "closes them as not planned (label `icebox`); reopen any to bring it back._"]
    lines += [f"- {ref(r, i)} {i['title']} (updated {i['updatedAt'][:10]})" for _, r, i in ice] or ["- none"]
    lines += ["", f"## State to refresh ({len(stale)})",
              "_The next agent to touch one rewrites its `## State` section (runbooks/start-work.md)._"]
    lines += [f"- {ref(r, i)} {i['title']} ({why})" for _, r, i, why in stale] or ["- none"]
    return "\n".join(lines) + "\n"


def apply_icebox(rows):
    for p, repo, i in rows:
        _pace()
        gh("label", "create", "icebox", "-R", repo, "--color", "C5DEF5", "--force",
           "--description", "Closed as not planned by hygiene.py; reopen to bring it back", parse=False)
        _pace()
        gh("issue", "edit", str(i["number"]), "-R", repo, "--add-label", "icebox", parse=False)
        _pace()
        gh("issue", "close", str(i["number"]), "-R", repo, "--reason", "not planned", "--comment",
           f"Iceboxed by hygiene.py (Intently-app/tracker#418): Priority {i['issue_fields'].get('Priority') or 'none'}, "
           f"no update since {i['updatedAt'][:10]}. Reopen it to bring it back; its fields and history are kept.",
           parse=False)
        print(f"iceboxed {ref(repo, i)}")


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    conf = load_conf()
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d  # noqa: E731
    slug = opt("--slug")
    if argv[0] == "icebox":
        rows = icebox(conf, int(opt("--days", 60)), slug)
        for _, r, i in rows:
            print(f"{'' if '--apply' in argv else 'would: '}icebox {ref(r, i)} (updated {i['updatedAt'][:10]}, "
                  f"Priority {i['issue_fields'].get('Priority') or 'none'}) {i['title'][:70]}")
        if "--apply" in argv:
            apply_icebox(rows)
        print(f"\n{len(rows)} issue(s) {'iceboxed' if '--apply' in argv else 'to icebox'}")
    elif argv[0] == "stale-state":
        rows = stale_state(conf, slug)
        for _, r, i, why in rows:
            print(f"{ref(r, i)} ({why}) {i['title'][:70]}")
        print(f"\n{len(rows)} issue(s) need their ## State refreshed")
    elif argv[0] == "report":
        print(report(conf), end="")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
