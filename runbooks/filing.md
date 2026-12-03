# Filing issues and adding projects

`gh issue create -R Intently-app/tracker --title "<verb + object>" --milestone <quarter> --label project:<slug> --label platform:<x> --label area:<y> --body "<context, done when, next step>"`.

- Before creating an issue, search for an existing one:
  `gh issue list -R Intently-app/tracker --search "<words>" --state all`.
- Titles start with a verb. The body ends with **Done when:**.
- The nightly sync puts it on its project's board and the Hub; to set fields at once, run
  `gh project item-add <board from projects.json> --owner Fa-d --url <issue url>` and edit the fields there.
- A feature is a parent issue with platform sub-issues: see [feature-shape.md](feature-shape.md).
- Owner-only steps get `needs:human`; bugs get `bug`.

## A new project

`python3 scripts/boards.py new <slug> "<Name>" --apply` creates the label `project:<slug>`, a board copied from the
Hub and the registry entry in `projects.json`. `scripts/registry_check.py` fails CI when a `project:*` label with
open issues has no registry entry, so a project can't drift off the boards unseen.

A client project goes in `projects.private.json` in the private repo named by `private_registry` in `projects.json`
(the scripts read it from there; a local copy wins), with its issues in a private repo (`issue_repo`) and no
`project:*` label here. Never name it in this public repo (no label, title or comment).
