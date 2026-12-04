# Filing issues and adding projects

`gh issue create -R <issue repo> --title "<verb + object>" --label platform:<x> --label area:<y> --body "<context, done when, next step>"`.

The issue repo is the project's `issue_repo` in `projects.json` (or `Intently-app/tracker` when it has none; there,
add `--label project:<slug>` too). `python3 scripts/state.py <slug>` prints it.

- Before creating an issue, search for an existing one:
  `gh issue list -R <issue repo> --search "<words>" --state all`.
- Titles start with a verb. The body ends with **Done when:**.
- Set its fields on the issue itself (org issue fields; every board shows them):
  `python3 scripts/fields.py set <issue repo>#<n> "Stage=Todo" "Priority=P2" "Size=S" "Quarter=Q1-2027"`.
  The nightly sync puts it on the boards; nothing needs setting there.
- A feature is a parent issue with platform sub-issues: see [feature-shape.md](feature-shape.md).
- Owner-only steps get `needs:human`; bugs get `bug`.

## A new project

`python3 scripts/boards.py new <slug> "<Name>" --apply` creates the label `project:<slug>`, a board copied from the
Hub and the registry entry in `projects.json`. `scripts/registry_check.py` fails CI when a `project:*` label with
open issues has no registry entry, so a project can't drift off the boards unseen.

A client project goes in `projects.private.json` in the private repo named by `private_registry` in `projects.json`
(the scripts read it from there; a local copy wins), with its issues in a private repo (`issue_repo`) and no
`project:*` label here. Never name it in this public repo (no label, title or comment).
