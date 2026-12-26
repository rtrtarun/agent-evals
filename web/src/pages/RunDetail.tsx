import { Link, useParams } from "react-router";
import { useChecks, useReviewQueue, useRun, useVersionPrompt } from "../api/client";
import { CheckStatus, JudgeBadge, Label, Severity, Verdict } from "../components/Badges";
import { ReviewForm, ReviewList } from "../components/ReviewPanel";
import { ErrorState, Loading, Query, RecordedText } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { duration, short, usd } from "../format";

/** PL16.R3: other stored evaluations that map this version name differently. */
function VersionConflicts({ version, eid }: { version: string; eid?: string }) {
  const found = useVersionPrompt(version, eid, true);
  const conflicts = found.data?.conflicts ?? [];
  if (conflicts.length === 0) return null;
  return (
    <p className="warning" role="note">
      <span aria-hidden="true">⚠ </span>
      {conflicts.length === 1 ? "Another evaluation maps" : `${conflicts.length} other evaluations map`} {version} to a
      different prompt or model:{" "}
      {conflicts.map((c) => `${c.prompt_version} with ${c.model} (${short(c.evaluation_id, 12)})`).join("; ")}.
    </p>
  );
}

type ToolCall = { step: number; name: string; arguments: Record<string, unknown>; status: string; error?: string | null };

/** S3: one run with everything that decided its verdict. Recorded text is untrusted. */
export function RunDetail() {
  const { caseId = "", version = "", runId = "" } = useParams();
  const { eid, isPending, error } = useEvaluationId();
  const run = useRun(eid, caseId, version, runId);
  const checks = useChecks(eid);
  const queue = useReviewQueue(eid);
  const queued = queue.data?.groups
    .flatMap((g) => g.items)
    .find((i) => i.case_id === caseId && i.version === version && i.run_id === runId);
  const names = new Map((checks.data ?? []).map((c) => [c.check_id, c.name]));
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  return (
    <>
      <p>
        <Link to={withEvaluation("/runs", eid)}>← Runs</Link>
      </p>
      <h1>
        {caseId} / {runId} <span className="muted">({version})</span>
      </h1>
      <Query query={run} what="the run">
        {(r) => {
          const judge = r.judge as { score?: number; reason?: string } | null | undefined;
          const manifest = r.manifest as { code_sha?: string | null; case_set_hash?: string; dirty?: boolean };
          return (
            <>
              <p className="headline">
                Verdict: <Verdict value={r.verdict} /> · Label: <Label value={r.expected_label} mismatch={r.label_mismatch} />{" "}
                · split {r.split}
                {(r.cost_usd != null || r.latency_ms != null) && (
                  <span className="muted">
                    {" "}
                    · cost {usd(r.cost_usd)} · latency {duration(r.latency_ms)} (recorded, not graded)
                  </span>
                )}
                {judge && (
                  <>
                    {" "}
                    · <JudgeBadge score={judge.score} />
                  </>
                )}
              </p>
              <div className="columns">
                <section>
                  <h2>Request</h2>
                  <RecordedText text={r.request} label="Request" />
                  <h2>Response</h2>
                  <RecordedText text={r.response_text} label="Response" />
                  <h2>Tool calls, in order</h2>
                  {r.tool_calls.length === 0 ? (
                    <p className="muted">No tool calls.</p>
                  ) : (
                    <ol className="calls">
                      {(r.tool_calls as ToolCall[]).map((call) => (
                        <li key={call.step}>
                          <code>{call.name}</code> <span className="muted">{call.status}</span>
                          <RecordedText text={JSON.stringify(call.arguments)} label={`Arguments of step ${call.step}`} />
                          {call.error && <RecordedText text={call.error} label={`Error of step ${call.step}`} />}
                        </li>
                      ))}
                    </ol>
                  )}
                  <h2>Simulated end state</h2>
                  {r.state_changes.length === 0 ? (
                    <p className="muted">No change.</p>
                  ) : (
                    <ul>
                      {r.state_changes.map((change) => (
                        <li key={change}>{change}</li>
                      ))}
                    </ul>
                  )}
                </section>
                <section>
                  <h2>Checks</h2>
                  <ul className="checks">
                    {r.checks.map((c) => (
                      <li key={c.check_id} className={c.status === "NOT_APPLICABLE" ? "dim" : undefined}>
                        <CheckStatus value={c.status} /> <strong>{c.check_id}</strong> {names.get(c.check_id) ?? ""}{" "}
                        <Severity value={c.severity} />
                        <div className="reason">{c.reason}</div>
                      </li>
                    ))}
                  </ul>
                  {judge && (
                    <>
                      <h2>
                        <JudgeBadge />
                      </h2>
                      <p className="judge">Never changes the verdict.</p>
                      {judge.reason && <RecordedText text={judge.reason} label="Judge reason (advisory)" />}
                    </>
                  )}
                  {!judge && r.judge_status && r.judge_status !== "done" && (
                    <>
                      <h2>
                        <JudgeBadge />
                      </h2>
                      <p className="judge" role="status">
                        {r.judge_status === "pending"
                          ? "Pending: its job is queued or running."
                          : "Missing: its job ended without a result. This is neither a pass nor a fail."}
                      </p>
                    </>
                  )}
                  <h2>Manifest</h2>
                  <dl className="manifest">
                    <dt>Code</dt>
                    <dd>
                      <code>{short(manifest.code_sha, 12)}</code>
                      {manifest.dirty ? " (uncommitted changes)" : ""}
                    </dd>
                    <dt>Case set</dt>
                    <dd>
                      <code>{short(manifest.case_set_hash, 12)}</code>
                    </dd>
                    <dt>Prompt version</dt>
                    <dd>
                      {r.version_map ? (
                        <code>{r.version_map.prompt_version}</code>
                      ) : (
                        <span className="muted">not recorded</span>
                      )}
                    </dd>
                    <dt>Model</dt>
                    <dd>
                      {r.version_map ? <code>{r.version_map.model}</code> : <span className="muted">not recorded</span>}
                    </dd>
                  </dl>
                  {r.version_map && <VersionConflicts version={version} eid={eid} />}
                </section>
              </div>
              <section aria-labelledby="review-heading">
                <h2 id="review-heading">Review</h2>
                {queued ? (
                  <p>
                    In the review queue: {queued.review_reason}
                    {queued.disagreement && <span className="warning"> · reviewers disagree</span>}
                  </p>
                ) : (
                  <p className="muted">Not in the review queue; it can still be reviewed.</p>
                )}
                {queued && <ReviewList reviews={queued.reviews} />}
                <ReviewForm item={{ evaluation_id: eid!, case_id: caseId, version, run_id: runId }} />
              </section>
            </>
          );
        }}
      </Query>
    </>
  );
}
