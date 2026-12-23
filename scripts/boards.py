#!/usr/bin/env python3
"""The org Hub and the projects' issue repos (Intently-app/tracker#281, #416, #417). gh CLI only.

  boards.py new <slug> "<Name>" [--repos a,b] [--issue-repo owner/repo] [--private] [--apply]
        onboard a project: its issue repo (created if missing; default Intently-app/<slug>-tracker, public), the
        label project:<slug> there, the Hub workflow (.github/workflows/hub.yml), a view on the org Hub and the
        registry entry (projects.json, or the private registry with --private)
  boards.py lifecycle <slug> active|paused|archived [--apply]
        pause or archive a project (or make it active again): sets lifecycle in projects.json and switches its issue
        repo's Hub workflow off (paused, archived) or on (active). Paused and archived projects cost nothing: not
        reconciled, no hygiene, one "Paused" line in the portfolio and digest; archived ones are left out entirely
  boards.py sync [--apply]
        reconcile the org Hub with the issue repos: every open issue that is not a chore is on it, chores are not.
        Fields live on the issues (org issue fields), so nothing is mirrored. Issue events keep the Hub current
        (Intently-app/.github hub-issue.yml); this catches what an event missed.
  boards.py close-merged [--days 2] [--apply]
        close the open issues that pull requests merged in the last days say they close ("Closes owner/repo#n"), for
        the projects whose own repos don't do it (no "closer" in the registry: Hisab's code repos are private, and
        nothing there closes an issue in another repo, tracker#444). Only the project's own issues, and not one that
        was reopened after the merge, still has open sub-issues or is an owner's step (needs:human); a pull request
        that was reverted closes nothing
  boards.py close-audit [--days 7] [--apply]
        closed issues without a verified PR or a "Verified:" line get the label needs:verify (flag only)

Without --apply nothing changes on GitHub. HUB_PUBLIC_ONLY=1 leaves private projects out (for public Actions logs).
"""
import base64
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import board_items, closing_refs, gh, issues, labels_of, load_conf, reverted, save_conf, verify_marks  # noqa: E402

SKIP = {"chore", "digest", "metrics-digest"}
HUB_CALLER = """# Keeps this repo's issues on the org Hub and their Stage in step (Intently-app/tracker#417).
name: Hub
on:
  issues: {types: [opened, reopened, closed, labeled, transferred]}
permissions: {issues: read}
jobs:
  hub:
    uses: Intently-app/.github/.github/workflows/hub-issue.yml@main
    secrets: inherit
"""


_public = {}


def public_repo(repo):
    if repo not in _public:
        _public[repo] = gh("repo", "view", repo, "--json", "visibility", check=False) == {"visibility": "PUBLIC"}
    return _public[repo]


def all_issues(repo):
    return issues(repo)  # paged to the end and checked; never truncated


def project_repos(conf):
    """{issue repo: project or None (the tracker: membership by label)} for every active project (paused and
    archived projects cost nothing: tracker#418)."""
    out = {conf["repo"]: None}
    for p in conf["projects"]:
        if p.get("lifecycle", "active") == "active" and p.get("issue_repo") and p["issue_repo"] != conf["repo"]:
            out[p["issue_repo"]] = p
    return out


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

    def archive(self, url):
        q = "mutation($p:ID!,$i:ID!){archiveProjectV2Item(input:{projectId:$p,itemId:$i}){item{id}}}"
        gh("api", "graphql", "-F", f"p={self.id}", "-F", f"i={self.items[url]['id']}", "-f", f"query={q}", parse=False)
        self.items[url]["archived"] = True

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
def cmd_new(conf, slug, name, repos, issue_repo, private, apply):
    if any(p["slug"] == slug for p in conf["projects"]):
        sys.exit(f"project {slug} already exists in the registry")
    org = conf["repo"].split("/")[0]
    issue_repo = issue_repo or f"{org}/{slug}-tracker"
    label = f"project:{slug}"
    exists = gh("repo", "view", issue_repo, "--json", "name", check=False) not in ("", None)
    plan = [f"{'use' if exists else 'create'} {'private' if private else 'public'} issue repo {issue_repo}",
            f"label {label} in {issue_repo}", f"add .github/workflows/hub.yml to {issue_repo}",
            f"view '{name}' on the org Hub (filter repo:{issue_repo})",
            f"registry entry in {'the private registry (by hand: print below)' if private else 'projects.json'}"]
    for line in plan:
        print(("" if apply else "would: ") + line)
    entry = {"slug": slug, "name": name, "label": label, "issue_repo": issue_repo, "repos": repos, "lifecycle": "active"}
    if not apply:
        return
    if not exists:
        gh("repo", "create", issue_repo, "--private" if private else "--public", "--add-readme",
           "--description", f"{name}'s tasks: one issue per task. Protocol: {conf['repo']} AGENTS.md", parse=False)
    gh("repo", "edit", issue_repo, "--enable-issues", parse=False)
    gh("label", "create", label, "-R", issue_repo, "--color", "BFD4F2", "--description", f"{name} project", "--force", parse=False)
    have = gh("api", f"repos/{issue_repo}/contents/.github/workflows/hub.yml", check=False)
    if not have:
        gh("api", "-X", "PUT", f"repos/{issue_repo}/contents/.github/workflows/hub.yml",
           "-f", f"message=Hub workflow: issues on the org Hub, Stage in step ({conf['repo']}#417)",
           "-f", f"content={base64.b64encode(HUB_CALLER.encode()).decode()}", parse=False)
    if conf.get("org_hub"):
        q = 'query($o:String!,$n:Int!){organization(login:$o){projectV2(number:$n){id}}}'
        pid = gh("api", "graphql", "-F", f"o={org}", "-F", f"n={conf['org_hub']}", "-f", f"query={q}")["data"]["organization"]["projectV2"]["id"]
        m = 'mutation($p:ID!,$n:String!){createProjectV2View(input:{projectId:$p,name:$n,layout:TABLE_LAYOUT}){projectV2View{id}}}'
        vid = gh("api", "graphql", "-F", f"p={pid}", "-F", f"n={name}", "-f", f"query={m}")["data"]["createProjectV2View"]["projectV2View"]["id"]
        u = 'mutation($v:ID!,$f:String!){updateProjectV2View(input:{viewId:$v,filter:$f}){projectV2View{id}}}'
        gh("api", "graphql", "-F", f"v={vid}", "-F", f"f=is:open repo:{issue_repo}", "-f", f"query={u}", parse=False)
    if private:
        import json
        print("add this to projects.private.json in the private registry:\n" + json.dumps(entry, indent=2))
    else:
        conf["projects"].append(entry)
        save_conf(conf)
        print(f"registered {slug} in projects.json; issues: https://github.com/{issue_repo}/issues")


# --------------------------------------------------------------------------------------------- lifecycle
def cmd_lifecycle(conf, slug, state, apply):
    from hublib import LIFECYCLES, project
    if state not in LIFECYCLES:
        sys.exit(f"lifecycle must be one of {', '.join(LIFECYCLES)}")
    p = project(conf, slug)
    repo = p.get("issue_repo")
    own_repo = repo and repo != conf["repo"]  # the tracker's workflow serves every project left there: never switched off
    wf = "enable" if state == "active" else "disable"
    plan = [f"{slug}: lifecycle {p['lifecycle']} -> {state}"]
    if own_repo:
        plan.append(f"{wf} the Hub workflow in {repo}")
    for line in plan:
        print(("" if apply else "would: ") + line)
    if not apply:
        return
    if own_repo:
        gh("workflow", wf, "hub.yml", "-R", repo, parse=False, check=False)
    if p.get("private"):
        print(f'set "lifecycle": "{state}" for {slug} in the private registry by hand')
        return
    p["lifecycle"] = state
    save_conf(conf)
    print(f"projects.json: {slug} is {state}; commit it through a PR")


# -------------------------------------------------------------------------------------------------- sync
def cmd_sync(conf, apply, archive_days=14):
    """Every open, non-chore issue of every active project is on the org Hub; chores are not; an item whose issue or
    PR closed more than archive_days ago is archived (still on the Hub, out of its views; can be restored)."""
    if not conf.get("org_hub"):
        sys.exit("projects.json has no org_hub")
    org = conf["repo"].split("/")[0]
    hub = Board(org, conf["org_hub"])
    labels = {p["label"] for p in conf["projects"] if p.get("lifecycle", "active") == "active"}
    inactive = {p["label"] for p in conf["projects"]} - labels
    stats = {"added": 0, "removed": 0, "archived": 0, "failed": 0}
    unlabelled = []

    def act(msg, fn, *a):
        print(("" if apply else "would: ") + msg)
        if apply:
            try:
                fn(*a)
            except RuntimeError as e:  # one bad item must not stop the run
                stats["failed"] += 1
                print(f"  WARN {e}")

    for repo, p in project_repos(conf).items():
        for i in issues(repo, states=("OPEN",)):
            url, lab = i["url"], labels_of(i)
            ref = f"{repo}#{i['number']}"
            if lab & SKIP:
                if url in hub.items:
                    stats["removed"] += 1
                    act(f"remove {ref} from the Hub ({', '.join(sorted(lab & SKIP))})", hub.remove, url)
                continue
            if p is None and not lab & labels:
                if not lab & inactive:  # a paused or archived project's issue in the tracker: left alone
                    unlabelled.append(ref)
                continue
            if url not in hub.items:
                stats["added"] += 1
                act(f"add {ref} to the Hub", hub.add, url)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=archive_days)).isoformat().replace("+00:00", "Z")
    for url, it in list(hub.items.items()):
        c = it.get("content") or {}
        if not it.get("archived") and c.get("state") in ("CLOSED", "MERGED") and (c.get("closedAt") or "Z") < cutoff:
            stats["archived"] += 1
            ref = "/".join(url.split("/")[3:5]) + "#" + url.rstrip("/").split("/")[-1]
            if os.environ.get("HUB_PUBLIC_ONLY") and not public_repo(ref.split("#")[0]):
                ref = "(a private repo's item)"  # public logs never name private projects
            act(f"archive {ref} (closed {c['closedAt'][:10]})", hub.archive, url)
    print(f"\n{stats['added']} add, {stats['removed']} remove, {stats['archived']} archive, {stats['failed']} failed"
          f"{'' if apply else ' (dry run)'}")
    if unlabelled:
        print(f"\nOpen issues in {conf['repo']} with no project:* label: " + ", ".join(unlabelled))
    if stats["failed"]:
        sys.exit(1)


# ------------------------------------------------------------------------------------------- close-merged
CLOSE_FACTS = """query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){visibility
  issue(number:$n){state labels(first:50){nodes{name}} subIssues(first:100){nodes{state}}
    timelineItems(itemTypes:[REOPENED_EVENT],last:1){nodes{...on ReopenedEvent{createdAt}}}}}}"""


def cmd_close_merged(conf, days, apply):
    """Close what merged pull requests name. Logs are public: they name an issue, never a PR of a private repo."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    active = [p for p in conf["projects"] if p.get("lifecycle", "active") == "active"]
    closed = failed = 0
    for p in active:
        if p.get("closer"):  # closed there: gate.sh (after the verifier) or the repo's own workflow
            continue
        own = {p.get("issue_repo") or conf["repo"], *p.get("repos", [])}  # another project's issues have a closer of their own
        for repo in p.get("repos", []):
            prs = gh("pr", "list", "-R", repo, "--state", "merged", "--search", f"merged:>={since}", "--limit", "500",
                     "--json", "number,url,body,mergedAt,mergeCommit,headRefOid,baseRefName,comments")
            if not prs:
                continue
            main = gh("repo", "view", repo, "--json", "defaultBranchRef")["defaultBranchRef"]["name"]
            prs = [x for x in prs if x["baseRefName"] == main]  # one merged into another branch has not shipped
            back = reverted(prs, repo)
            for pr in sorted(prs, key=lambda x: x["mergedAt"]):
                if pr["number"] in back:
                    continue
                for ref in closing_refs(pr["body"], repo):
                    target, n = ref.split("#")
                    if target not in own:
                        continue
                    owner, name = target.split("/")
                    try:
                        d = gh("api", "graphql", "-F", f"owner={owner}", "-F", f"name={name}", "-F", f"n={n}",
                               "-f", f"query={CLOSE_FACTS}")["data"]["repository"]
                    except RuntimeError:  # not an issue (a pull request's number, or gone)
                        # In a code repo that is a pull request's number, which stays out of a public log.
                        print(f"skip {ref if target not in p.get('repos', []) else 'a reference in a code repo'}: not an issue")
                        continue
                    i = d["issue"]
                    if i["state"] != "OPEN":
                        continue
                    if p.get("private") and d["visibility"] == "PUBLIC":
                        print(f"skip {ref}: named by a private project's PR, which a public comment must not show")
                        continue
                    if any(x["name"] == "needs:human" for x in i["labels"]["nodes"]):
                        print(f"skip {ref}: needs:human, so its owner closes it")
                        continue
                    if any(x["createdAt"] > pr["mergedAt"] for x in i["timelineItems"]["nodes"]):
                        print(f"skip {ref}: reopened after the merge")
                        continue
                    if any(x["state"] == "OPEN" for x in i["subIssues"]["nodes"]):
                        print(f"skip {ref}: it still has open sub-issues")
                        continue
                    sha = pr["mergeCommit"]["oid"][:7]
                    note = f"Closed by the merge of {pr['url']} (commit {sha} on {main} of {repo})."
                    if [v for h, r, v in verify_marks(pr["comments"], conf["owner"]) if h == pr["headRefOid"] and r == ref][-1:] == ["PASS"]:
                        note += f"\n\nVerified: the verifier's PASS for this issue is on {pr['url']}."
                    # without that line, close-audit labels it needs:verify
                    if apply:
                        try:
                            gh("issue", "close", n, "-R", target, "--comment", note, parse=False)
                        except RuntimeError as e:  # one bad issue must not stop the run
                            failed += 1
                            why = re.search(r"HTTP \d+", str(e))  # not the whole message: it can quote the private PR
                            print(f"WARN {ref} could not be closed ({why.group(0) if why else type(e).__name__})")
                            continue
                    closed += 1
                    print(f"{'closed' if apply else 'would: close'} {ref}")
    print(f"\n{closed} issue(s) {'closed' if apply else 'to close'} for pull requests merged in the last {days} days"
          + (f", {failed} failed" if failed else ""))
    if failed:
        sys.exit(1)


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
            ok = any(r == ref and v == "PASS" for _, r, v in verify_marks(closer["comments"]["nodes"]))
            why = f"closed by {closer['repository']['nameWithOwner']}#{closer['number']} with no verifier PASS for it"
        if not ok and any(re.search(r"^\**Verified:", c["body"], re.M) for c in issue["comments"]["nodes"]):
            ok = True
        if not ok:
            flagged.append((repo, i, why))
    labelled = set()
    for repo, i, why in flagged:
        print(f"{repo}#{i['number']:<4} {why}: {i['title'][:70]}")
        if apply:
            if repo not in labelled:  # an issue repo made by a migration may not have the label yet
                gh("label", "create", "needs:verify", "-R", repo, "--force", "--color", "FBCA04",
                   "--description", "Closed without a verified PR or a 'Verified:' line (close-audit)", parse=False)
                labelled.add(repo)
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
    opt = lambda k: argv[argv.index(k) + 1] if k in argv else None  # noqa: E731
    if cmd == "new" and len(argv) >= 3:
        cmd_new(conf, argv[1], argv[2], opt("--repos").split(",") if opt("--repos") else [], opt("--issue-repo"),
                "--private" in argv, apply)
    elif cmd == "lifecycle" and len(argv) >= 3:
        cmd_lifecycle(conf, argv[1], argv[2], apply)
    elif cmd == "sync":
        cmd_sync(conf, apply)
    elif cmd == "close-merged":
        cmd_close_merged(conf, int(opt("--days") or 2), apply)
    elif cmd == "close-audit":
        cmd_close_audit(conf, int(opt("--days") or 7), apply)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
