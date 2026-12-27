# Implementation notes

There is one page for each implementation stage. Each page gives:

- why the change was necessary;
- its high-level design (HLD);
- its low-level design (LLD);
- how it was checked;
- where it is different from the plan.

Read them in order to follow how the platform grew, and why each piece exists.

| Milestone | Plan | Stage notes |
|---|---|---|
| M1 Insight | [milestones/m1-insight.md](../milestones/m1-insight.md) | [m1/](m1/README.md) |
| M2 Team | [milestones/m2-team.md](../milestones/m2-team.md) | [m2/](m2/README.md) |
| M3 Data loop | [milestones/m3-data-loop.md](../milestones/m3-data-loop.md) | [m3/](m3/README.md) |
| M4 Operations | [milestones/m4-operations.md](../milestones/m4-operations.md) | [m4/](m4/README.md) |
| Backlog: M1 to M4 leftovers | the owner's list after M4 | [backlog/](backlog/README.md) |

The plans in [milestones/](../milestones/README.md) say what was intended. These notes say what was built and why, and they change in the same commit as the code.

Each stage note has the same parts:

1. **Why.** The technical problem that the stage solves, and what goes wrong without it.
2. **High-level design.** Where the change sits among the parts, with a diagram.
3. **Low-level design.** Modules, functions, data formats, algorithms and error paths.
4. **Alternatives.** What else was considered, and why it was not chosen.
5. **Verification.** The tests by spec id, and the checks that were run.
6. **Changes for users.** New commands, options and files.
7. **Differences from the plan, and limits.**
