# Ending a session and finishing code

## At the end of every session (required)

For each issue you touched:
- **Done and verified:** close it with a comment that says what changed, where (commit, PR, deploy
  id), and how it was verified. Work that sits on a branch is not done yet: see "Finished code" below.
- **Partly done:** comment with done / not done / exact next step. Update the field:
  `python3 scripts/fields.py set <repo>#<n> "Next step=<the exact next action>"`.
- **Waiting:** add `blocked` and set `python3 scripts/fields.py set <repo>#<n> "Stage=Blocked" "Blocked on=<who or
  what, since when>"`.

In every case, rewrite the issue's `## State` section (see [start-work.md](start-work.md)) so the next agent
needs only the body.

Also file, before you stop (see [filing.md](filing.md)):
- every new bug you noticed, even if you didn't fix it (label `bug`);
- every follow-up the work revealed;
- every step you handed to the owner (label `needs:human`).

**Never leave state only in chat.** If it isn't in an issue, it is lost.

## Finished code: the pull request is the trigger

Code is done when it is on `main`, not when the branch is pushed. Agents never merge and never close
a finished code task by hand. The pull request does both:

1. Push the branch and open a pull request. Put `Closes <issue repo>#<n>` in its description
   (just `Closes #<n>` when the issue lives in the PR's own repo)
   and add the label `auto:merge`.
2. Comment on the issue with what changed, the commit, the pull request and the test result. Leave it
   open, Stage In progress, `Next step`: "merges itself when checks pass".
3. When the pull request's checks pass it merges itself, and the merge closes the issue with a comment
   pointing at the merge commit.

If something is left (an owner-only step, a failing check, a follow-up), write `Part of
<issue repo>#<n>` instead of `Closes`, so the merge does not close the issue. A pull request
that changes `.github/` never auto-merges; the owner merges it. In a repo that has no `auto:merge`
workflow yet, open the pull request the same way and write "owner: merge" in `Next step`.

What has to be true before the merge: [done-and-verify.md](done-and-verify.md).
