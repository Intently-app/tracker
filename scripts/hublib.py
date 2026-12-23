"""Shared helpers for the tracker scripts (Intently-app/tracker#414). gh CLI only, no other dependencies.

Every list here pages through to the end. Where a count is known, it is checked, and a short read raises
instead of quietly dropping items: past a few hundred issues, truncation is the bug that grows unseen.
"""
import json
import os
import re
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONF_PATH = os.path.join(ROOT, "projects.json")
# Client work lives in private repos and in the private registry (conf["private_registry"]); a local copy of its
# projects.private.json, if present, wins. The public tracker never names it.
PRIVATE_CONF_PATH = os.path.join(ROOT, "projects.private.json")
LIFECYCLES = ("active", "paused", "archived")

WRITES = {("project", "item-add"), ("project", "item-edit"), ("project", "item-delete"), ("issue", "edit"),
          ("issue", "close")}
# GitHub's secondary limits on content-creating requests: about 80 a minute AND about 500 an hour. A big sync or
# backfill passes the hourly one quickly (2026-12-03: ~1,200 writes in an hour locked the account's GraphQL for
# about 30 minutes), so writes are spaced and also budgeted per rolling hour.
WRITE_GAP = float(os.environ.get("BOARDS_WRITE_GAP", "0.9"))  # seconds between writes
WRITES_PER_HOUR = int(os.environ.get("HUB_WRITES_PER_HOUR", "400"))  # stays under ~500, leaving room for agents
_last_write = [0.0]
_write_times = []


TRANSIENT = re.compile(r"timed out|timeout|connection reset|EOF|HTTP 50[234]|status code: 50[234]|TLS handshake", re.I)


class Truncated(RuntimeError):
    """A list came back shorter than GitHub says it is."""


def gh(*args, parse=True, check=True):
    if tuple(args[:2]) in WRITES:  # pace writes so a big sync never trips the secondary rate limit
        _pace()
    for attempt in range(3):  # transport errors (timeouts, resets, 502/503) are retried; every caller's write is idempotent
        r = subprocess.run(["gh", *args], capture_output=True, text=True)
        if r.returncode == 0 or not TRANSIENT.search(r.stderr):
            break
        time.sleep(5 * (attempt + 1))
    if check and r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)[:200]}: {r.stderr.strip()}")
    return json.loads(r.stdout) if parse and r.stdout.strip() else r.stdout


# ------------------------------------------------------------------------------------------------ registry
def private_registry(conf):
    """Client projects: the local projects.private.json if there is one, else the same file in the private repo
    conf["private_registry"]. Without access (CI's token, anyone else) this is empty, so only public projects show."""
    if os.environ.get("HUB_PUBLIC_ONLY"):  # public Actions logs: never load private projects, from anywhere
        return []
    if os.path.exists(PRIVATE_CONF_PATH):
        with open(PRIVATE_CONF_PATH) as f:
            return json.load(f).get("projects", [])
    repo = conf.get("private_registry")
    if not repo:
        return []
    r = subprocess.run(["gh", "api", f"repos/{repo}/contents/projects.private.json",
                        "-H", "Accept: application/vnd.github.raw+json"], capture_output=True, text=True)
    return json.loads(r.stdout).get("projects", []) if r.returncode == 0 and r.stdout.strip() else []


def load_conf(private=True):
    with open(CONF_PATH) as f:
        conf = json.load(f)
    if private:
        for p in private_registry(conf):
            p["private"] = True
            conf["projects"].append(p)
    for p in conf["projects"]:
        p.setdefault("lifecycle", "active")
    return conf


def save_conf(conf):
    public = dict(conf, projects=[{k: v for k, v in p.items() if k != "private"}
                                  for p in conf["projects"] if not p.get("private")])
    with open(CONF_PATH, "w") as f:
        json.dump(public, f, indent=2, ensure_ascii=False)
        f.write("\n")


def project(conf, slug):
    for p in conf["projects"]:
        if p["slug"] == slug:
            return p
    raise SystemExit(f"no project '{slug}' in projects.json; known: {', '.join(p['slug'] for p in conf['projects'])}")


# --------------------------------------------------------------------------------------------------- issues
_IF = "field{... on IssueFieldText{name} ... on IssueFieldSingleSelect{name} ... on IssueFieldDate{name} " \
      "... on IssueFieldNumber{name} ... on IssueFieldMultiSelect{name}}"
ISSUE_FIELDS = f"""id number title url state stateReason closedAt updatedAt createdAt
  author{{login}} milestone{{title}} labels(first:50){{totalCount nodes{{name}}}} comments{{totalCount}}
  lastComment: comments(last:1){{nodes{{createdAt}}}}
  issueFieldValues(first:30){{totalCount nodes{{__typename
    ... on IssueFieldTextValue{{value {_IF}}} ... on IssueFieldSingleSelectValue{{name {_IF}}}
    ... on IssueFieldDateValue{{value {_IF}}} ... on IssueFieldNumberValue{{value {_IF}}}
    ... on IssueFieldMultiSelectValue{{value {_IF}}}}}}}"""
API_VERSION = "2026-03-10"  # REST issue fields (docs.github.com/rest/orgs/issue-fields)
# Field values (Status, Next step, ...) are read from the boards, not from issue.projectItems: GitHub does not list
# a user-owned board's items on an org repo's issues (always 0). Org issue fields (tracker#415) remove this split.


def _flatten(node, with_body):
    labels = node.pop("labels")
    if labels["totalCount"] > len(labels["nodes"]):
        raise Truncated(f"#{node['number']} has {labels['totalCount']} labels; only {len(labels['nodes'])} read")
    node["labels"] = [{"name": l["name"]} for l in labels["nodes"]]
    node["comments"] = node["comments"]["totalCount"]
    node["lastCommentAt"] = ((node.pop("lastComment", None) or {}).get("nodes") or [{}])[0].get("createdAt")
    ifv = node.pop("issueFieldValues", None) or {"totalCount": 0, "nodes": []}
    if ifv["totalCount"] > len(ifv["nodes"]):
        raise Truncated(f"#{node['number']} has {ifv['totalCount']} field values; only {len(ifv['nodes'])} read")
    # Org issue fields (tracker#415): {field name: value}. Single selects give the option name.
    node["issue_fields"] = {(v.get("field") or {}).get("name"): v.get("name", v.get("value"))
                            for v in ifv["nodes"] if (v.get("field") or {}).get("name")}
    if not with_body:
        node.pop("body", None)
    return node


def issues(repo, states=("OPEN", "CLOSED"), labels=None, since=None, with_body=False):
    """Every issue in repo (optionally only those with one of `labels`, or updated since an ISO time), paged to the
    end and checked against GitHub's count."""
    owner, name = repo.split("/")
    q = f"""query($owner:String!,$name:String!,$endCursor:String,$states:[IssueState!],$labels:[String!],$since:DateTime){{
      repository(owner:$owner,name:$name){{issues(first:100,after:$endCursor,states:$states,
        filterBy:{{labels:$labels,since:$since}},orderBy:{{field:CREATED_AT,direction:ASC}}){{
        totalCount pageInfo{{hasNextPage endCursor}} nodes{{{ISSUE_FIELDS}{' body' if with_body else ''}}}}}}}}}"""
    args = ["api", "graphql", "--paginate", "--slurp", "-F", f"owner={owner}", "-F", f"name={name}", "-f", f"query={q}"]
    for s in states:
        args += ["-f", f"states[]={s}"]
    for l in labels or []:
        args += ["-f", f"labels[]={l}"]
    if since:
        args += ["-f", f"since={since}"]
    pages = gh(*args)
    out = [n for p in pages for n in p["data"]["repository"]["issues"]["nodes"]]
    total = pages[-1]["data"]["repository"]["issues"]["totalCount"] if pages else 0
    if len(out) != total:
        raise Truncated(f"{repo}: read {len(out)} issues of {total}")
    return [_flatten(n, with_body) for n in out]


def labels_of(issue):
    return {l["name"] for l in issue["labels"]}


def repo_labels(repo):
    owner, name = repo.split("/")
    q = """query($owner:String!,$name:String!,$endCursor:String){repository(owner:$owner,name:$name){
      labels(first:100,after:$endCursor){pageInfo{hasNextPage endCursor} nodes{name
        issues(states:OPEN){totalCount}}}}}"""
    pages = gh("api", "graphql", "--paginate", "--slurp", "-F", f"owner={owner}", "-F", f"name={name}", "-f", f"query={q}")
    return {n["name"]: n["issues"]["totalCount"] for p in pages for n in p["data"]["repository"]["labels"]["nodes"]}


# ------------------------------------------------------------------------- pull requests: closes and verification
_CLOSE = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
_NEGATED = re.compile(rf"(?:\b(?:not|never|no\s+longer)|n['\u2019]t)(?:\s+\w+){{0,2}}\s+{_CLOSE}\s+[A-Za-z0-9._/-]*#\d+", re.I)
_CLOSES = re.compile(rf"\b{_CLOSE}\s+([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)?#(\d+)", re.I)
# GitHub's own words in the description of a revert: "Reverts owner/repo#5"
_REVERTS = re.compile(r"^\s*(?:This\s+)?Reverts\s+([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)?#(\d+)", re.I | re.M)
# ... and git's: "This reverts commit 1a2b3c4."
_REVERTS_COMMIT = re.compile(r"\breverts\s+commit\s+([0-9a-f]{7,40})\b", re.I)
# <!-- respite-verify v1 head=<sha> issue=<owner/repo#n> verdict=PASS -->, written by respite-docs verify-post.sh
_MARK = re.compile(r"<!-- respite-verify v1 head=([0-9a-f]{40}) issue=([A-Za-z0-9._/-]+#\d+) verdict=(PASS|FAIL) -->")


def closing_refs(body, repo):
    """["owner/repo#n", ...] a pull request of `repo` closes. As in gate.sh and close-issues.yml, it is read line by
    line, a bare #n is an issue of `repo`, and a negated phrase ("does not close #3", "won't fix #4") is not a close.
    Stricter than those in one way, since here nothing else checks it: "doesn't fully fix #5" isn't one either."""
    return sorted({f"{m.group(1) or repo}#{m.group(2)}" for line in (body or "").splitlines()
                   for m in _CLOSES.finditer(_NEGATED.sub("", line))})


def reverted(prs, repo):
    """The numbers of the merged pull requests of `repo` that a later one of `prs` took back, by number ("Reverts #5")
    or by merge commit ("This reverts commit 1a2b3c4"). A revert that was itself reverted takes nothing back."""
    gone = set()
    merges = {pr["number"]: (pr.get("mergeCommit") or {}).get("oid") or "" for pr in prs}
    for pr in sorted(prs, key=lambda x: x["mergedAt"], reverse=True):
        if pr["number"] not in gone:
            gone |= {int(n) for r, n in _REVERTS.findall(pr["body"] or "") if (r or repo).lower() == repo.lower()}
            for sha in _REVERTS_COMMIT.findall(pr["body"] or ""):
                gone |= {n for n, oid in merges.items() if oid.startswith(sha.lower())}
    return gone


def verify_marks(comments, by=None):
    """[(head sha, issue ref, "PASS" or "FAIL"), ...] in the order they were posted, only those of login `by` if given."""
    return [m for c in comments or [] if by is None or (c.get("author") or {}).get("login") == by
            for m in _MARK.findall(c.get("body") or "")]


# -------------------------------------------------------------------------------------------- issue fields
def org_fields(org):
    """{field name: {"id": int, "type": data_type, "options": [names]}} for the org's issue fields."""
    return {f["name"]: {"id": f["id"], "type": f["data_type"], "options": [o["name"] for o in f.get("options") or []]}
            for f in gh("api", "-H", f"X-GitHub-Api-Version: {API_VERSION}", f"orgs/{org}/issue-fields", "--paginate")}


def set_issue_fields(repo, number, values, fields=None):
    """Set org issue fields on one issue by name, e.g. {"Stage": "In progress", "Next step": "..."}. Fields not
    named are left alone; a value of None or "" clears that field. Raises on an unknown field or option."""
    fields = fields or org_fields(repo.split("/")[0])
    put, clear = [], []
    for name, value in values.items():
        f = fields.get(name)
        if not f:
            raise ValueError(f"no org issue field '{name}'; known: {', '.join(sorted(fields))}")
        if value in (None, ""):
            clear.append(f["id"])
            continue
        if f["options"] and value not in f["options"]:
            raise ValueError(f"'{value}' is not an option of {name}: {', '.join(f['options'])}")
        put.append({"field_id": f["id"], "value": float(value) if f["type"] == "number" else str(value)})
    hdr = ["-H", f"X-GitHub-Api-Version: {API_VERSION}"]
    if put:
        _pace()
        r = subprocess.run(["gh", "api", *hdr, "-X", "POST", f"repos/{repo}/issues/{number}/issue-field-values",
                            "--input", "-"], input=json.dumps({"issue_field_values": put}), capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"set fields on {repo}#{number}: {r.stderr.strip()}")
    for fid in clear:
        _pace()
        gh("api", *hdr, "-X", "DELETE", f"repos/{repo}/issues/{number}/issue-field-values/{fid}", parse=False, check=False)


def _pace():
    now = time.monotonic()
    while _write_times and now - _write_times[0] > 3600:
        _write_times.pop(0)
    if len(_write_times) >= WRITES_PER_HOUR:
        wait = 3600 - (now - _write_times[0]) + 1
        print(f"  (hourly write budget of {WRITES_PER_HOUR} reached; waiting {wait / 60:.0f} min)", flush=True)
        time.sleep(wait)
        return _pace()
    wait = _last_write[0] + WRITE_GAP - now
    if wait > 0:
        time.sleep(wait)
    _last_write[0] = time.monotonic()
    _write_times.append(_last_write[0])


# --------------------------------------------------------------------------------------------------- boards
_VALUE = "field{... on ProjectV2FieldCommon{name}}"
BOARD_QUERY = f"""query($owner:String!,$number:Int!,$endCursor:String){{repositoryOwner(login:$owner){{
  ... on ProjectV2Owner{{projectV2(number:$number){{items(first:100,after:$endCursor){{
    totalCount pageInfo{{hasNextPage endCursor}}
    nodes{{id isArchived content{{... on Issue{{url state closedAt}} ... on PullRequest{{url state closedAt}}}}
      fieldValues(first:30){{nodes{{
      ... on ProjectV2ItemFieldSingleSelectValue{{name {_VALUE}}}
      ... on ProjectV2ItemFieldTextValue{{text {_VALUE}}}
      ... on ProjectV2ItemFieldIterationValue{{title {_VALUE}}}
      ... on ProjectV2ItemFieldNumberValue{{number {_VALUE}}}
      ... on ProjectV2ItemFieldDateValue{{date {_VALUE}}}}}}}}}}}}}}}}}}}"""


def board_items(owner, number, tries=4):
    """Every item on a board; see _board_items. A board that is being changed (items added or dropped, e.g. by an
    issue transfer) can list fewer items than its count for a few seconds, so a short read is retried first."""
    for attempt in range(tries):
        try:
            return _board_items(owner, number)
        except Truncated:
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def _board_items(owner, number):
    """Every item on a board as {id, content: {url}, <field name in lowercase>: value}, the shape of
    `gh project item-list`, but without item bodies (item-list fetches every body, which trips GitHub's secondary
    rate limit on big boards). Paged to the end and checked against the board's count."""
    pages = gh("api", "graphql", "--paginate", "--slurp", "-F", f"owner={owner}", "-F", f"number={number}",
               "-f", f"query={BOARD_QUERY}")
    conns = [p["data"]["repositoryOwner"]["projectV2"]["items"] for p in pages]
    out = []
    for n in (n for c in conns for n in c["nodes"]):
        item = {"id": n["id"], "content": n["content"] or {}, "archived": n.get("isArchived", False)}
        for v in n["fieldValues"]["nodes"]:
            name = (v.get("field") or {}).get("name")
            val = next((v[k] for k in ("name", "text", "title", "number", "date") if k in v), None)
            if name and val not in ("", None):
                item[name.lower()] = val
        out.append(item)
    total = conns[-1]["totalCount"] if conns else 0
    if len(out) != total:
        raise Truncated(f"board #{number}: read {len(out)} items of {total}")
    return out
