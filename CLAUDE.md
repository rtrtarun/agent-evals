# CLAUDE.md

Claude Code loads this file at the start of every session. The project rules live in `agents.md` and are imported here, so there is one source of truth.

@agents.md

Keep rules in `agents.md`, not here, so they cannot drift.

## Claude Code setup

Subagents are in `.claude/agents/`, skills in `.claude/skills/`, shared settings in `.claude/settings.json`. See [docs/claude-code.md](docs/claude-code.md).
