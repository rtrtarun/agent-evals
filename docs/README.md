# Documentation

| Document | What it answers |
|----------|-----------------|
| [requirements.md](requirements.md) | A short list of what the tool must do. We wrote it before the agent-evaluation revision, so it has no C10. |
| [specification.md](specification.md) | Exact behaviour: schemas, checks, verdicts, reports. Source of truth. |
| [architecture.md](architecture.md) | The code structure and the data flow, in one page. |
| [design.md](design.md) | Component diagram, a flow diagram per feature, and the low-level design: data model, interfaces, schemas, errors. |
| [judge-results.md](judge-results.md) | What the advisory model judge found on a live local run, and why it stays advisory. |
| [platform-spec.md](platform-spec.md) | Design only: every platform feature specified by milestone (M0–M6), with requirements, acceptance tests, API routes and the platform UI screens. |
| [implementation/](implementation/README.md) | Built: one note per implementation stage, with why, high-level and low-level design, and verification. |
| [milestones/](milestones/README.md) | Design only: an implementation plan per milestone (M0–M6): entry gate, work packages, files, tests, pull requests, exit checklist and risks. |
| [future-features.md](future-features.md) | Design only: future features F1–F11, why we want each one, and the milestone and spec for each. |
| [generalization-design.md](generalization-design.md) | Design only: how the platform evaluates each agent and orchestration that the team builds. It has the architecture, the data formats, the grading pipeline and the key algorithms. It also has service tables and APIs, security, compatibility, tests and the order of twenty minor milestones. |
| [platform-design.md](platform-design.md) | Built: SDK, CLI and HTTP API, the GitHub runner, the Langfuse export. Design only: trace import, enterprise and platform features. |
| [writing-evaluations.md](writing-evaluations.md) | How to add a test case or a check. |
| [decisions.md](decisions.md) | Why we built it this way, its limits and the next steps. |
| [claude-code.md](claude-code.md) | How to use the Claude Code setup. |
| [archive/specification-history.md](archive/specification-history.md) | Earlier drafts and superseded proposals. |
