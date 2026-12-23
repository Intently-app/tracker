# Shape of feature work

- A **feature** is a parent issue: the user-facing outcome and its overall **Done when**. It has `project:*` and
  `area:feature`, and no platform label. It is never closed by a pull request.
  In a browser: New issue → Feature (`.github/ISSUE_TEMPLATE/feature.yml`).
- Each platform gets a **sub-issue**, with one `platform:*` label and its own `## Done when` list of checkable
  criteria: a behaviour, plus where to see it. "`FooTest` covers X" or "screen Y shows Z in light and dark" works.
  "Works" doesn't. Docs get their own sub-issue (`area:docs`). Link sub-issues with
  `gh api -X POST repos/<issue repo>/issues/<parent>/sub_issues -F sub_issue_id=<id of the sub-issue>` (the id
  is `gh api repos/<issue repo>/issues/<n> --jq .id`; parent and sub-issue may be in different repos of the org).
- **Device checks** and **releases** are separate `needs:human` issues ("Related to #parent"), not sub-issues,
  so they never hold the feature open.
- The parent closes after its last sub-issue. `gate.sh` does it when it merged that one. When CI did, close the
  parent by hand with a `Verified:` line that names the sub-issues.
