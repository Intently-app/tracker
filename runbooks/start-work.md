# Starting a session and working on a task

Read [AGENTS.md](../AGENTS.md) first (trust rule, what to read and in what order).

## At the start of a session

1. Read the project's state, not the issue list: `python3 scripts/state.py <slug>`. Its "Selected for an agent"
   section is the queue. With no project in mind, `python3 scripts/state.py` lists every project in one line each;
   the whole queue is `gh search issues --owner Intently-app --label agent:ready --state open`.
2. If the owner asked for something specific, find its issue first:
   `gh issue list -R <issue repo> --search "<words>" --state all` (the issue repo is in `state.py <slug>`'s header). If there is none, create one before
   starting work (see [filing.md](filing.md)).
3. Open the one issue you will work on: `gh issue view <n> -R <repo> --json title,body`. Read its `## State`
   section first; read the comments (`--comments`) only if the State section and body leave a question open.

## While working

- Comment on the issue when you start, with what you plan to do. Remove `agent:ready`. Set its Stage (the
  task status) to In progress: `python3 scripts/fields.py set <issue repo>#<n> "Stage=In progress"`.
- Do the work in the repo named in `Code repo`. Reference the task in commits and PRs as
  `<issue repo>#<n>` (a full reference works across repos and accounts).
- Never do anything under `needs:human` yourself. Write the exact steps for the owner in a comment.

## The `## State` section (the handoff)

Every issue an agent works on carries a short `## State` section at the **top of its body**, so the next agent
reads 10 lines instead of the whole comment thread. Keep it under about 15 lines and overwrite it (don't append):

```markdown
## State
_Updated 2026-12-03 by <agent>._
- **Done:** what is finished, with links (commit, PR, deploy id).
- **Not done:** what is left.
- **Next step:** the exact next action.
- **Blocked on:** who or what, since when (or "nothing").
- **Decisions:** anything the next agent must not re-open, with a link to where it was decided.

---
<the original body, unchanged>
```

Update it with `gh issue edit <n> -R <repo> --body-file <file>` (read the current body first; change only the
State section). The comment you post at the end of a session is still required; the State section is its summary.
