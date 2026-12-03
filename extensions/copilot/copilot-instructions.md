# AI Instructions

Follow `AGENTS.md` at the repository root. Read it first if it is not already in your context.

## GitHub Copilot layout

- `.github/instructions/*.instructions.md` hold the path-scoped rules; Copilot applies them through `applyTo`.
  On-demand rules stay in `.agent/rules/`; read one only when `AGENTS.md` or a loaded skill points to it.
- Skills live in `.agents/skills/<name>/SKILL.md`. Do not read the copies in `.agent/skills/`.
- Workflows live in `.agent/workflows/`; read one when the request matches it.
- The `explorer` agent in `.github/agents/` is a read-only scout. Use it only as `AGENTS.md` "Scale the process
  to the task" allows.
