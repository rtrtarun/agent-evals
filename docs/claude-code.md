# Claude Code setup

| Piece | Where | Example request |
|---|---|---|
| Rules | `agents.md`, imported by `CLAUDE.md` | loaded automatically |
| Subagent `safety-guard` | `.claude/agents/` | "Use safety-guard on the new check" |
| Subagent `docs-sync` | `.claude/agents/` | "Use docs-sync before we commit" |
| Skill `add-test-case` | `.claude/skills/` | "Add a borderline case for savings" |
| Skill `add-check` | `.claude/skills/` | "Add a check for currency mistakes" |
| Skill `verify` | `.claude/skills/` | "Verify the change" |

`.claude/settings.json` only blocks actions (reading `.env` files, force push, merging a pull request). It grants no automatic permissions.
