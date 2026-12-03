#!/usr/bin/env python3
"""Copy board field values onto org issue fields (Intently-app/tracker#415). One-off, safe to re-run.

  backfill_fields.py [--apply] [--closed]

For every open issue of every project (and closed ones with --closed), the source is the project's board, then the
Hub: Status -> Stage, Priority, Size, Quarter (else the milestone), Next step, Blocked on, Code repo. Only fields
that differ are written; a value the issue already has and the boards lack is kept. Without --apply it prints what
it would write. Afterwards it re-reads every issue and reports mismatches; exit 1 if any remain.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import board_items, issues, labels_of, load_conf, org_fields, set_issue_fields  # noqa: E402

MAP = {"status": "Stage", "priority": "Priority", "size": "Size", "quarter": "Quarter",
       "next step": "Next step", "blocked on": "Blocked on", "code repo": "Code repo"}
SKIP = {"chore", "digest", "metrics-digest"}


def wanted(issue, sources, fields):
    out = {}
    for src in sources:
        item = src.get(issue["url"])
        if not item:
            continue
        for key, name in MAP.items():
            v = item.get(key)
            if name not in out and v not in (None, "") and name in fields:
                out[name] = v
    if "Quarter" not in out and issue.get("milestone") and issue["milestone"]["title"] in fields["Quarter"]["options"]:
        out["Quarter"] = issue["milestone"]["title"]
    if issue["state"] == "CLOSED":
        out["Stage"] = "Done"
    return out


def plan(conf, fields, closed):
    states = ("OPEN", "CLOSED") if closed else ("OPEN",)
    hub = {(it.get("content") or {}).get("url"): it for it in board_items(conf["owner"], conf["hub"])}
    todo, bad = [], []
    for p in conf["projects"]:
        repo = p.get("issue_repo") or conf["repo"]
        labels = None if p.get("issue_repo") else [p["label"]]
        board = {(it.get("content") or {}).get("url"): it for it in board_items(conf["owner"], p["board"])}
        for i in issues(repo, states=states, labels=labels):
            if labels_of(i) & SKIP:
                continue
            want = wanted(i, [board, hub], fields)
            for name, v in list(want.items()):
                if fields[name]["options"] and v not in fields[name]["options"]:
                    bad.append(f"{repo}#{i['number']}: {name}={v!r} is not an option")
                    del want[name]
            diff = {k: v for k, v in want.items() if str(i["issue_fields"].get(k)) != str(v)}
            if diff:
                todo.append((repo, i, diff))
    return todo, bad


def main(argv):
    apply, closed = "--apply" in argv, "--closed" in argv
    conf = load_conf()
    org = conf["repo"].split("/")[0]
    fields = org_fields(org)
    todo, bad = plan(conf, fields, closed)
    for repo, i, diff in todo:
        print(f"{'' if apply else 'would: '}{repo}#{i['number']}: " + ", ".join(f"{k}={v}" for k, v in diff.items()))
        if apply:
            try:
                set_issue_fields(repo, i["number"], diff, fields)
            except (RuntimeError, ValueError) as e:
                print(f"  WARN {e}")
    for b in bad:
        print(f"skip: {b}")
    print(f"\n{len(todo)} issue(s) {'updated' if apply else 'to update'}, {len(bad)} value(s) with no matching option")
    if apply:
        left, _ = plan(conf, fields, closed)
        print(f"re-read: {len(left)} issue(s) still differ from the boards")
        for repo, i, diff in left[:20]:
            print(f"  {repo}#{i['number']}: {diff}")
        sys.exit(1 if left else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
