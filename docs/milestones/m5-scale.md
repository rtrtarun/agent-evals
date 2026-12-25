# M5 Scale: implementation plan

**Status: plan only. Nothing here is built.** What each feature must do is in [platform-spec.md section 9](../platform-spec.md#9-m5-scale-release-kubernetes-online-evaluation). This page says how to build it.

| | |
|---|---|
| Goal | Release safely, run as an organisation-wide service, and score live traffic. |
| Features | PL8, PL9, PL22 (unless D14 moved it to M4); the S1 online panel |
| Runs where | A Kubernetes cluster (D5), with staging and production namespaces |
| New tools | Container build, signing (cosign), SBOM (syft), Helm, a load-test tool (k6). These are build and deploy tools, not runtime dependencies of `evalsuite/`. |
| Rough size | 6 engineer-weeks (3 if PL22 was done in M4) |

---

## 1. Entry gate

| Item | Needed for | Recommendation |
|---|---|---|
| Owner signs off M3 and M4 | Everything | |
| D5 The cluster, registry and secret store | M5.2 | Managed Kubernetes, with managed Postgres, Redis and object storage |
| D11 Online sampling rate | M5.3 | 5% of traces, at most 10,000 a day per tenant |
| D15 Licence | M5.1 (images and the Marketplace) | A permissive licence, chosen before the first public release |
| GitHub environment protection for `production` | M5.1 | Owner as the required reviewer |

---

## 2. Design choices

- **One image, three roles.** The same image runs `api`, `worker` or `scheduler`, chosen by its command, so every role is the same build.
- **Base images are pinned by digest**, and the build is reproducible from the tag.
- **Production deploys only from a signed tag, with owner approval** (PL8.R4). Staging deploys from `main` automatically.
- **Online sampling is deterministic.** A trace is sampled when `sha256(trace_id) mod 10000 < rate × 10000`, so the same traces are always picked, and a re-run scores the same set.
- **Online scores are labelled `online` everywhere**, kept in their own table, and never mixed into offline verdict counts (PL22.R2).

---

## 3. Work packages

### M5.1 CI/CD and release (PL8)

**Covers** PL8.R1–R5, PL8.T1–T2. **Size** 6 days.

**Build**

1. PL8.R1 already runs on every pull request in M0 (tests on 3.10 and 3.13, determinism, current reports, the action). Extend it with the service tests and the adversarial suite from M3.
2. `Dockerfile`: a multi-stage build on a digest-pinned slim Python base. It runs as a non-root user with a read-only root filesystem.
3. `.github/workflows/release.yml`, triggered by a `v*.*.*` tag:
   - build and push to the registry;
   - make an SBOM with syft and attach it;
   - sign the image and the SBOM with cosign, keyless through GitHub OIDC;
   - move the `vX` tag for the action (PL8.R3);
   - deploy to staging with Helm.
4. Production uses a separate job with `environment: production`, which waits for the owner's approval (PL8.R4).
5. Should: a release gate that runs the sample suite and refuses on any label mismatch or unexpected regression (PL8.R5).

**Tests:**

- PL8.T1: tag `v1.0.0` on a test registry. The image verifies with `cosign verify`, the SBOM is attached, and staging is updated.
- PL8.T2: a test pull request that adds a timestamp to `report.json` fails the determinism step. Close it afterwards.

### M5.2 Kubernetes deployment (PL9)

**Covers** PL9.R1–R5, PL9.T1–T2. **Size** 7 days. **Needs** D5.

**Build**

1. `deploy/helm/evals/`, a chart with three deployments: `api` (stateless, at least 2 replicas), `worker` and `scheduler` (one replica, with leader election by a Postgres advisory lock) (PL9.R1).
2. Postgres, Redis and object storage are managed services, reached through secrets. Langfuse runs from its own chart in its own namespace (PL9.R2).
3. Requests, limits, liveness and readiness probes (`/health`, plus a database ping for readiness), and a pod disruption budget for `api` with `minAvailable: 1` (PL9.R3).
4. NetworkPolicy (PL9.R4):
   - default deny on egress;
   - `worker` may reach the model provider, Langfuse, Postgres and object storage;
   - `api` may reach Postgres and object storage only.
5. Should: `api` autoscales on CPU with an HPA, and `worker` on queue depth, through a custom metric from `evals_jobs{status="queued"}` (PL9.R5).
6. A runbook in `deploy/helm/README.md` covers install, upgrade, rollback, secret rotation, and restoring from backup.

**Tests:**

- PL9.T1: a k6 script drives `api` until the HPA scales from 2 to 6 pods, then stops; it records zero failed requests while scaling up and back down. Run in staging.
- PL9.T2: from an `api` pod, a connection to the model provider times out.
- `helm lint` and `helm template` run in CI, and the rendered manifests are checked with a policy tool for probes, limits and non-root.

### M5.3 Online evaluation (PL22)

**Covers** PL22.R1–R4, PL22.T1–T2. **Size** 6 days. Skip if D14 moved it to M4.

**Build**

1. The scheduler polls new traces per tenant, from Langfuse or from an OTLP receiver. It applies D11's rate with the deterministic hash and queues `online_score` jobs.
2. The job maps the trace with M3.2's mapper. The inventory comes from the tool results recorded in the trace, then the job calls `evalsuite.api.evaluate_case` (PL22.R1).
3. Scores go to an `online_scores` table and are written back to the trace in Langfuse as `online.verdict` and one score per check (PL22.R3).
4. Failing traces feed PL18's alerts and PL21's sampling as draft candidates (PL22.R4).
5. The S1 online panel shows the online pass rate by day and the worst checks, labelled "online: the inventory is what the assistant saw".

**Tests:**

- PL22.T1: a replayed live trace gets the same check results as the same content graded offline.
- PL22.T2: plant a drop in a fixture stream and see one alert.
- Sampling picks the same trace ids on two runs.

---

## 4. Order and pull requests

| PR | Work packages | Merge after |
|---|---|---|
| 1 | Dockerfile and release workflow (M5.1), on a test registry | Entry gate, D15 |
| 2 | Helm chart, network policy, probes (M5.2) | PR 1, D5 |
| 3 | Autoscaling and load test | PR 2 |
| 4 | Online evaluation (M5.3), if not done in M4 | D11 |
| 5 | Production environment, runbooks, docs and close-out | All |

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#9-m5-scale-release-kubernetes-online-evaluation)) | How it is shown |
|---|---|
| 1. A tagged release builds a signed image with an SBOM and deploys to staging by Helm | PL8.T1 |
| 2. The API scales from 2 to 6 pods and back with no failed request | PL9.T1 report from k6 |
| 3. Online scores appear, labelled "online", and a planted drop alerts | PL22.T1, PL22.T2 |
| Core rules | The release image's `report.json` for the samples is byte-identical to CI's |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Scheduler runs twice | Nightly jobs duplicated | Leader election by advisory lock, and idempotent job keys |
| Online inventory is wrong | Live scores mislead | The "online" label everywhere; online scores never count as verdicts |
| Network policy too strict | Workers cannot reach providers | Test every allowed path in staging; PL9.T2 tests a denied one |
| Signing keys or OIDC misconfigured | Releases unsigned | Keyless signing; the release fails if `cosign verify` fails |
| Cost of a cluster for a small team | Waste | Keep the VM deploy from M2 as a supported option |

## 7. Not in M5

Packs, multi-turn cases and simulated users (M6).
