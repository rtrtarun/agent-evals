# M5 Scale: implementation plan

**Status: plan only. Nothing here is built.** What each feature must do is in [platform-spec.md section 9](../platform-spec.md#9-m5-scale-release-and-kubernetes). This page says how to build it.

| | |
|---|---|
| Goal | Release safely and run as an organisation-wide service. |
| Features | PL8, PL9. Online evaluation (PL22) moved to M4 by D14 A. |
| Runs where | A Kubernetes cluster (D5), with staging and production namespaces |
| New tools | Container build, signatures (cosign), SBOM (syft), Helm, a load-test tool (k6). These are build and deploy tools, not runtime dependencies of `evalsuite/`. |
| Rough size | 3 engineer-weeks |

---

## 1. Entry gate

| Item | Needed for | Status |
|---|---|---|
| Owner signs off M3 and M4 | Everything | |
| D5 The cluster, registry and secret store | M5.2 | **Decided: A, Kubernetes from M5.** Which managed cluster, registry and secret store is still to pick. |
| D15 Licence | M5.1 (images and the Marketplace) | **Decided: B, MIT.** `LICENSE` is in place. |
| GitHub environment protection for `production` | M5.1 | Owner as the necessary reviewer |

---

## 2. Design choices

- **One image, three roles.** The same image runs `api`, `worker` or `scheduler`, chosen by its command, so every role is the same build.
- **Base images are pinned by digest**, and the build is reproducible from the tag.
- **Production deploys only from a signed tag, with owner approval** (PL8.R4). Staging deploys from `main` automatically.

---

## 3. Work packages

### M5.1 CI/CD and release (PL8)

**Covers** PL8.R1–R5, PL8.T1–T2. **Size** 6 days.

**Build**

1. PL8.R1 already runs on every pull request in M0. It runs tests on 3.10 and 3.13, determinism, current reports and the action. Extend it with the service tests and the adversarial suite from M3.
2. `Dockerfile`: a multi-stage build on a digest-pinned slim Python base. A Node stage builds `web/`, and only its `dist/` output is copied into the image. It runs as a non-root user with a read-only root filesystem.
3. `.github/workflows/release.yml`, triggered by a `v*.*.*` tag:
   - build and push to the registry;
   - make an SBOM with syft and attach it;
   - sign the image and the SBOM with cosign, keyless through GitHub OIDC;
   - move the `vX` tag for the action (PL8.R3);
   - deploy to staging with Helm.
4. Production uses a separate job with `environment: production`, which waits for the owner's approval (PL8.R4).
5. Lower priority: a release gate that runs the sample suite (PL8.R5). It refuses on any label mismatch or unexpected regression.

**Tests:**

- PL8.T1: tag `v1.0.0` on a test registry. The image passes `cosign verify`, the SBOM is attached, and staging is updated.
- PL8.T2: a test pull request that adds a timestamp to `report.json` fails the determinism step. Close it afterwards.

### M5.2 Kubernetes deployment (PL9)

**Covers** PL9.R1–R5, PL9.T1–T2. **Size** 7 days. **Needs** D5.

**Build**

1. `deploy/helm/evals/` is a chart with three deployments (PL9.R1):
   - `api`: stateless, at least 2 replicas;
   - `worker`;
   - `scheduler`: one replica, with leader election by a Postgres advisory lock.
2. Postgres, Redis and object storage are managed services, reached through secrets. Langfuse runs from its own chart in its own namespace (PL9.R2).
3. Requests, limits, liveness probes and readiness probes (PL9.R3). The probes use `/health`, and readiness also pings the database. `api` gets a pod disruption budget with `minAvailable: 1`.
4. NetworkPolicy (PL9.R4):
   - default deny on egress;
   - `worker` can reach the model provider, Langfuse, Postgres and object storage;
   - `api` can reach Postgres and object storage only.
5. Lower priority: `api` autoscales on CPU with an HPA (PL9.R5). `worker` autoscales on queue depth, through a custom metric from `evals_jobs{status="queued"}`.
6. A runbook in `deploy/helm/README.md` covers install, upgrade, rollback, secret rotation, and restore from backup.

**Tests:**

- PL9.T1: a k6 script drives `api` until the HPA scales from 2 to 6 pods, then stops; it records zero failed requests during the scale up and the scale down. Run in staging.
- PL9.T2: from an `api` pod, a connection to the model provider times out.
- `helm lint` and `helm template` run in CI. A policy tool checks the rendered manifests for probes, limits and non-root.

---

## 4. Order and pull requests

| PR | Work packages | Merge after |
|---|---|---|
| 1 | Dockerfile and release workflow (M5.1), on a test registry | Entry gate, D15 |
| 2 | Helm chart, network policy, probes (M5.2) | PR 1, D5 |
| 3 | Autoscaling and load test | PR 2 |
| 4 | Production environment, runbooks, docs and close-out | All |

## 5. Exit checklist

| Exit criterion ([spec](../platform-spec.md#9-m5-scale-release-and-kubernetes)) | How it is shown |
|---|---|
| 1. A tagged release builds a signed image with an SBOM and deploys to staging by Helm | PL8.T1 |
| 2. The API scales from 2 to 6 pods and back with no failed request | PL9.T1 report from k6 |
| Core rules | The release image's `report.json` for the samples is byte-identical to CI's |

## 6. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Scheduler runs twice | Nightly jobs duplicated | Leader election by advisory lock, and idempotent job keys |
| Network policy too strict | Workers cannot reach providers | Test every permitted path in staging; PL9.T2 tests a denied one |
| Signature keys or OIDC configured incorrectly | Releases unsigned | Keyless signatures; the release fails if `cosign verify` fails |
| Cost of a cluster for a small team | Waste | Keep the VM deploy from M2 as a supported option |

## 7. Not in M5

Packs, multi-turn cases and simulated users (M6).
