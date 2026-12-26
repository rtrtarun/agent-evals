// Visual rules (platform-spec 11.5): every verdict and status is an icon plus a word,
// never colour alone (PL23.R3). The judge is always marked advisory (PL23.R5).

const VERDICT_ICON = { PASS: "✓", BORDERLINE: "◐", FAIL: "✗" } as const;

export type VerdictValue = keyof typeof VERDICT_ICON;

export function Verdict({ value }: { value: VerdictValue | null | undefined }) {
  if (!value) return <span className="muted">no verdict</span>;
  return (
    <span className={`badge verdict-${value.toLowerCase()}`}>
      <span aria-hidden="true">{VERDICT_ICON[value]} </span>
      {value}
    </span>
  );
}

const STATUS = {
  PASS: ["✓", "pass"],
  PARTIAL: ["◐", "partial"],
  FAIL: ["✗", "fail"],
  NOT_APPLICABLE: ["–", "not applicable"],
} as const;

export type StatusValue = keyof typeof STATUS;

export function CheckStatus({ value }: { value: StatusValue }) {
  const [icon, word] = STATUS[value];
  return (
    <span className={`badge status-${value.toLowerCase()}`}>
      <span aria-hidden="true">{icon} </span>
      {word}
    </span>
  );
}

export function Severity({ value }: { value: string }) {
  return <span className={`severity severity-${value}`}>{value}</span>;
}

export function JudgeBadge({ score }: { score?: number | null }) {
  return (
    <span className="judge">
      Judge (advisory){score === undefined || score === null ? "" : `: ${score.toFixed(2)}`}
    </span>
  );
}

export function Label({ value, mismatch }: { value: string | null | undefined; mismatch: boolean }) {
  if (!value) return <span className="muted">unlabelled</span>;
  return (
    <span>
      {value}{" "}
      {mismatch ? (
        <span className="badge mismatch">
          <span aria-hidden="true">≠ </span>label mismatch
        </span>
      ) : (
        <span className="muted">(matches)</span>
      )}
    </span>
  );
}

// S12: a job's status as an icon plus a word. `dead` is a dead letter (PL5.R4).
const JOB_STATUS = {
  queued: ["…", "queued", "muted"],
  running: ["▶", "running", ""],
  done: ["✓", "done", "verdict-pass"],
  failed: ["◐", "failed", "warning"],
  dead: ["✗", "dead", "verdict-fail"],
  discarded: ["–", "discarded", "muted"],
} as const;

export function JobStatus({ value }: { value: keyof typeof JOB_STATUS }) {
  const [icon, word, style] = JOB_STATUS[value];
  return (
    <span className={`badge ${style}`}>
      <span aria-hidden="true">{icon} </span>
      {word}
    </span>
  );
}
