#!/usr/bin/env python3
"""How many tokens an agent loads from the tracker at the start of a session (Intently-app/tracker#413).

  context_budget.py [--max 5000]

Counts AGENTS.md, the portfolio view and each project's state (from state/<slug>.md; run
`state.py --all --write` first), as chars/4. Exits 1 when AGENTS.md + portfolio + the largest project state is over
--max. For comparison it also counts what reading every open issue and comment would cost.
"""
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import ROOT, gh, load_conf  # noqa: E402
from state import portfolio, tokens  # noqa: E402


def main(argv):
    limit = int(argv[argv.index("--max") + 1]) if "--max" in argv else 5000
    conf = load_conf()
    agents = tokens(open(os.path.join(ROOT, "AGENTS.md")).read())
    port = tokens(portfolio(conf))
    states = {os.path.basename(p)[:-3]: tokens(open(p).read()) for p in sorted(glob.glob(os.path.join(ROOT, "state", "*.md")))}
    if not states:
        sys.exit("no state/*.md; run: python3 scripts/state.py --all --write")
    print(f"AGENTS.md {agents} + portfolio {port} tokens")
    for slug, t in states.items():
        print(f"  + state/{slug}.md {t:>5}  = {agents + port + t} tokens")
    worst = agents + port + max(states.values())
    if "--compare" in argv:
        everything = gh("issue", "list", "-R", conf["repo"], "--state", "open", "--limit", "5000",
                        "--json", "body,comments")
        if len(everything) >= 5000:
            sys.exit("more than 5000 open issues; the comparison would be truncated")
        chars = sum(len(i["body"] or "") + sum(len(c["body"]) for c in i["comments"]) for i in everything)
        print(f"reading every open issue and comment instead: about {chars // 4} tokens")
    print(f"largest session start: {worst} tokens (budget {limit})")
    sys.exit(1 if worst > limit else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
