#!/usr/bin/env python3
"""Move a project's open issues out of the tracker into the project's own repo (Intently-app/tracker#416).

  migrate_project.py <slug> --to <owner/repo> [--apply] [--only N,N] [--keep ISSUE:REF,...]
  migrate_project.py <slug> --to <owner/repo> --resume     restore, verify and record a run that stopped part way

Without --apply nothing changes: it prints the plan and the snapshot it would compare against.
With --apply, for every open issue labelled project:<slug> in the tracker:
  1. snapshot: labels, milestone, org issue fields, parent and sub-issues, boards the issue is on;
  2. GitHub's transfer itself rewrites bare "#N" in the body to "<tracker>#N", so they keep their old target (seen in
     the pilot, 2026-12-04). That is wrong where "#N" already meant the target repo (a PR there) or was not an
     issue at all: "board #N", "gap #N" and the like (NOT_REF_WORDS) are put back as they were, and so is every ISSUE:REF in --keep. The
     dry run lists each issue's bare references ("refs") to choose from;
  3. transfer it (GraphQL transferIssue, createLabelsIfMissing) and put back its milestone (recreated in the target);
     then restore what a transfer drops (found in the pilot, 2026-12-04): sub-issue links between two moved issues,
     and membership of user-owned boards (the org Hub keeps the item; a user's boards lose it), with its fields;
  4. re-read the moved issue and compare with the snapshot; check the old URL redirects.
Then it enables issues on the target if needed, writes migrations/<slug>.json (old -> new, public projects only),
prints the report and sets issue_repo in projects.json (public projects). Exit 1 if anything did not match.
Open pull requests in the project's code repos (projects.json "repos") that name a moved issue by its old reference
("Closes Intently-app/tracker#N") get it rewritten to the new one: GitHub's GraphQL (which gate.sh reads issues
with) cannot find a moved issue by its old number. A verifier PASS marker names the old reference, so such a PR is
told that it needs re-verifying. Closed issues stay in the tracker. Writes are paced by hublib (per second and per hour). The snapshot and each move
are saved to state/migrate-<slug>.json as they happen, so a run that stops part way can be finished with --resume.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from boards import MIRRORED_FIELDS, Board, issue_values  # noqa: E402
from hublib import ROOT, _pace, board_items, gh, issues, load_conf, project, save_conf  # noqa: E402

# "#N" after these words is a number, not a reference ("board #7", "Roadmap gap #3"); restored after the move.
NOT_REF_WORDS = "[Bb]oard|[Pp]roject|[Gg]ap|[Ss]tep|[Pp]hase|[Nn]o\\."
BARE_REF = re.compile(r"(?<![\w/#&])(?<![Bb]oard )(?<![Pp]roject )(?<![Gg]ap )#(\d{1,5})\b(?![\w-])")
LINKS = """query($id:ID!){node(id:$id){... on Issue{number url repository{nameWithOwner}
  parent{url} subIssues(first:100){totalCount nodes{url}} milestone{title}
  labels(first:50){nodes{name}}}}}"""


def links(node_id):
    n = gh("api", "graphql", "-F", f"id={node_id}", "-f", f"query={LINKS}")["data"]["node"]
    return {"number": n["number"], "url": n["url"], "repo": n["repository"]["nameWithOwner"],
            "parent": (n["parent"] or {}).get("url"), "children": sorted(c["url"] for c in n["subIssues"]["nodes"]),
            "milestone": (n["milestone"] or {}).get("title"), "labels": sorted(l["name"] for l in n["labels"]["nodes"])}


def membership(conf, p):
    """{board name: set of issue node urls} for the boards an issue of this project can be on."""
    boards = {"project board": (conf["owner"], p["board"]), "Hub": (conf["owner"], conf["hub"])}
    if conf.get("org_hub"):
        boards["org Hub"] = (conf["repo"].split("/")[0], conf["org_hub"])
    return {name: {it["id"]: (it.get("content") or {}).get("url") for it in board_items(*spec)}
            for name, spec in boards.items()}


def on_boards(member, url):
    return sorted(name for name, items in member.items() if url in items.values())


def ensure_repo(target, milestones, apply):
    info = gh("repo", "view", target, "--json", "id,hasIssuesEnabled,visibility")
    if not info["hasIssuesEnabled"]:
        print(f"{'' if apply else 'would: '}enable issues on {target}")
        if apply:
            gh("repo", "edit", target, "--enable-issues", parse=False)
    have = {m["title"]: m["number"] for m in gh("api", f"repos/{target}/milestones?state=all&per_page=100")}
    src = {m["title"]: m for m in gh("api", "repos/Intently-app/tracker/milestones?state=all&per_page=100")}
    for title in sorted(milestones - set(have)):
        print(f"{'' if apply else 'would: '}create milestone {title} in {target}")
        if apply:
            m = src.get(title, {})
            args = ["api", "-X", "POST", f"repos/{target}/milestones", "-f", f"title={title}"]
            if m.get("description"):
                args += ["-f", f"description={m['description']}"]
            if m.get("due_on"):
                args += ["-f", f"due_on={m['due_on']}"]
            _pace()
            have[title] = gh(*args)["number"]
    return info["id"], have


def transfer(node_id, repo_id):
    q = """mutation($i:ID!,$r:ID!){transferIssue(input:{issueId:$i,repositoryId:$r,createLabelsIfMissing:true}){
      issue{id number url}}}"""
    _pace()
    return gh("api", "graphql", "-F", f"i={node_id}", "-F", f"r={repo_id}", "-f", f"query={q}")["data"]["transferIssue"]["issue"]


def restore(conf, p, target, before, mapping):
    """Put back what a transfer drops: sub-issue links whose two ends both moved, and user-board items."""
    remap = lambda u: mapping.get(u, u)  # noqa: E731
    moved = {x["url"]: x for x in issues(target, states=("OPEN",))}
    for snap in before.values():
        new = mapping.get(snap["url"])
        if not new or not snap["parent"]:
            continue
        parent = remap(snap["parent"])
        now = links(moved[new]["id"])["parent"]
        if now != parent:
            prepo, pnum = parent.split("/")[3] + "/" + parent.split("/")[4], parent.rstrip("/").split("/")[-1]
            child_id = gh("api", f"repos/{target}/issues/{new.rstrip('/').split('/')[-1]}")["id"]
            _pace()
            gh("api", "-X", "POST", f"repos/{prepo}/issues/{pnum}/sub_issues", "-F", f"sub_issue_id={child_id}", parse=False)
            print(f"re-linked {new} under {parent}")
    user_boards = {"project board": Board(conf["owner"], p["board"]), "Hub": Board(conf["owner"], conf["hub"])}
    for snap in before.values():
        new = mapping.get(snap["url"])
        if not new:
            continue
        for name in snap["boards"]:
            b = user_boards.get(name)
            if b is None or new in b.items:
                continue
            try:
                b.add(new)
                for f, v in issue_values(moved.get(new, {})).items():
                    if f in MIRRORED_FIELDS:
                        b.set(new, f, v)
                print(f"re-added {new} to {name}")
            except RuntimeError as e:  # the verify step reports it; a re-run with --resume finishes it
                print(f"  WARN re-adding {new} to {name}: {e}")


def unrewrite(repo, number, tracker, keep_refs, problems):
    """Undo GitHub's transfer rewrite where "#N" was not a tracker issue: "board/project #N" and --keep refs."""
    body = gh("api", f"repos/{repo}/issues/{number}")["body"] or ""
    t = re.escape(tracker)
    new = re.sub(rf"\b({NOT_REF_WORDS}) {t}#(\d+)", r"\1 #\2", body)
    for ref in keep_refs:
        new = re.sub(rf"{t}#{ref}\b", f"#{ref}", new)
    if new != body:
        _pace()
        r = subprocess.run(["gh", "issue", "edit", str(number), "-R", repo, "--body-file", "-"],
                           input=new, capture_output=True, text=True)
        if r.returncode:
            problems.append(f"{repo}#{number}: restoring bare references failed: {r.stderr.strip()}")


def fix_prs(conf, p, mapping, problems):
    """Rewrite old references to moved issues in the open PRs of the project's code repos."""
    tracker = conf["repo"]
    old_to_new = {}
    for old, new in mapping.items():
        n_old = old.rstrip("/").split("/")[-1]
        repo_new = "/".join(new.split("/")[3:5])
        old_to_new[n_old] = f"{repo_new}#{new.rstrip('/').split('/')[-1]}"
    ref = re.compile(rf"(?:{re.escape(tracker)}#|https://github\.com/{re.escape(tracker)}/issues/)(\d+)\b")
    for repo in p.get("repos", []):
        for pr in gh("pr", "list", "-R", repo, "--state", "open", "--limit", "200", "--json", "number,body,url"):
            body = pr["body"] or ""
            hit = {m.group(1) for m in ref.finditer(body) if m.group(1) in old_to_new}
            if not hit:
                continue
            new_body = ref.sub(lambda m: old_to_new.get(m.group(1), m.group(0)), body)
            _pace()
            r = subprocess.run(["gh", "pr", "edit", str(pr["number"]), "-R", repo, "--body-file", "-"],
                               input=new_body, capture_output=True, text=True)
            if r.returncode:
                problems.append(f"{pr['url']}: could not rewrite references: {r.stderr.strip()}")
                continue
            moved = ", ".join(f"{tracker}#{n} -> {old_to_new[n]}" for n in sorted(hit, key=int))
            note = (f"The issue(s) this PR names moved to their project's issue repo (Intently-app/tracker#416): {moved}. "
                    "I updated the description. A verifier report on this PR names the old reference, so the verifier "
                    "has to run again for the new one before gate.sh will merge.")
            _pace()
            gh("pr", "comment", str(pr["number"]), "-R", repo, "--body", note, parse=False, check=False)
            print(f"rewrote {pr['url']}: {moved}")


def redirects(old_url, new_url):
    r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{redirect_url}", old_url],
                       capture_output=True, text=True)
    code, _, loc = r.stdout.partition(" ")
    return code.startswith("3") and loc.rstrip("/") == new_url


def main(argv):
    if len(argv) < 3 or "--to" not in argv:
        sys.exit(__doc__)
    apply = "--apply" in argv
    slug, target = argv[0], argv[argv.index("--to") + 1]
    only = {int(x) for x in argv[argv.index("--only") + 1].split(",")} if "--only" in argv else None
    keep = {tuple(map(int, x.split(":"))) for x in argv[argv.index("--keep") + 1].split(",")} if "--keep" in argv else set()
    conf = load_conf()
    p = project(conf, slug)
    tracker = conf["repo"]
    if "--resume" in argv:
        with open(os.path.join(ROOT, "state", f"migrate-{slug}.json")) as f:
            j = json.load(f)
        before = {int(k): v for k, v in j["before"].items()}
        print(f"resuming: {len(j['mapping'])} of {len(before)} moved")
        return finish(conf, p, target, before, j["mapping"], [])
    if p.get("issue_repo") and p["issue_repo"] != tracker and not only:
        print(f"note: {slug} already has issue_repo {p['issue_repo']}; moving what is still in {tracker}")
    todo = [i for i in issues(tracker, states=("OPEN",), labels=[p["label"]], with_body=True)
            if not only or i["number"] in only]
    print(f"{len(todo)} open issue(s) labelled {p['label']} in {tracker} -> {target}")
    if not todo:
        return
    milestones = {i["milestone"]["title"] for i in todo if i.get("milestone")}
    repo_id, ms = ensure_repo(target, milestones, apply)
    member = membership(conf, p)
    before = {}
    for i in todo:
        snap = links(i["id"])
        snap.update(fields=i["issue_fields"], boards=on_boards(member, i["url"]), title=i["title"])
        before[i["number"]] = snap
        refs = sorted({r for r in BARE_REF.findall(i.get("body") or "") if (i["number"], int(r)) not in keep}, key=int)
        print(f"#{i['number']:<4} {i['title'][:60]:<60} fields {len(snap['fields'])} · boards {', '.join(snap['boards']) or '-'}"
              f" · parent {'yes' if snap['parent'] else 'no'} · children {len(snap['children'])}"
              f"{' · refs #' + ', #'.join(refs) + ' (become ' + tracker + '#N)' if refs else ''}")
    if not apply:
        print("\n(dry run: nothing changed)")
        return

    mapping, problems = {}, []
    journal = os.path.join(ROOT, "state", f"migrate-{slug}.json")
    os.makedirs(os.path.dirname(journal), exist_ok=True)

    def save():
        with open(journal, "w") as f:
            json.dump({"before": before, "mapping": mapping, "milestones": ms}, f, indent=1)
    save()
    for i in todo:
        try:
            moved = transfer(i["id"], repo_id)
        except RuntimeError as e:
            problems.append(f"#{i['number']}: transfer failed: {e}")
            continue
        mapping[i["url"]] = moved["url"]
        save()
        print(f"moved #{i['number']} -> {moved['url']}")
        unrewrite(target, moved["number"], tracker, {r for (n, r) in keep if n == i["number"]}, problems)
        m = before[i["number"]]["milestone"]
        if m and m in ms:
            _pace()
            gh("api", "-X", "PATCH", f"repos/{target}/issues/{moved['number']}", "-F", f"milestone={ms[m]}", parse=False)

    finish(conf, p, target, before, mapping, problems)


def finish(conf, p, target, before, mapping, problems):
    slug = p["slug"]
    restore(conf, p, target, before, mapping)
    fix_prs(conf, p, mapping, problems)

    # ---- verify: re-read every moved issue and compare with its snapshot (board listings lag writes by seconds)
    time.sleep(15)
    member = membership(conf, p)
    moved_issues = {x["url"]: x for x in issues(target, states=("OPEN",))}
    remap = lambda u: mapping.get(u, u)  # noqa: E731  (a parent or child that moved too has a new URL)
    for n, snap in before.items():
        old = snap["url"]
        new = mapping.get(old)
        if not new:
            continue
        now = links(moved_issues[new]["id"]) if new in moved_issues else None
        if not now:
            problems.append(f"#{n}: not found at {new}")
            continue
        checks = {
            "labels": (snap["labels"], now["labels"]),
            "milestone": (snap["milestone"], now["milestone"]),
            "fields": (snap["fields"], moved_issues[new]["issue_fields"]),
            "parent": (remap(snap["parent"]) if snap["parent"] else None, now["parent"]),
            "children": (sorted(remap(c) for c in snap["children"]), now["children"]),
            "boards": (snap["boards"], on_boards(member, new)),
            "redirect": (True, redirects(old, new)),
        }
        for what, (want, got) in checks.items():
            if want != got:
                problems.append(f"#{n} -> {new}: {what} was {want!r}, now {got!r}")

    if any(": boards was" in x for x in problems):  # one more read before calling a board difference real
        time.sleep(30)
        member = membership(conf, p)
        problems = [x for x in problems if ": boards was" not in x] + [
            f"#{n} -> {mapping[s_['url']]}: boards was {s_['boards']!r}, now {on_boards(member, mapping[s_['url']])!r}"
            for n, s_ in before.items() if s_["url"] in mapping and on_boards(member, mapping[s_["url"]]) != s_["boards"]]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    if not p.get("private"):
        os.makedirs(os.path.join(ROOT, "migrations"), exist_ok=True)
        path = os.path.join(ROOT, "migrations", f"{slug}.json")
        old = json.load(open(path)) if os.path.exists(path) else {"moves": {}}
        old.update(project=slug, to=target, at=stamp)
        old["moves"].update(mapping)
        with open(path, "w") as f:
            json.dump(old, f, indent=2)
            f.write("\n")
        p["issue_repo"] = target
        save_conf(conf)
        print(f"wrote {path}; set issue_repo={target} in projects.json")
    else:
        print(f"private project: set issue_repo={target} in the private registry by hand")
    print(f"\nmoved {len(mapping)} of {len(before)}; {len(problems)} problem(s)")
    for pr in problems:
        print(f"  PROBLEM {pr}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
