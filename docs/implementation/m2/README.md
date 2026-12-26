# M2 Team: implementation notes

The plan is [milestones/m2-team.md](../../milestones/m2-team.md), and the requirements are in [platform-spec.md section 6](../../platform-spec.md#6-m2-team-accounts-tenants-review). These notes record what was built, stage by stage, and why.

| Stage | Note | Status |
|---|---|---|
| M2.1 Tenant scoping and the first write route (PL1.R1, R2) | [01-tenant-scoping.md](01-tenant-scoping.md) | Built |
| M2.3 Sign-in, sessions, API keys and roles (PL2) | [02-accounts-roles.md](02-accounts-roles.md) | Built; tried against a mock provider only. SCIM (R5) came in [backlog B8.3](../backlog/08-integrations.md) |
| M2.4 Audit log (PL3) and D6 retention | [03-audit-log.md](03-audit-log.md) | Built; SIEM forwarding came in [backlog B8.1](../backlog/08-integrations.md) |
| M2.2 Tenants: create, export, delete, secrets, limits (PL1) | [04-tenants.md](04-tenants.md) | Built; the other two limits came later: judge spend per day in M4.5 and storage in [backlog B7](../backlog/07-storage-limit.md) |
| M2.5 Human review and draft pull requests (PL11) | [05-review.md](05-review.md) | Built; the Langfuse mirror (R6) came in [backlog B8.2](../backlog/08-integrations.md), and the inbox in B10 |
| M2 screens S8, S9, S14, S15, S16 and the tenant switcher | [06-screens.md](06-screens.md) | Built; "last seen" in S15 added later in backlog B10 |
| M2.6 Security review | [07-security-review.md](07-security-review.md), [security-review-m2.md](../../security-review-m2.md) | Done: SR-1 (high), SR-2, SR-4 and SR-5 fixed, SR-3 mitigated, no open high; the re-run on a real VM is still to do |
| M2.7 Deploy on one VM (D5) | [08-deploy.md](08-deploy.md), [deploy/vm](../../../deploy/vm/README.md) | Built for any Linux VM and any object store; tried on the developer's machine. A real deployment needs the owner's VM and credentials |

The order differs from the plan's numbering:

- Sign-in (M2.3) comes straight after scoping, because every later write route needs its guard.
- The audit log (M2.4) comes before tenant management (M2.2), because exporting and deleting a tenant must themselves be audited.

## M2 at a glance

```mermaid
flowchart LR
    subgraph callers["Callers"]
        P["person: browser<br/>OIDC session cookie"]
        K["CI or script:<br/>API key"]
        L["developer laptop:<br/>local mode, loopback only"]
    end
    subgraph svc["evalservice/"]
        A["auth: credential to<br/>TenantContext + role"]
        G["require(action):<br/>permission table"]
        R["routes"]
        S["scoped.tx:<br/>SET app.tenant_id"]
        AU["audit chain"]
    end
    PG[("Postgres<br/>row-level security")]
    CORE["evalsuite.api<br/>(tenant-blind)"]
    P --> A
    K --> A
    L --> A
    A --> G --> R --> S --> PG
    R --> AU --> PG
    R --> CORE
```
