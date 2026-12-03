#!/usr/bin/env python3
"""Read or set an issue's org issue fields (Intently-app/tracker#415). The fields live on the issue, in every repo
of the org, so a board is only a view of them.

  fields.py get <owner/repo>#<n>
  fields.py set <owner/repo>#<n> "Stage=In progress" "Next step=merges itself when checks pass" "Blocked on="
  fields.py list                                  the org's fields and their options

Fields: Stage (Todo, In progress, Blocked, Done; GitHub reserves the name "Status"), Priority (P0-P3), Size (S, M,
L), Quarter, Next step, Blocked on, Code repo. "Name=" with no value clears that field. Unknown names or options fail.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import gh, load_conf, org_fields, set_issue_fields  # noqa: E402

REF = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")


def parse_ref(ref):
    m = REF.match(ref)
    if not m:
        sys.exit(f"'{ref}' is not owner/repo#number")
    return m.group(1), int(m.group(2))


def get(repo, n):
    vals = gh("api", "-H", "X-GitHub-Api-Version: 2026-03-10", f"repos/{repo}/issues/{n}/issue-field-values")
    return {v["issue_field_name"]: (v.get("single_select_option") or {}).get("name") or v.get("value") for v in vals}


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = argv[0]
    org = load_conf(private=False)["repo"].split("/")[0]
    if cmd == "list":
        for name, f in sorted(org_fields(org).items()):
            print(f"{name:<12} {f['type']:<14} {', '.join(f['options'])}")
    elif cmd == "get" and len(argv) == 2:
        for k, v in sorted(get(*parse_ref(argv[1])).items()):
            print(f"{k}: {v}")
    elif cmd == "set" and len(argv) >= 3:
        repo, n = parse_ref(argv[1])
        values = {}
        for pair in argv[2:]:
            if "=" not in pair:
                sys.exit(f"'{pair}' is not Name=value")
            k, v = pair.split("=", 1)
            values[k.strip()] = v.strip()
        try:
            set_issue_fields(repo, n, values, org_fields(repo.split("/")[0]))
        except ValueError as e:
            sys.exit(str(e))
        print(f"{repo}#{n}: " + ", ".join(f"{k}={v or '(cleared)'}" for k, v in values.items()))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
