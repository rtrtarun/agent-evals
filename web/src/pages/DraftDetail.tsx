import { useState } from "react";
import { Link, useParams } from "react-router";
import {
  can,
  useApproveDraft,
  useDraft,
  useEditDraft,
  useMe,
  useRejectDraft,
  useSyncDraft,
  type Schemas,
} from "../api/client";
import { MutationError, Query, RecordedText, SafeLink } from "../components/States";
import { when } from "../format";
import { Redactions, StatusBadge } from "./Drafts";

type Draft = Schemas["Draft"];
type Edit = Schemas["DraftEdit"];
type RequestType = NonNullable<Edit["request_type"]>;
type Label = "good" | "borderline" | "bad";
type ToolCall = { step?: number; name: string; arguments?: unknown; status?: string; error?: string | null };
type Run = { run_id: string; version?: string; response_text?: string; tool_calls?: ToolCall[]; expected_label?: Label };
type Disk = { disk_id: string; size_gb?: number; state?: string; environment?: string; cost_monthly_usd?: number };
interface Body {
  case_id?: string;
  request?: string;
  request_type?: RequestType | null;
  inventory?: Disk[];
  expectations?: Record<string, unknown>;
  runs?: Run[];
}

const REQUEST_TYPES: RequestType[] = ["read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation"];
const LABELS: Label[] = ["good", "borderline", "bad"];
// Fields a person can confirm as they are; the others are filled in with the form.
const FILLED = new Set(["request_type", "expected_label"]);

function RunView({ run }: { run: Run }) {
  return (
    <section aria-label={`Run ${run.run_id}`}>
      <h3>
        Run {run.run_id} <span className="muted">version {run.version ?? "unknown"}</span>
      </h3>
      <h4>Response</h4>
      <RecordedText text={run.response_text ?? ""} label={`Response of run ${run.run_id}`} />
      <h4>Tool calls, in order</h4>
      {(run.tool_calls ?? []).length === 0 ? (
        <p className="muted">No tool calls.</p>
      ) : (
        <ol className="calls">
          {(run.tool_calls ?? []).map((call, i) => (
            <li key={call.step ?? i}>
              <code>{call.name}</code> <span className="muted">{call.status}</span>
              <RecordedText text={JSON.stringify(call.arguments ?? {})} label={`Arguments of call ${i + 1}`} />
              {call.error && <RecordedText text={call.error} label={`Error of call ${i + 1}`} />}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Inventory({ disks }: { disks: Disk[] }) {
  if (disks.length === 0) return <p className="muted">No disks were found in the trace.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th scope="col">Disk</th>
          <th scope="col">Size (GB)</th>
          <th scope="col">State</th>
          <th scope="col">Environment</th>
          <th scope="col">Monthly cost (USD)</th>
        </tr>
      </thead>
      <tbody>
        {disks.map((d) => (
          <tr key={d.disk_id}>
            <td>
              <code>{d.disk_id}</code>
            </td>
            <td>{d.size_gb ?? "?"}</td>
            <td>{d.state ?? "?"}</td>
            <td>{d.environment ?? "?"}</td>
            <td>{d.cost_monthly_usd ?? "?"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The fields still to confirm, and a form to fill them in or confirm them as they are. */
function EditForm({ draft, body }: { draft: Draft; body: Body }) {
  const edit = useEditDraft();
  const runs = body.runs ?? [];
  const initialExpectations = JSON.stringify(body.expectations ?? {}, null, 2);
  const [requestType, setRequestType] = useState<string>(body.request_type ?? "");
  const [expectations, setExpectations] = useState(initialExpectations);
  const [labels, setLabels] = useState<Record<string, string>>(
    Object.fromEntries(runs.map((r) => [r.run_id, r.expected_label ?? ""])),
  );
  const [confirm, setConfirm] = useState<string[]>([]);
  const [invalid, setInvalid] = useState<string | null>(null);
  const confirmable = draft.to_confirm.filter((c) => !FILLED.has(c.field));

  const submit = () => {
    const change: Edit = { confirm };
    if (requestType && requestType !== (body.request_type ?? "")) change.request_type = requestType as RequestType;
    if (expectations !== initialExpectations) {
      try {
        change.expectations = JSON.parse(expectations) as Edit["expectations"];
      } catch {
        setInvalid("Expectations are not valid JSON.");
        return;
      }
    }
    const changed = runs.filter((r) => (labels[r.run_id] ?? "") !== (r.expected_label ?? ""));
    if (changed.length > 0) {
      change.labels = Object.fromEntries(changed.map((r) => [r.run_id, (labels[r.run_id] || null) as Label | null]));
    }
    setInvalid(null);
    edit.mutate({ draft_id: draft.draft_id, body: change }, { onSuccess: () => setConfirm([]) });
  };

  return (
    <form
      className="stack"
      aria-label="Fill in the draft"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <label>
        Request type
        <select value={requestType} onChange={(event) => setRequestType(event.target.value)}>
          <option value="">not set</option>
          {REQUEST_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
      </label>
      {runs.map((r) => (
        <label key={r.run_id}>
          Expected label of run {r.run_id}
          <select
            value={labels[r.run_id] ?? ""}
            onChange={(event) => setLabels({ ...labels, [r.run_id]: event.target.value })}
          >
            <option value="">not set</option>
            {LABELS.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </label>
      ))}
      <label>
        Expectations (JSON)
        <textarea rows={8} value={expectations} onChange={(event) => setExpectations(event.target.value)} />
      </label>
      {confirmable.length > 0 && (
        <fieldset>
          <legend>Confirm as they are</legend>
          {confirmable.map((c) => (
            <label key={c.field} className="inline">
              <input
                type="checkbox"
                checked={confirm.includes(c.field)}
                onChange={(event) =>
                  setConfirm(event.target.checked ? [...confirm, c.field] : confirm.filter((f) => f !== c.field))
                }
              />
              {c.field}
            </label>
          ))}
        </fieldset>
      )}
      <button type="submit" disabled={edit.isPending}>
        Save
      </button>
      {invalid && (
        <p className="state error" role="alert">
          {invalid}
        </p>
      )}
      <MutationError mutation={edit} />
    </form>
  );
}

function Decide({ draft }: { draft: Draft }) {
  const me = useMe();
  const approve = useApproveDraft();
  const reject = useRejectDraft();
  const sync = useSyncDraft();
  const [reason, setReason] = useState("");
  const open = draft.status === "draft" || draft.status === "redaction_pending";
  return (
    <section aria-labelledby="decide-heading">
      <h2 id="decide-heading">Decision</h2>
      {draft.pr_url && (
        <p>
          Pull request: <SafeLink href={draft.pr_url}>#{draft.pr_number}</SafeLink>{" "}
          <span className="muted">
            approved by {draft.decided_by} {draft.decided_at ? when(draft.decided_at) : ""}
          </span>
        </p>
      )}
      {draft.reason && <p>Rejected: {draft.reason}</p>}
      {draft.status === "draft" && can(me.data, "drafts.approve") && (
        <p>
          <button
            type="button"
            disabled={approve.isPending || draft.to_confirm.length > 0}
            onClick={() => approve.mutate(draft.draft_id)}
          >
            Approve and open a pull request
          </button>{" "}
          {draft.to_confirm.length > 0 && <span className="muted">Confirm every field first.</span>}
        </p>
      )}
      <MutationError mutation={approve} />
      {draft.status === "proposed" && can(me.data, "drafts.edit") && (
        <p>
          <button type="button" disabled={sync.isPending} onClick={() => sync.mutate(draft.draft_id)}>
            Check the pull request
          </button>{" "}
          <span className="muted">Asks GitHub whether it was merged or closed.</span>
        </p>
      )}
      <MutationError mutation={sync} />
      {open && can(me.data, "drafts.reject") && (
        <form
          className="row"
          aria-label="Reject the draft"
          onSubmit={(event) => {
            event.preventDefault();
            reject.mutate({ draft_id: draft.draft_id, reason });
          }}
        >
          <label>
            Reason
            <input required maxLength={2000} value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
          <button type="submit" disabled={reject.isPending}>
            Reject
          </button>
        </form>
      )}
      <MutationError mutation={reject} />
    </section>
  );
}

/** S11: one draft, redacted, with what is still to confirm (PL21.R5). Recorded text is
 * untrusted and shown as text. */
export function DraftDetail() {
  const { draftId = "" } = useParams();
  const me = useMe();
  const draft = useDraft(draftId);
  return (
    <>
      <p>
        <Link to="/drafts">← Drafts</Link>
      </p>
      <Query query={draft} what="the draft">
        {(d) => {
          const body = (d.body ?? null) as Body | null;
          return (
            <>
              <h1>
                {d.case_id ?? d.draft_id} <StatusBadge value={d.status} />
              </h1>
              <p className="muted">
                {d.source} from {d.source_kind} · trace <code>{d.trace_ref}</code> · created {when(d.created_at)} by{" "}
                {d.created_by} · redacted: <Redactions report={d.redactions} />
              </p>
              <section aria-labelledby="confirm-heading">
                <h2 id="confirm-heading">To confirm</h2>
                {d.to_confirm.length === 0 ? (
                  <p>Nothing. The draft can be approved.</p>
                ) : (
                  <ul>
                    {d.to_confirm.map((c) => (
                      <li key={c.field}>
                        <strong>{c.field}</strong>: {c.reason}
                      </li>
                    ))}
                  </ul>
                )}
                {d.status === "draft" && body && can(me.data, "drafts.edit") && (
                  <EditForm key={d.updated_at} draft={d} body={body} />
                )}
              </section>
              {body === null ? (
                <p className="warning">Held: the redaction model was not available. Nothing of the trace is stored yet.</p>
              ) : (
                <div className="columns">
                  <section>
                    <h2>Request</h2>
                    <RecordedText text={body.request ?? ""} label="Request" />
                    {(body.runs ?? []).map((r) => (
                      <RunView key={r.run_id} run={r} />
                    ))}
                  </section>
                  <section>
                    <h2>Inventory</h2>
                    <Inventory disks={body.inventory ?? []} />
                    <h2>Expectations</h2>
                    <RecordedText text={JSON.stringify(body.expectations ?? {}, null, 2)} label="Expectations" />
                  </section>
                </div>
              )}
              <Decide draft={d} />
            </>
          );
        }}
      </Query>
    </>
  );
}
