#!/usr/bin/env python3
"""Check projects.json against itself and against the tracker's labels (Intently-app/tracker#414).

  registry_check.py            structure + labels (needs gh; GITHUB_TOKEN is enough, the repo is public)
  registry_check.py --offline  structure only

Fails (exit 1) when:
  - an entry is missing a key, has a label other than project:<slug>, an unknown lifecycle, or repeats a slug or board;
  - a project:* label has open issues but no registry entry (that project's issues reach no board: the Qira'at drift);
  - a registry entry's label does not exist in the tracker.
Warns when a project:* label has no open issues and no entry (delete it: a stray label can name a private project),
and lists open issues with no project:* label.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import LIFECYCLES, issues, labels_of, load_conf, repo_labels  # noqa: E402

REQUIRED = ("slug", "name", "label", "lifecycle")  # "board" retired with the user-owned boards (tracker#417)
UNPROJECTED_OK = {"digest", "metrics-digest", "chore"}


def check_structure(conf):
    errors, seen_slugs, seen_boards = [], set(), set()
    for key in ("owner", "repo", "hub", "projects"):
        if key not in conf:
            errors.append(f"projects.json: missing top-level '{key}'")
    for p in conf.get("projects", []):
        name = p.get("slug", "?")
        for k in REQUIRED:
            if k not in p:
                errors.append(f"{name}: missing '{k}'")
        if p.get("label") != f"project:{p.get('slug')}":
            errors.append(f"{name}: label is '{p.get('label')}', expected 'project:{p.get('slug')}'")
        if p.get("lifecycle") not in LIFECYCLES:
            errors.append(f"{name}: lifecycle '{p.get('lifecycle')}' is not one of {', '.join(LIFECYCLES)}")
        if "board" in p and not isinstance(p["board"], int):
            errors.append(f"{name}: board must be a project number")
        for r in p.get("repos", []) + ([p["issue_repo"]] if p.get("issue_repo") else []):
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", r):
                errors.append(f"{name}: '{r}' is not owner/repo")
        for k in ("issues", "title_keywords"):
            if k in p:
                errors.append(f"{name}: '{k}' is retired; membership is the label {p.get('label')}")
        if name in seen_slugs:
            errors.append(f"{name}: slug used twice")
        if p.get("board") is not None and p.get("board") in seen_boards:
            errors.append(f"{name}: board #{p.get('board')} used by another project")
        seen_slugs.add(name)
        seen_boards.add(p.get("board"))
    if conf.get("hub") in seen_boards:
        errors.append(f"board #{conf['hub']} is the Hub and a project board")
    return errors


def check_labels(conf):
    errors, warnings = [], []
    labels = repo_labels(conf["repo"])
    registered = {p["label"] for p in conf["projects"]}
    for label, n_open in sorted(labels.items()):
        if label.startswith("project:") and label not in registered:
            if n_open:
                errors.append(f"label {label} has {n_open} open issue(s) but no entry in projects.json")
            else:
                warnings.append(f"label {label} has no open issues and no entry: delete it "
                                f"(gh label delete {label} -R {conf['repo']})")
    for p in conf["projects"]:
        if not p.get("issue_repo") and p["label"] not in labels:
            errors.append(f"{p['slug']}: label {p['label']} does not exist in {conf['repo']}")
    for i in issues(conf["repo"], states=("OPEN",)):
        lab = labels_of(i)
        if not any(l.startswith("project:") for l in lab) and not lab & UNPROJECTED_OK:
            warnings.append(f"#{i['number']} has no project:* label: {i['title'][:70]}")
    return errors, warnings


def main(argv):
    conf = load_conf()
    errors, warnings = check_structure(conf), []
    if "--offline" not in argv:
        e, warnings = check_labels(conf)
        errors += e
    for w in warnings:
        print(f"warning: {w}")
    for e in errors:
        print(f"error: {e}")
    print(f"{len(conf['projects'])} project(s), {len(errors)} error(s), {len(warnings)} warning(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
