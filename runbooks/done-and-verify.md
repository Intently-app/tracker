# Done = merged + verified

A code task is done when its pull request has been merged **and** independently verified:

1. The implementing agent opens the PR as described in [finish-work.md](finish-work.md).
2. A **different** agent, the verifier (`respite-docs/.claude/agents/verifier.md`, runbook `runbooks/verify`),
   checks every Done-when criterion against the PR head merged with main, runs the tests, and posts a report
   with a `respite-verify` PASS or FAIL marker for that exact head.
3. `gate.sh` merges only when:
   - each closed issue is a leaf;
   - its `platform:*` label matches the repo;
   - it has a Done when;
   - the head has a PASS marker.

   Then it closes the sub-issue and rolls up the parent.

A docs PR never closes a feature or bug issue; it writes `Refs <issue repo>#<n>`. Never set
`LOCAL_CI_SKIP_VERIFY`; it is the owner's override.

Issues that close without a PR (`needs:human` steps, decisions) close with a comment containing a line
`Verified: <what was checked, where>`, such as a store version, a console screenshot or an ADR path. Every night
`scripts/boards.py close-audit` labels closed issues that have neither a verified PR nor that line `needs:verify`.

Who closes the issue a merged pull request names is `closer` in `projects.json`: `gate.sh` for Respite, the repo's own
`close-issues.yml` for Qira'at. A project without one (Hisab, whose code repos are private) is served every night by
`scripts/boards.py close-merged`. It writes the `Verified:` line only when the merged head has the verifier's PASS.
