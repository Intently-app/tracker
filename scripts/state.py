#!/usr/bin/env python3
"""A project's state in about 1.5k tokens, so an agent never has to read every issue (Intently-app/tracker#414).

  state.py                      one line per project (the portfolio view)
  state.py <slug> [--cap N]     the project's state: selected, in progress, blocked, waiting on the owner, todo by
                                priority (each with its Next step), closed in the last 7 days
  state.py --all --write        write state/<slug>.md for every active project (state/ is not committed)

The output is built from the issues and the project's board on every run, so it is never stale. It stays under
--cap characters (default 6000, about 1.5k tokens): when it would not fit, the lowest-priority Todo items go first
and are replaced by a line saying how many were left out and how to list them.
"""
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import ROOT, board_items, issues, labels_of, load_conf, project  # noqa: E402

DEFAULT_CAP = 6000
SKIP = {"chore", "digest", "metrics-digest"}
PRIORITIES = ["P0", "P1", "P2", "P3", None]
TITLE_MAX, NOTE_MAX = 90, 110


def tokens(text):
    return len(text) // 4  # rough, model-agnostic


def clip(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def project_issues(conf, p, since=None):
    """Open issues of a project, plus those closed since `since`. A project with its own issue_repo owns every issue
    there; otherwise membership is the label project:<slug> in the tracker."""
    repo = p.get("issue_repo") or conf["repo"]
    labels = None if p.get("issue_repo") else [p["label"]]
    out = issues(repo, states=("OPEN",), labels=labels)
    if since:
        cutoff = since.isoformat().replace("+00:00", "Z")
        out += [i for i in issues(repo, states=("CLOSED",), labels=labels, since=cutoff)
                if i["closedAt"] and i["closedAt"] >= cutoff]
    return repo, [i for i in out if not labels_of(i) & SKIP]


def board_fields(conf, p):
    """{issue url: {Status, Priority, Size, Next step, Blocked on}} from the project's board."""
    out = {}
    for it in board_items(conf["owner"], p["board"]):
        url = (it.get("content") or {}).get("url")
        if url:
            out[url] = {k: it.get(k.lower()) for k in ("Status", "Priority", "Size", "Next step", "Blocked on")}
    return out


def from_issue(i):
    """Org issue fields (tracker#415) win over board fields. Stage is the issue field for Status ("Status" is a
    reserved name for issue fields)."""
    v = {("Status" if k == "Stage" else k): val for k, val in i.get("issue_fields", {}).items() if val not in (None, "")}
    return {k: v[k] for k in ("Status", "Priority", "Size", "Next step", "Blocked on") if k in v}


def bucket(i, f):
    lab, status = labels_of(i), f.get("Status")
    if "agent:ready" in lab:
        return "selected"
    if status == "In progress":
        return "progress"
    if status == "Blocked" or "blocked" in lab:
        return "blocked"
    if "needs:human" in lab:
        return "owner"
    return "todo"


def line(i, f, note_field="Next step"):
    tag = "/".join(x for x in (f.get("Priority"), f.get("Size")) if x)
    s = f"- #{i['number']}{' [' + tag + ']' if tag else ''} {clip(i['title'], TITLE_MAX)}"
    note = f.get(note_field)
    if note:
        s += f" — {'blocked on' if note_field == 'Blocked on' else 'next'}: {clip(note, NOTE_MAX)}"
    if i["comments"] >= 15:
        s += f" ({i['comments']} comments: read ## State first)"
    return s


def render(conf, p, cap=DEFAULT_CAP, days=7):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    repo, items = project_issues(conf, p, since)
    fields = board_fields(conf, p)
    f = lambda i: {**fields.get(i["url"], {}), **from_issue(i)}  # noqa: E731
    open_ = [i for i in items if i["state"] == "OPEN"]
    closed = sorted((i for i in items if i["state"] == "CLOSED"), key=lambda i: i["closedAt"], reverse=True)
    groups = {k: [] for k in ("selected", "progress", "blocked", "owner", "todo")}
    for i in open_:
        groups[bucket(i, f(i))].append(i)
    prio_rank = lambda i: (PRIORITIES.index(f(i).get("Priority")) if f(i).get("Priority") in PRIORITIES else 4, i["number"])  # noqa: E731
    for g in groups.values():
        g.sort(key=prio_rank)

    flt = f"-R {repo}" + ("" if p.get("issue_repo") else f" --label {p['label']}")
    counts = Counter(f(i).get("Priority") or "none" for i in open_)
    head = [f"# {p['name']} ({p['slug']}): state {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC",
            f"{len(open_)} open ({', '.join(f'{k} {counts[k]}' for k in ['P0', 'P1', 'P2', 'P3', 'none'] if counts[k])}) · "
            f"selected {len(groups['selected'])} · in progress {len(groups['progress'])} · blocked {len(groups['blocked'])} · "
            f"owner {len(groups['owner'])} · closed in {days} days {len(closed)}",
            f"Issues: {repo} ({'all' if p.get('issue_repo') else 'label ' + p['label']}) · board #{p['board']} · "
            f"code: {', '.join(p.get('repos') or []) or '-'}",
            "Read one issue: gh issue view <n> " + f"-R {repo} --json title,body  (its ## State section first)"]

    sections = [  # (title, issues, note field, list command for what is left out)
        ("Selected for an agent (agent:ready)", groups["selected"], "Next step", f"gh issue list {flt} --label agent:ready"),
        ("In progress", groups["progress"], "Next step", None),
        ("Blocked", groups["blocked"], "Blocked on", f"gh issue list {flt} --label blocked"),
        ("Waiting on the owner (needs:human)", groups["owner"], "Next step", f"gh issue list {flt} --label needs:human"),
        ("Todo", groups["todo"], "Next step", f"gh issue list {flt} --state open"),
        (f"Closed in the last {days} days", closed[:10], None, f"gh issue list {flt} --state closed"),
    ]

    def build(keep):
        out = list(head)
        for (title, rows, note, cmd), k in zip(sections, keep):
            out += ["", f"## {title} ({len(rows) if title != sections[-1][0] else len(closed)})"]
            out += [line(i, f(i), note) if note else f"- #{i['number']} {clip(i['title'], TITLE_MAX)}" for i in rows[:k]]
            left = len(rows) - k + (len(closed) - len(rows) if title == sections[-1][0] else 0)
            if left > 0:
                out.append(f"- …{left} more: `{cmd}`")
            elif not rows:
                out.append("- none")
        return "\n".join(out) + "\n"

    keep = [len(rows) for _, rows, _, _ in sections]
    # Cut from the least urgent end: closed history, then Todo, owner, blocked, selected; never In progress.
    for idx in (5, 4, 3, 2, 0):
        while len(build(keep)) > cap and keep[idx] > (3 if idx != 5 else 0):
            keep[idx] -= 1
    text = build(keep)
    if len(text) > cap:
        print(f"warning: {p['slug']} state is {len(text)} chars, over the cap of {cap}", file=sys.stderr)
    return text


def portfolio(conf):
    """One line per project, from one issue listing per issue repo."""
    by_repo = {}
    lines = ["# Projects (one line each; details: python3 scripts/state.py <slug>)", ""]
    for p in conf["projects"]:
        if p["lifecycle"] == "archived":
            continue
        repo = p.get("issue_repo") or conf["repo"]
        if repo not in by_repo:
            by_repo[repo] = issues(repo, states=("OPEN",))
        rows = [i for i in by_repo[repo] if not labels_of(i) & SKIP and (p.get("issue_repo") or p["label"] in labels_of(i))]
        n = lambda lab: sum(lab in labels_of(i) for i in rows)  # noqa: E731
        lines.append(f"- **{p['slug']}** {p['name']}{' (paused)' if p['lifecycle'] == 'paused' else ''}: {len(rows)} open · "
                     f"agent:ready {n('agent:ready')} · blocked {n('blocked')} · needs:human {n('needs:human')} · "
                     f"bugs {n('bug')} · board #{p['board']}")
    return "\n".join(lines) + "\n"


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cap = int(argv[argv.index("--cap") + 1]) if "--cap" in argv else DEFAULT_CAP
    write = "--write" in argv
    args = [a for a in argv if not a.startswith("--") and not (a.isdigit() and "--cap" in argv)]
    conf = load_conf()
    if "--all" in argv:
        targets = [p for p in conf["projects"] if p["lifecycle"] == "active"]
    elif args:
        targets = [project(conf, args[0])]
    else:
        print(portfolio(conf), end="")
        return
    for p in targets:
        text = render(conf, p, cap)
        if write:
            os.makedirs(os.path.join(ROOT, "state"), exist_ok=True)
            path = os.path.join(ROOT, "state", f"{p['slug']}.md")
            with open(path, "w") as fh:
                fh.write(text)
            print(f"{path}: {len(text)} chars, ~{tokens(text)} tokens")
        else:
            print(text, end="")


if __name__ == "__main__":
    main(sys.argv[1:])
