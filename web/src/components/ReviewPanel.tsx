import { useState } from "react";
import { can, useMe, useRecordReview, type ReviewRequest, type Schemas } from "../api/client";
import { when } from "../format";
import { MutationError, RecordedText, SafeLink } from "./States";

type Review = Schemas["Review"];
type Decision = ReviewRequest["decision"];
type Item = Pick<ReviewRequest, "evaluation_id" | "case_id" | "version" | "run_id">;

const DECISIONS: [Decision, string][] = [
  ["agree", "Agree with the verdict"],
  ["disagree", "Disagree"],
  ["needs_case_change", "The case needs a change"],
];

const DRAFT: Record<string, string> = {
  opened: "Draft pull request opened",
  not_configured: "No GitHub App is set up for this tenant; the proposal is kept",
  failed: "The draft pull request could not be opened",
  pending: "Opening the draft pull request",
};

function Draft({ draft }: { draft: Review["draft"] }) {
  if (!draft) return null;
  return (
    <div className="draft">
      <SafeLink href={draft.pr_url}>{DRAFT[draft.status] ?? draft.status}</SafeLink>
      {draft.error && <span className="muted"> ({draft.error})</span>}
    </div>
  );
}

export function ReviewList({ reviews }: { reviews: Review[] }) {
  if (reviews.length === 0) return <p className="muted">No reviews yet.</p>;
  return (
    <ol className="reviews">
      {reviews.map((r) => (
        <li key={r.review_id}>
          <strong>{r.decision.replaceAll("_", " ")}</strong> by {r.reviewer}{" "}
          <span className="muted">{when(r.created_at)}</span>
          {r.proposed_label && <> · proposes label {r.proposed_label}</>}
          <RecordedText text={r.note} label={`Note by ${r.reviewer}`} />
          <Draft draft={r.draft} />
        </li>
      ))}
    </ol>
  );
}

/** The review form (PL11.R2). A review never changes the verdict (PL11.R3). */
export function ReviewForm({ item }: { item: Item }) {
  const me = useMe();
  const record = useRecordReview();
  const [decision, setDecision] = useState<Decision>("agree");
  const [note, setNote] = useState("");
  const [label, setLabel] = useState("");
  if (!can(me.data, "review.record")) return null;
  const labelled = decision === "disagree" && item.run_id;
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const body: ReviewRequest = { ...item, decision, note };
    if (labelled && label) body.proposed_label = label as ReviewRequest["proposed_label"];
    record.mutate(body, { onSuccess: () => setNote("") });
  };
  return (
    <form className="review-form" onSubmit={submit} aria-label="Record a review">
      <fieldset>
        <legend>Decision</legend>
        {DECISIONS.map(([value, text]) => (
          <label key={value} className="inline">
            <input type="radio" name="decision" value={value} checked={decision === value} onChange={() => setDecision(value)} />{" "}
            {text}
          </label>
        ))}
      </fieldset>
      {labelled && (
        <label>
          Proposed expected label{" "}
          <select value={label} onChange={(event) => setLabel(event.target.value)}>
            <option value="">no change, just the note</option>
            <option value="good">good</option>
            <option value="borderline">borderline</option>
            <option value="bad">bad</option>
          </select>
        </label>
      )}
      <label>
        Note
        <textarea required maxLength={5000} rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
      </label>
      <p className="muted">
        The verdict does not change. Disagreeing, or asking for a case change, proposes a change to the cases as a draft
        pull request.
      </p>
      <button type="submit" disabled={record.isPending || !note.trim()}>
        Record review
      </button>
      <MutationError mutation={record} />
      {record.data && (
        <p role="status">
          Recorded. <Draft draft={record.data.draft} />
        </p>
      )}
    </form>
  );
}
