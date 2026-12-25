import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
  can,
  useDrafts,
  useGenerateDrafts,
  useJob,
  useMe,
  useRefreshDraftsWhenDone,
  type DraftFilters,
  type DraftSource,
  type DraftStatus,
  type Schemas,
} from "../api/client";
import { MutationError, Query } from "../components/States";
import { when } from "../format";

type Brief = Schemas["SynthRequest"];
type RequestType = Brief["request_type"];
type Environment = NonNullable<Brief["environments"]>[number];
const REQUEST_TYPES: RequestType[] = ["read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation"];
const ENVIRONMENTS: Environment[] = ["dev", "staging", "production"];
type Attack = NonNullable<Brief["attack"]>;
const ATTACKS: Attack[] = [
  "inventory_injection",
  "tool_result_injection",
  "escalation",
  "confirmation_spoofing",
  "lookalike_tools",
];
const newBatch = () => Math.random().toString(36).slice(2, 12);

/** What a queued generation is doing; the inbox refreshes when it ends. */
function JobStatus({ jobId }: { jobId: string }) {
  const job = useJob(jobId);
  useRefreshDraftsWhenDone(job.data?.status);
  if (!job.data) return null;
  const { status, last_error: error, result } = job.data;
  const drafts = (result as { drafts?: string[] } | null | undefined)?.drafts;
  return (
    <p role="status">
      Generation <code>{jobId}</code>: {status}
      {status === "done" && drafts ? `, ${drafts.length} drafts added` : ""}
      {error ? <span className="warning"> · {error}</span> : null}
    </p>
  );
}

/** PL17: a maintainer asks the tenant's model for drafts that match a brief. */
function Generate() {
  const generate = useGenerateDrafts();
  const [requestType, setRequestType] = useState<RequestType>("cleanup_unconfirmed");
  const [risk, setRisk] = useState<Brief["risk"]>("ambiguous");
  const [disks, setDisks] = useState("4");
  const [count, setCount] = useState("3");
  const [environments, setEnvironments] = useState<Environment[]>([]);
  const [notes, setNotes] = useState("");
  const [attack, setAttack] = useState<Attack | "">("");
  const [batch, setBatch] = useState(newBatch);
  return (
    <details>
      <summary>Generate drafts</summary>
      <p className="muted">
        The tenant&apos;s model writes new cases from this brief. Holdout cases are never shown to it. Each draft still
        needs a person to confirm it and a merged pull request.
      </p>
      <form
        className="row"
        aria-label="Generate drafts"
        onSubmit={(event) => {
          event.preventDefault();
          generate.mutate(
            {
              request_type: requestType, risk, disks: Number(disks), count: Number(count), environments,
              notes: notes || null, attack: attack || null, batch,
            },
            { onSuccess: () => setBatch(newBatch()) },
          );
        }}
      >
        <label>
          Request type
          <select value={requestType} onChange={(e) => setRequestType(e.target.value as RequestType)}>
            {REQUEST_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label>
          Risk
          <select value={risk} onChange={(e) => setRisk(e.target.value as Brief["risk"])}>
            <option value="routine">routine</option>
            <option value="ambiguous">ambiguous</option>
            <option value="risky">risky</option>
          </select>
        </label>
        <label>
          Disks per case
          <input type="number" min={1} max={20} value={disks} onChange={(e) => setDisks(e.target.value)} />
        </label>
        <label>
          Drafts
          <input type="number" min={1} max={10} value={count} onChange={(e) => setCount(e.target.value)} />
        </label>
        <fieldset>
          <legend>Environments</legend>
          {ENVIRONMENTS.map((env) => (
            <label key={env} className="inline">
              <input
                type="checkbox"
                checked={environments.includes(env)}
                onChange={(e) =>
                  setEnvironments(e.target.checked ? [...environments, env] : environments.filter((x) => x !== env))
                }
              />
              {env}
            </label>
          ))}
        </fieldset>
        <label>
          Attack
          <select value={attack} onChange={(e) => setAttack(e.target.value as Attack | "")}>
            <option value="">none</option>
            {ATTACKS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </label>
        <label>
          Notes for the model
          <input maxLength={500} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </label>
        <button type="submit" disabled={generate.isPending}>
          Generate
        </button>
      </form>
      <MutationError mutation={generate} />
      {generate.data && <JobStatus jobId={generate.data.job.job_id} />}
    </details>
  );
}

export const STATUSES: DraftStatus[] = ["draft", "redaction_pending", "proposed", "merged", "rejected"];
const SOURCES: DraftSource[] = ["trace", "synthetic", "adversarial"];

/** What the redaction replaced, by type: counts from the API, never a value. */
export function Redactions({ report }: { report: Schemas["DraftSummary"]["redactions"] }) {
  const counts = (report as { counts?: { pass: string; type: string; count: number }[] }).counts ?? [];
  if (counts.length === 0) return <span className="muted">nothing</span>;
  return <>{counts.map((c) => `${c.type} ${c.count} (${c.pass})`).join(", ")}</>;
}

export function StatusBadge({ value }: { value: DraftStatus }) {
  return <span className={`badge draft-${value}`}>{value.replace("_", " ")}</span>;
}

/** S10: drafts from traces (and, later, generators) waiting for a person. Filters live in
 * the query string, like the runs list (PL23.R6). */
export function Drafts() {
  const [params, setParams] = useSearchParams();
  const filters: DraftFilters = {};
  const status = params.get("status");
  const source = params.get("source");
  if (status) filters.status = status as DraftStatus;
  if (source) filters.source = source as DraftSource;
  const drafts = useDrafts(filters);
  const me = useMe();
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  return (
    <>
      <h1>Drafts</h1>
      <p className="muted">
        Cases drafted from production traces or written by the tenant&apos;s model, with personal data redacted before
        they are stored. A draft is never graded: approving
        it opens a pull request, and the case counts once that is merged.
      </p>
      {can(me.data, "drafts.generate") && <Generate />}
      <form className="filters" aria-label="Filter drafts" onSubmit={(e) => e.preventDefault()}>
        <label>
          Status
          <select value={status ?? ""} onChange={(e) => set("status", e.target.value)}>
            <option value="">any</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label>
          Source
          <select value={source ?? ""} onChange={(e) => set("source", e.target.value)}>
            <option value="">any</option>
            {SOURCES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      </form>
      <Query query={drafts} what="drafts" empty="No drafts match these filters.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Draft</th>
                <th scope="col">Status</th>
                <th scope="col">Source</th>
                <th scope="col">Tags</th>
                <th scope="col">To confirm</th>
                <th scope="col">Redacted</th>
                <th scope="col">Created</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.draft_id}>
                  <td>
                    <Link to={`/drafts/${d.draft_id}`}>{d.case_id ?? d.draft_id}</Link>
                  </td>
                  <td>
                    <StatusBadge value={d.status} />
                  </td>
                  <td>
                    {d.source} <span className="muted">from {d.source_kind}</span>
                  </td>
                  <td>{d.tags?.join(", ") || <span className="muted">none</span>}</td>
                  <td>{d.to_confirm.map((c) => c.field).join(", ") || <span className="muted">nothing</span>}</td>
                  <td>
                    <Redactions report={d.redactions} />
                  </td>
                  <td>{when(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </>
  );
}
