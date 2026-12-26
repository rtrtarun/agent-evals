import { Fragment, useState } from "react";
import { Link } from "react-router";
import { can, useMe, useMirrorReviews, useReviewQueue, type Schemas } from "../api/client";
import { Verdict } from "../components/Badges";
import { ReviewForm, ReviewList } from "../components/ReviewPanel";
import { Empty, ErrorState, Loading, MutationError, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";

type Item = Schemas["ReviewItem"];

const keyOf = (i: Item) => `${i.case_id}/${i.version}/${i.run_id ?? ""}`;

function ItemName({ item, eid }: { item: Item; eid: string }) {
  if (item.run_id === null) {
    const runs = withEvaluation("/runs", eid, { case_id: item.case_id, version: item.version });
    return (
      <Link to={runs}>
        {item.case_id} ({item.version}), all trials
      </Link>
    );
  }
  return (
    <Link to={withEvaluation(`/runs/${item.case_id}/${item.version}/${item.run_id}`, eid)}>
      {item.case_id} / {item.run_id} ({item.version})
    </Link>
  );
}

function Reviewed({ item }: { item: Item }) {
  if (item.reviewers === 0) return <span className="muted">not reviewed</span>;
  return (
    <>
      {item.reviewers} reviewer{item.reviewers === 1 ? "" : "s"}
      {item.disagreement && <span className="warning"> · reviewers disagree</span>}
    </>
  );
}

/** Mirror the queue's runs into a Langfuse annotation queue (PL11.R6, backlog B8.2). */
function Mirror({ eid }: { eid: string }) {
  const mirror = useMirrorReviews();
  const [queue, setQueue] = useState("");
  return (
    <form
      className="row"
      aria-label="Mirror to Langfuse"
      onSubmit={(event) => {
        event.preventDefault();
        mirror.mutate({ eid, queue });
      }}
    >
      <label>
        Langfuse annotation queue{" "}
        <input value={queue} onChange={(e) => setQueue(e.target.value)} required maxLength={200} placeholder="name or id" />
      </label>{" "}
      <button type="submit" disabled={mirror.isPending}>
        Mirror to Langfuse
      </button>{" "}
      <span className="muted">Export the evaluation first. Reviews here are not changed.</span>
      {mirror.data && (
        <span role="status">
          {" "}
          {mirror.data.queued ? "Mirror queued" : "Already queued or done"} as job {mirror.data.job.job_id}.
        </span>
      )}
      <MutationError mutation={mirror} />
    </form>
  );
}

/** S8: the evaluation's review queue, grouped by reason (PL11.R1). Counts come from the API. */
export function ReviewQueue() {
  const { eid, isPending, error } = useEvaluationId();
  const queue = useReviewQueue(eid);
  const me = useMe();
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  if (!eid) return <Empty>No evaluations stored yet.</Empty>;
  return (
    <Query query={queue} what="the review queue">
      {(q) => (
        <>
          <h1>
            Review queue <span className="muted">· {q.total} items</span>
          </h1>
          {can(me.data, "export.start") && q.total > 0 && <Mirror eid={eid} />}
          {q.groups.map((group) => (
            <section key={group.kind} aria-labelledby={`group-${group.kind}`}>
              <h2 id={`group-${group.kind}`}>
                {group.title} ({q.counts[group.kind]})
              </h2>
              {group.items.length === 0 ? (
                <Empty>{group.kind === "judge_flags" ? "None. Appears only when the judge ran." : "None."}</Empty>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Item</th>
                      <th scope="col">Verdict</th>
                      <th scope="col">Reason</th>
                      <th scope="col">Reviews</th>
                      <th scope="col">
                        <span className="sr-only">Open</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.items.map((item) => {
                      const key = keyOf(item);
                      return (
                        <Fragment key={key}>
                          <tr>
                            <td>
                              <ItemName item={item} eid={eid} />
                            </td>
                            <td>
                              <Verdict value={item.verdict} />
                            </td>
                            <td>{item.review_reason}</td>
                            <td>
                              <Reviewed item={item} />
                            </td>
                            <td>
                              <button
                                type="button"
                                className="link"
                                aria-expanded={open === key}
                                aria-label={`Review ${key}`}
                                onClick={() => setOpen(open === key ? null : key)}
                              >
                                {open === key ? "Close" : "Review"}
                              </button>
                            </td>
                          </tr>
                          {open === key && (
                            <tr>
                              <td colSpan={5}>
                                <ReviewList reviews={item.reviews} />
                                <ReviewForm
                                  item={{
                                    evaluation_id: eid,
                                    case_id: item.case_id,
                                    version: item.version,
                                    run_id: item.run_id,
                                  }}
                                />
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </section>
          ))}
        </>
      )}
    </Query>
  );
}
