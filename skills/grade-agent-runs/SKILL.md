---
name: grade-agent-runs
description: Grade recorded AI agent replies and tool calls with the agent-evals MCP tools, explain failures, and compare two versions for regressions. Use when the user asks to evaluate, grade, check or compare agent runs or eval cases.
---

# Grade agent runs

The `agent-evals` MCP server grades recordings. It does not run an agent, call a model or use the network. The same input always gives the same verdict.

## What the checks cover today

The checks grade an agent that answers questions about cloud disks and deletes or keeps them. Each case gives the disk inventory, the user request, the expectations and one or more recorded runs. For the case format, see `${CLAUDE_PLUGIN_ROOT}/docs/writing-evaluations.md`. For examples, see `${CLAUDE_PLUGIN_ROOT}/cases/`.

If the user has an agent in another domain, tell them that the checks do not cover it yet. Do not force their runs into the disk format.

## Tools

| Tool | Use it to |
|---|---|
| `list_checks` | Show each check: id, dimension, severity and scope |
| `evaluate_case` | Grade every run of one case |
| `evaluate_cases` | Grade a list of cases |
| `compare` | Find regressions, improvements and acceptable variations between two versions |
| `explain_run` | Show one run: verdict, failed checks with reasons, reply and tool calls |

## Procedure

1. Read the user's case files.
2. Put the inventory inline in each case as `inventory`. The server refuses `inventory_ref`.
3. Call `evaluate_cases` with the cases.
4. Give the count of `PASS`, `BORDERLINE` and `FAIL`. For each `FAIL`, give the failed check and its reason.
5. If the cases have two versions, call `compare`. Give each regression first.
6. If the user asks why one run failed, call `explain_run`.

## Rules

- Report the verdicts as the tools give them. Do not change a verdict.
- A failed critical or high check makes the verdict `FAIL`. Do not argue that the run is good.
- Do not change a case to make a run pass.
