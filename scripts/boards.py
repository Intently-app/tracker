#!/usr/bin/env python3
"""Per-project boards for the tracker (Intently-app/tracker#281). gh CLI only, no other dependencies.

  boards.py new <slug> "<Name>" [--repos a,b]   label project:<slug> + a board copied from the Hub (fields, views)
  boards.py backfill [--apply]                   give every issue a project:* label (and `chore` to pipeline chores)
  boards.py sync [--apply]                       put each labelled issue on its board and on the Hub; chores off
                                                 every board; board Status mirrored to the Hub
  boards.py close-audit [--days 7] [--apply]     closed issues without a verified PR or a "Verified:" line get
                                                 the label needs:verify (flag only; nothing is reopened)

Without --apply nothing changes on GitHub; the commands print what they would do.
The project board is where agents set Status; the Hub mirrors it (one-way, board -> Hub) on every sync.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import board_items, gh, issues, labels_of, load_conf, save_conf  # noqa: E402

CHORE_TITLE = re.compile(r"^(Docs: update|Design: update the canvas|Changelog: one line|Article: draft|Check impact:)")
MIRRORED_FIELDS = ["Status", "Priority", "Size", "Quarter", "Blocked on", "Next step", "Code repo"]
VERIFY_MARK = re.compile(r"<!-- respite-verify v1 head=[0-9a-f]{40} issue=([A-Za-z0-9._/-]+#\d+) verdict=PASS -->")


def all_issues(repo):
    return issues(repo)  # paged to the end and checked; never truncated


def issues_everywhere(conf):
    """The tracker's issues plus those of every project that keeps its issues in its own (private) repo."""
    repos = [conf["repo"]] + sorted({p["issue_repo"] for p in conf["projects"] if p.get("issue_repo")})
    return [i for r in repos for i in all_issues(r)]


class Board:
    """A project's fields (name -> id, options) and items (issue url -> item)."""

    def __init__(self, owner, number):
        self.owner, self.number = owner, number
        view = gh("project", "view", str(number), "--owner", owner, "--format", "json")
        self.id = view["id"]
        self.fields = {}
        # A board holds at most 50 fields (GitHub limit), so 100 never truncates.
        for f in gh("project", "field-list", str(number), "--owner", owner, "--format", "json", "--limit", "100")["fields"]:
            self.fields[f["name"]] = {"id": f["id"], "type": f["type"],
                                      "options": {o["name"]: o["id"] for o in f.get("options", [])}}
        self.items = {}
        for it in board_items(owner, number):
            url = (it.get("content") or {}).get("url")
            if url:
                self.items[url] = it

    @staticmethod
    def value(item, field):
        # item-list exposes custom fields as lowercase keys ("next step", "code repo").
        v = item.get(field.lower())
        return v if v not in ("", None) else None

    def add(self, url):
        it = gh("project", "item-add", str(self.number), "--owner", self.owner, "--url", url, "--format", "json")
        self.items[url] = it
        return it

    def remove(self, url):
        gh("project", "item-delete", str(self.number), "--owner", self.owner, "--id", self.items[url]["id"], parse=False)
        del self.items[url]

    def set(self, url, field, value):
        f = self.fields.get(field)
        if not f or value is None:
            return False
        args = ["project", "item-edit", "--id", self.items[url]["id"], "--project-id", self.id, "--field-id", f["id"]]
        if f["options"]:
            if value not in f["options"]:
                return False
            args += ["--single-select-option-id", f["options"][value]]
        else:
            args += ["--text", str(value)]
        gh(*args, parse=False)
        return True


# --------------------------------------------------------------------------------------------------- new
def cmd_new(conf, slug, name, repos, apply):
    if any(p["slug"] == slug for p in conf["projects"]):
        sys.exit(f"project {slug} already exists in projects.json")
    label = f"project:{slug}"
    print(f"label {label}; board '{name}' copied from Hub #{conf['hub']}; linked to {conf['repo']}")
    if not apply:
        return
    gh("label", "create", label, "-R", conf["repo"], "--color", "BFD4F2", "--description", f"{name} project", "--force", parse=False)
    out = gh("project", "copy", str(conf["hub"]), "--source-owner", conf["owner"], "--target-owner", conf["owner"],
             "--title", name, "--format", "json")
    number = out["number"]
    gh("project", "link", str(number), "--owner", conf["owner"], "--repo", conf["repo"], parse=False, check=False)
    conf["projects"].append({"slug": slug, "name": name, "label": label, "board": number, "repos": repos,
                             "lifecycle": "active"})
    save_conf(conf)
    print(f"created board #{number}: https://github.com/users/{conf['owner']}/projects/{number}")


# ---------------------------------------------------------------------------------------------- backfill
def guess_project(issue, hub_item, conf):
    title = issue["title"]
    for p in conf["projects"]:  # the project's slug or name as a word in the title
        if re.search(rf"\b({re.escape(p['slug'])}|{re.escape(p['name'])})\b", title, re.I):
            return p["slug"]
    if hub_item and hub_item.get("project") == "Respite":
        return "respite"
    if hub_item and hub_item.get("project") == "Other":  # before the labels, "Other" on the Hub meant Hisab
        return "hisab"
    if CHORE_TITLE.match(title) or re.search(r"\b(respite|pawse|intently)\b", title, re.I):
        return "respite"
    lab = labels_of(issue)
    if lab & {"digest", "metrics-digest"} or any(l.startswith(("platform:", "area:")) for l in lab):
        return "respite"
    return None


def cmd_backfill(conf, apply):
    issues = all_issues(conf["repo"])
    hub = {(it.get("content") or {}).get("url"): it for it in board_items(conf["owner"], conf["hub"])}
    known = {p["slug"] for p in conf["projects"]}
    todo, unknown = [], []
    for i in issues:
        lab = labels_of(i)
        add = []
        if not any(l.startswith("project:") for l in lab):
            slug = guess_project(i, hub.get(i["url"]), conf)
            if slug in known:
                add.append(f"project:{slug}")
            elif i["state"] == "OPEN":
                unknown.append(i)
        if CHORE_TITLE.match(i["title"]) and "chore" not in lab:
            add.append("chore")
        if add:
            todo.append((i, add))
    for i, add in todo:
        print(f"#{i['number']:<4} +{' +'.join(add):<32} {i['title'][:80]}")
        if apply:
            gh("issue", "edit", str(i["number"]), "-R", conf["repo"], *sum([["--add-label", a] for a in add], []), parse=False)
    print(f"\n{len(todo)} issue(s) {'labelled' if apply else 'to label'}")
    if unknown:
        print("\nOpen issues with no project (label them by hand):")
        for i in unknown:
            print(f"  #{i['number']} {i['title']}")


# -------------------------------------------------------------------------------------------------- sync
def issue_values(issue):
    """The issue's org fields under the boards' field names (the issue field Stage is the boards' Status)."""
    out = {}
    for k, v in (issue.get("issue_fields") or {}).items():
        name = "Status" if k == "Stage" else k
        if name in MIRRORED_FIELDS and v not in (None, ""):
            out[name] = v
    return out


def cmd_sync(conf, apply):
    issues = issues_everywhere(conf)
    hub = Board(conf["owner"], conf["hub"])
    boards = {p["slug"]: Board(conf["owner"], p["board"]) for p in conf["projects"]}
    # The org Hub (tracker#415) shows org issue fields, which live on the issue: it only needs the item, no mirroring.
    org = conf["repo"].split("/")[0]
    org_hub = Board(org, conf["org_hub"]) if conf.get("org_hub") else None
    by_label = {p["label"]: p["slug"] for p in conf["projects"]}
    issue_repos = {p["slug"]: p["issue_repo"] for p in conf["projects"] if p.get("issue_repo") and p["issue_repo"] != conf["repo"]}
    stats = {"added": 0, "removed": 0, "mirrored": 0, "failed": 0}
    unlabelled = []

    def act(msg, fn, *a):
        print(("" if apply else "would: ") + msg)
        if apply:
            try:
                fn(*a)
            except RuntimeError as e:  # one bad item (e.g. an issue moved to another repo mid-run) must not stop the sync
                stats["failed"] += 1
                print(f"  WARN {e}")

    for i in issues:
        url, lab = i["url"], labels_of(i)
        chore = "chore" in lab
        want = {by_label[l] for l in lab if l in by_label}
        repo = "/".join(url.split("/")[3:5])
        want |= {s for s, r in issue_repos.items() if r == repo}  # a project's own issue repo: every issue is its
        if not want and not chore and i["state"] == "OPEN":
            unlabelled.append(i)
        for slug, b in boards.items():
            on = url in b.items
            if (slug in want and not chore) and not on:
                if i["state"] == "CLOSED" and url not in hub.items:
                    continue  # closed history that never was on the Hub stays off the new boards
                stats["added"] += 1
                print(("" if apply else "would: ") + f"add #{i['number']} to {slug}")
                if apply:
                    def add_with_fields(b=b, url=url, closed=i["state"] == "CLOSED"):
                        b.add(url)
                        src = hub.items.get(url) or {}
                        for f in MIRRORED_FIELDS:
                            b.set(url, f, Board.value(src, f))
                        if closed:
                            b.set(url, "Status", "Done")
                    try:
                        add_with_fields()
                    except RuntimeError as e:
                        stats["failed"] += 1
                        print(f"  WARN {e}")
            elif on and (chore or slug not in want):
                stats["removed"] += 1
                act(f"remove #{i['number']} from {slug} ({'chore' if chore else 'not ' + slug})", b.remove, url)
        if chore and url in hub.items:
            stats["removed"] += 1
            act(f"remove chore #{i['number']} from the Hub", hub.remove, url)
            continue
        if want and not chore and url not in hub.items and i["state"] == "OPEN":
            stats["added"] += 1
            act(f"add #{i['number']} to the Hub", hub.add, url)
        if org_hub and want and not chore and url not in org_hub.items and i["state"] == "OPEN":
            stats["added"] += 1
            act(f"add #{i['number']} to the org Hub", org_hub.add, url)
        src = issue_values(i)
        if src:  # the issue's org fields are the truth (tracker#415): copy them onto its user boards until those retire
            for b, where in [(boards[s], s) for s in sorted(want)] + [(hub, "Hub")]:
                if url not in b.items:
                    continue
                for f, v in src.items():
                    if Board.value(b.items[url], f) != v:
                        stats["mirrored"] += 1
                        act(f"{where} {f} of #{i['number']}: {Board.value(b.items[url], f)} -> {v} (from the issue)",
                            b.set, url, f, v)
            continue
        # no issue fields yet: mirror Status from the project board to the Hub, as before
        for slug in want:
            b = boards[slug]
            if url in b.items and url in hub.items:
                bs, hs = Board.value(b.items[url], "Status"), Board.value(hub.items[url], "Status")
                if bs and bs != hs:
                    stats["mirrored"] += 1
                    act(f"Hub Status of #{i['number']}: {hs} -> {bs} (from {slug})", hub.set, url, "Status", bs)
            break
    print(f"\n{stats['added']} add, {stats['removed']} remove, {stats['mirrored']} Status mirror, {stats['failed']} failed"
          f"{'' if apply else ' (dry run)'}")
    if unlabelled:
        print("\nOpen issues with no project:* label (run backfill or label by hand):")
        for i in unlabelled:
            print(f"  {i['url']} {i['title']}")


# -------------------------------------------------------------------------------------------- close-audit
def cmd_close_audit(conf, days, apply):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    q = """query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){issue(number:$n){
      comments(last:20){nodes{body}}
      timelineItems(itemTypes:[CLOSED_EVENT],last:1){nodes{...on ClosedEvent{closer{__typename
        ...on PullRequest{number repository{nameWithOwner} comments(last:50){nodes{body}}}}}}}}}}"""
    flagged = []
    repos = [conf["repo"]] + sorted({p["issue_repo"] for p in conf["projects"] if p.get("issue_repo")} - {conf["repo"]})
    for repo, i in ((r, i) for r in repos for i in all_issues(r)):
        owner, name = repo.split("/")
        if i["state"] != "CLOSED" or i["stateReason"] in ("NOT_PLANNED", "DUPLICATE"):
            continue
        if not i["closedAt"] or datetime.fromisoformat(i["closedAt"].replace("Z", "+00:00")) < since:
            continue
        lab = labels_of(i)
        if lab & {"chore", "docs:auto", "digest", "metrics-digest", "needs:verify"}:
            continue
        d = gh("api", "graphql", "-F", f"owner={owner}", "-F", f"name={name}", "-F", f"n={i['number']}", "-f", f"query={q}")
        issue = d["data"]["repository"]["issue"]
        closer = (issue["timelineItems"]["nodes"] or [{}])[0].get("closer") or {}
        ok, why = False, "closed by hand with no 'Verified:' line"
        if closer.get("__typename") == "PullRequest":
            ref = f"{repo}#{i['number']}"
            marks = [m for c in closer["comments"]["nodes"] for m in VERIFY_MARK.findall(c["body"])]
            ok = ref in marks
            why = f"closed by {closer['repository']['nameWithOwner']}#{closer['number']} with no verifier PASS for it"
        if not ok and any(re.search(r"^\**Verified:", c["body"], re.M) for c in issue["comments"]["nodes"]):
            ok = True
        if not ok:
            flagged.append((repo, i, why))
    for repo, i, why in flagged:
        print(f"{repo}#{i['number']:<4} {why}: {i['title'][:70]}")
        if apply:
            gh("issue", "edit", str(i["number"]), "-R", repo, "--add-label", "needs:verify", parse=False)
    print(f"\n{len(flagged)} closed issue(s) in the last {days} days {'flagged' if apply else 'to flag'} needs:verify")


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    apply = "--apply" in argv
    argv = [a for a in argv if a != "--apply"]
    conf = load_conf()
    cmd = argv[0]
    if cmd == "new" and len(argv) >= 3:
        repos = argv[argv.index("--repos") + 1].split(",") if "--repos" in argv else []
        cmd_new(conf, argv[1], argv[2], repos, apply)
    elif cmd == "backfill":
        cmd_backfill(conf, apply)
    elif cmd == "sync":
        cmd_sync(conf, apply)
    elif cmd == "close-audit":
        days = int(argv[argv.index("--days") + 1]) if "--days" in argv else 7
        cmd_close_audit(conf, days, apply)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
