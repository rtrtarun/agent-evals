import { useState } from "react";
import { Link } from "react-router";
import { useReviewInbox, type InboxItem, type Schemas } from "../api/client";
import { Verdict } from "../components/Badges";
import { Empty, Query } from "../components/States";
import { withEvaluation } from "../evaluation";
import { short, when } from "../format";

type ReviewInboxData = Schemas["ReviewInbox"];

const keyOf = (i: InboxItem) => `${i.evaluation_id}/${i.case_id}/${i.version}/${i.run_id ?? ""}`;

function ItemLink({ item }: { item: InboxItem }) {
  if (item.run_id === null) {
    const runs = withEvaluation("/runs", item.evaluation_id, { case_id: item.case_id, version: item.version });
    return (
      <Link to={runs}>
        {item.case_id} ({item.version}), all trials
      </Link>
    );
  }
  return (
    <Link to={withEvaluation(`/runs/${item.case_id}/${item.version}/${item.run_id}`, item.evaluation_id)}>
      {item.case_id} / {item.run_id} ({item.version})
    </Link>
  );
}

/** Backlog B10: the review queues of each dataset's newest evaluation, in one list. The API
 * decides which items are open; this page only shows them. */
export function ReviewInbox() {
  const [status, setStatus] = useState<"open" | "all">("open");
  const inbox = useReviewInbox(status);
  return (
    <>
      <h1>Review inbox</h1>
      <p className="muted">
        Review items from the newest evaluation of each dataset. Open items are those you have not reviewed that still
        want a reviewer, or whose reviewers disagree.
      </p>
      <form className="filters" aria-label="Inbox filter" onSubmit={(e) => e.preventDefault()}>
        <label>
          Show
          <select value={status} onChange={(e) => setStatus(e.target.value as "open" | "all")}>
            <option value="open">open for me</option>
            <option value="all">all items</option>
          </select>
        </label>
      </form>
      <Query query={inbox} what="review inbox">
        {(found) =>
          found.items.length === 0 ? (
            <Empty>{status === "open" ? "Nothing waits for your review." : "No evaluation has a review queue."}</Empty>
          ) : (
            <InboxTable found={found} />
          )
        }
      </Query>
    </>
  );
}

function InboxTable({ found }: { found: ReviewInboxData }) {
  return (
    <table>
      <caption>
        {found.total} items from {found.evaluations} evaluations; each wants {found.wanted} reviewers
        {found.truncated ? `, first ${found.items.length} shown` : ""}
      </caption>
      <thead>
        <tr>
          <th scope="col">Evaluation</th>
          <th scope="col">Item</th>
          <th scope="col">Verdict</th>
          <th scope="col">Why</th>
          <th scope="col">Reviewers</th>
          <th scope="col">
            <span className="sr-only">Review</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {found.items.map((item) => (
          <tr key={keyOf(item)}>
            <td>
              {item.dataset_id} · {short(item.evaluation_id)} · {when(item.ingested_at)}
            </td>
            <td>
              <ItemLink item={item} />
            </td>
            <td>
              <Verdict value={item.verdict} />
            </td>
            <td>{item.review_reason}</td>
            <td>
              {item.reviewers}
              {item.reviewed_by_me && <span className="muted"> · you reviewed</span>}
              {item.disagreement && <span className="warning"> · reviewers disagree</span>}
            </td>
            <td>
              <Link to={withEvaluation("/review", item.evaluation_id)}>Review</Link>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
