"""Weekly digest of open tasks, grouped by what needs attention. Uses only the gh CLI.

Every open issue is read (paged to the end, never truncated). The digest opens with one line per project, so it
stays readable as projects are added; the per-section lists follow.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import issues, labels_of, load_conf  # noqa: E402
from hygiene import report as hygiene_report  # noqa: E402

repo = os.environ["REPO"]
conf = load_conf(private=False)
# The tracker plus every public project's own issue repo (tracker#416); each issue is tagged with its project.
repos = [repo] + sorted({p["issue_repo"] for p in conf["projects"] if p.get("issue_repo")} - {repo})
by_repo = {p["issue_repo"]: p["label"] for p in conf["projects"] if p.get("issue_repo")}
rows = []
for r in repos:
    for i in issues(r, states=("OPEN",)):
        if r in by_repo and by_repo[r] not in labels_of(i):
            i["labels"].append({"name": by_repo[r]})
        i["ref"] = "#" + str(i["number"]) if r == repo else f"{r}#{i['number']}"
        rows.append(i)
rows = [i for i in rows if not labels_of(i) & {"digest", "metrics-digest"}]
has = lambda i, n: n in labels_of(i)  # noqa: E731
stale_before = datetime.now(timezone.utc) - timedelta(days=14)
line = lambda i: f"- {i['ref']} {i['title']} ({(i['milestone'] or {}).get('title', 'no quarter')})"  # noqa: E731

print(f"{len(rows)} open tasks.\n")
print("## By project")
for p in conf["projects"]:
    mine = [i for i in rows if has(i, p["label"])]
    if p["lifecycle"] != "active":
        continue
    print(f"- **{p['name']}**: {len(mine)} open · needs:human {sum(has(i, 'needs:human') for i in mine)} · "
          f"blocked {sum(has(i, 'blocked') for i in mine)} · agent:ready {sum(has(i, 'agent:ready') for i in mine)}")
paused = [p["name"] for p in conf["projects"] if p["lifecycle"] == "paused"]
if paused:
    print(f"- Paused: {', '.join(paused)}")
print()
sections = [
    ("Waiting on you (needs:human)", [i for i in rows if has(i, "needs:human")]),
    ("Blocked", [i for i in rows if has(i, "blocked")]),
    ("Selected for an agent", [i for i in rows if has(i, "agent:ready")]),
    ("Open bugs", [i for i in rows if has(i, "bug")]),
    ("No update in 14 days", [i for i in rows if datetime.fromisoformat(i["updatedAt"].replace("Z", "+00:00")) < stale_before]),
]
for name, group in sections:
    print(f"## {name} ({len(group)})")
    print("\n".join(map(line, group)) or "- none")
    print()
print(hygiene_report(conf), end="")
