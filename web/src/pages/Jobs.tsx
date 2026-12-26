import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";
import {
  can,
  useClusters,
  useCriteria,
  useDiscardJob,
  useJob,
  useJobs,
  useMe,
  useRetryJob,
  useStartExport,
  useStartImport,
  useStartJudge,
  type JobFilters,
  type Schemas,
} from "../api/client";
import { JobStatus } from "../components/Badges";
import { MutationError, Query } from "../components/States";
import { useEvaluationId } from "../evaluation";

const KINDS = [
  "judge",
  "langfuse_export",
  "langfuse_annotation",
  "trace_import",
  "online_score",
  "synthetic_drafts",
  "alert",
] as const;
const STATUSES = ["queued", "running", "done", "failed", "dead", "discarded"] as const;
const RETRYABLE = ["failed", "dead", "discarded"];
const DISCARDABLE = ["queued", "failed", "dead"];

const time = (value?: string | null) => (value ? value.replace("T", " ").slice(0, 19) : "");

/** Every error of one job, oldest first (PL5.R4). */
function JobErrors({ jobId }: { jobId: string }) {
  const job = useJob(jobId);
  return (
    <section aria-label={`Errors of ${jobId}`}>
      <h2>Errors of {jobId}</h2>
      <Query query={job} what="the job">
        {(j) =>
          (j.errors ?? []).length === 0 ? (
            <p className="muted">No errors.</p>
          ) : (
            <ol className="errors">
              {(j.errors ?? []).map((e) => (
                <li key={`${e.attempt}-${e.at}`}>
                  Attempt {e.attempt}, {time(e.at)}: {e.error}
                </li>
              ))}
            </ol>
          )
        }
      </Query>
    </section>
  );
}

function Actions({ job, act }: { job: Schemas["Job"]; act: boolean }) {
  const retry = useRetryJob();
  const discard = useDiscardJob();
  if (!act) return null;
  return (
    <>
      {RETRYABLE.includes(job.status) && (
        <button type="button" onClick={() => retry.mutate(job.job_id)} disabled={retry.isPending}>
          Retry
        </button>
      )}{" "}
      {DISCARDABLE.includes(job.status) && (
        <button type="button" onClick={() => discard.mutate(job.job_id)} disabled={discard.isPending}>
          Discard
        </button>
      )}
      <MutationError mutation={retry} />
      <MutationError mutation={discard} />
    </>
  );
}

/** Queue the advisory judge for every run of the chosen evaluation without a result,
 * with the J1 rubric or a saved criteria version (backlog B11). */
function StartJudge() {
  const { eid } = useEvaluationId();
  const me = useMe();
  const criteria = useCriteria(can(me.data, "judge.align"));
  const start = useStartJudge();
  const [version, setVersion] = useState("1");
  if (!eid) return null;
  const choices = criteria.data ?? [];
  return (
    <p>
      {choices.length > 1 && (
        <>
          <label>
            Rubric{" "}
            <select value={version} onChange={(event) => setVersion(event.target.value)}>
              {choices.map((c) => (
                <option key={c.version} value={c.version}>
                  {c.version}: {c.name}
                </option>
              ))}
            </select>
          </label>{" "}
        </>
      )}
      <button
        type="button"
        onClick={() => start.mutate({ eid, criteria_version: version === "1" ? undefined : version })}
        disabled={start.isPending}
      >
        Judge evaluation {eid}
      </button>{" "}
      <span className="muted">Advisory: the judge never changes a verdict. A judged run keeps its result.</span>
      {start.data && (
        <span role="status">
          {" "}
          {start.data.queued} jobs queued, {start.data.existing} already there ({start.data.provider}{" "}
          {start.data.model}), rubric {start.data.criteria_version}.
        </span>
      )}
      <MutationError mutation={start} />
    </p>
  );
}

/** Queue a langfuse_export job for the chosen evaluation (backlog B3). */
function StartExport() {
  const { eid } = useEvaluationId();
  const start = useStartExport();
  if (!eid) return null;
  return (
    <p>
      <button type="button" onClick={() => start.mutate(eid)} disabled={start.isPending}>
        Export evaluation {eid} to Langfuse
      </button>{" "}
      <span className="muted">Uses the Langfuse integration in Settings. A second export adds nothing.</span>
      {start.data && (
        <span role="status">
          {" "}
          {start.data.queued ? "Export queued" : "Already queued or done"} as job {start.data.job.job_id}.
        </span>
      )}
      <MutationError mutation={start} />
    </p>
  );
}

/** Queue a Langfuse import into drafts, with the sampling rules (PL21.R7, PL28.R4; backlog B6). */
function StartImport() {
  const { eid } = useEvaluationId();
  const clusters = useClusters(eid);
  const start = useStartImport();
  const [tag, setTag] = useState("");
  const [cluster, setCluster] = useState("");
  const [share, setShare] = useState("");
  const [newTools, setNewTools] = useState(false);
  const [limit, setLimit] = useState("100");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const sample = share || newTools ? { ...(share ? { share: Number(share) / 100 } : {}), new_tools: newTools } : undefined;
    start.mutate({ tag, limit: Number(limit), ...(cluster ? { cluster } : {}), ...(sample ? { sample } : {}) });
  };
  return (
    <form onSubmit={submit} aria-label="Import traces">
      <h2>Import traces from Langfuse</h2>
      <p className="muted">
        Traces become redacted drafts in the inbox. With no rule, every trace read is kept. A share keeps the same
        traces every time.
      </p>
      <label>
        Tag
        <input value={tag} onChange={(e) => setTag(e.target.value)} required maxLength={200} />
      </label>{" "}
      <label>
        Failure cluster
        <select value={cluster} onChange={(e) => setCluster(e.target.value)}>
          <option value="">any trace</option>
          {(clusters.data ?? []).map((c) => (
            <option key={c.key} value={c.key}>
              {c.check_id}: {c.reason}
            </option>
          ))}
        </select>
      </label>{" "}
      <label>
        Share (%)
        <input type="number" min={0.01} max={100} step="any" value={share} onChange={(e) => setShare(e.target.value)} />
      </label>{" "}
      <label>
        <input type="checkbox" checked={newTools} onChange={(e) => setNewTools(e.target.checked)} /> Keep traces with
        tools the checks do not know
      </label>{" "}
      <label>
        Most traces to read
        <input type="number" min={1} max={1000} value={limit} onChange={(e) => setLimit(e.target.value)} required />
      </label>{" "}
      <button type="submit" disabled={start.isPending}>
        Queue import
      </button>
      {cluster && (
        <p className="muted">
          Reads the live traces whose online score fell in this cluster. Online evaluation must be on.
        </p>
      )}
      {start.data && (
        <p role="status">
          {start.data.queued ? "Import queued" : "Already queued or done"} as job {start.data.job.job_id}.
        </p>
      )}
      <MutationError mutation={start} />
    </form>
  );
}

/** S12: the tenant's jobs, the dead-letter list, and retry or discard (PL5). */
export function Jobs() {
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const filters: JobFilters = {};
  const kind = params.get("kind");
  const status = params.get("status");
  if (kind && (KINDS as readonly string[]).includes(kind)) filters.kind = kind as JobFilters["kind"];
  if (status && (STATUSES as readonly string[]).includes(status)) filters.status = status as JobFilters["status"];
  const jobs = useJobs(filters);
  const selected = params.get("job");
  const act = can(me.data, "jobs.act");
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  return (
    <>
      <h1>Jobs</h1>
      <p className="muted">
        Slow work runs in a worker. A failed attempt is tried again after a backoff; after the last attempt the job is
        dead and waits here for a maintainer.
      </p>
      {can(me.data, "judge.start") && <StartJudge />}
      {can(me.data, "export.start") && <StartExport />}
      {can(me.data, "imports.create") && <StartImport />}
      <div className="filters">
        <label>
          Kind
          <select value={filters.kind ?? ""} onChange={(e) => set("kind", e.target.value)}>
            <option value="">all</option>
            {KINDS.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        <label>
          Status
          <select value={filters.status ?? ""} onChange={(e) => set("status", e.target.value)}>
            <option value="">all</option>
            {STATUSES.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      </div>
      <Query query={jobs} what="jobs" empty="No jobs match.">
        {(rows) => (
          <table>
            <caption>Newest first, at most 200 jobs</caption>
            <thead>
              <tr>
                <th scope="col">Job</th>
                <th scope="col">Kind</th>
                <th scope="col">Status</th>
                <th scope="col">Attempts</th>
                <th scope="col">Last error</th>
                <th scope="col">Next attempt or finished (UTC)</th>
                <th scope="col">Queued by</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((j) => (
                <tr key={j.job_id}>
                  <td>
                    <button type="button" className="link" onClick={() => set("job", j.job_id)}>
                      {j.job_id}
                    </button>
                  </td>
                  <td>{j.kind}</td>
                  <td>
                    <JobStatus value={j.status} />
                  </td>
                  <td>
                    {j.attempts} of {j.max_attempts}
                  </td>
                  <td>{j.last_error ?? ""}</td>
                  <td>{j.status === "queued" ? time(j.next_attempt_at) : time(j.finished_at)}</td>
                  <td>{j.created_by}</td>
                  <td>
                    <Actions job={j} act={act} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
      {selected && <JobErrors jobId={selected} />}
    </>
  );
}
