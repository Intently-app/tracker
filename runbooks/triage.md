# Prioritising (any LLM)

Score each task on impact on installs, revenue or retention (1–5), urgency (deadline, decay, or
blocking others; 1–5) and effort (S=1, M=2, L=3). Priority = (impact × urgency) / effort:
≥ 8 → P0, 4–8 → P1, 2–4 → P2, < 2 → P3. Put a task in the quarter when its dependencies clear.
Propose changes as a comment; the owner applies them.

Triage one project at a time (`scripts/triage.py` with `PROJECT=<slug>`, or `state.py <slug>` as your input), so
the prompt stays small as the number of projects grows.
