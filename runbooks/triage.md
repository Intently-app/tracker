# Prioritising (any LLM)

Score each task on impact on installs, revenue or retention (1–5), urgency (deadline, decay, or
blocking others; 1–5) and effort (S=1, M=2, L=3). Priority = (impact × urgency) / effort:
≥ 8 → P0, 4–8 → P1, 2–4 → P2, < 2 → P3. Put a task in the quarter when its dependencies clear.
Propose changes as a comment; the owner applies them.

Triage one project at a time (`scripts/triage.py` with `PROJECT=<slug>`, or `state.py <slug>` as your input), so
the prompt stays small as the number of projects grows.

## Keeping the lists small

- **Icebox:** `python3 scripts/hygiene.py icebox` lists P3 (or unprioritised) issues untouched for 60 days; the weekly
  digest shows the same list. Only the owner decides; `--apply` closes them as not planned with the label `icebox`
  (reopen one to bring it back).
- **State to refresh:** `python3 scripts/hygiene.py stale-state` lists issues whose `## State` is older than their
  newest comment, or with 15+ comments and no State. Whoever touches one next rewrites its State first.
- **Done work leaves the Hub:** the nightly reconcile archives Hub items closed more than 14 days ago (still on
  the Hub's archive, restorable).
- **A project on hold:** `python3 scripts/boards.py lifecycle <slug> paused --apply` (or `archived`, or back to
  `active`) switches its Hub workflow off and leaves it out of the reconcile, hygiene and the per-project lines.
