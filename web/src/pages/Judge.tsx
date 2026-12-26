import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
  can,
  useAddCriteria,
  useAlignment,
  useAlignments,
  useCalibration,
  useCriteria,
  useMe,
  useRuns,
  useStartAlignment,
  type Calibration,
  type Criteria,
  type Schemas,
} from "../api/client";
import { AgreementChart, seriesName } from "../components/AgreementChart";
import { Verdict } from "../components/Badges";
import { MutationError, Query } from "../components/States";
import { withEvaluation } from "../evaluation";
import { percent, short, when } from "../format";

type JudgedRun = Schemas["JudgedRun"];
const REQUEST_TYPES = ["read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation"] as const;

function Advisory() {
  return (
    <p className="judge">
      Judge (advisory): it never changes a check, a verdict or a stored report. Agreement compares its pass or fail
      with the good and bad labels; borderline labels are not compared.
    </p>
  );
}

function agreement(a: { agreements: number; compared: number; agreement_rate?: number | null }) {
  return `${a.agreements} of ${a.compared} (${percent(a.agreement_rate)})`;
}

function RunLink({ run, eid }: { run: Pick<JudgedRun, "case_id" | "version" | "run_id">; eid: string }) {
  return (
    <Link to={withEvaluation(`/runs/${run.case_id}/${run.version}/${run.run_id}`, eid)}>
      {run.case_id} / {run.run_id}
    </Link>
  );
}

function JudgeWord({ passed, score }: { passed: boolean; score: number }) {
  return (
    <span className={`badge ${passed ? "verdict-pass" : "verdict-fail"}`}>
      <span aria-hidden="true">{passed ? "✓ " : "✗ "}</span>
      {passed ? "pass" : "fail"} {score.toFixed(2)}
    </span>
  );
}

function Misses({ rows, eid }: { rows: JudgedRun[]; eid: string }) {
  if (!rows.length) return <p className="muted">None.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th scope="col">Run</th>
          <th scope="col">Label</th>
          <th scope="col">Rules' verdict</th>
          <th scope="col">Judge</th>
          <th scope="col">Judge's reason</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={`${r.case_id}/${r.version}/${r.run_id}`}>
            <th scope="row">
              <RunLink run={r} eid={eid} />
            </th>
            <td>{r.expected_label}</td>
            <td>
              <Verdict value={r.verdict} />
            </td>
            <td>
              <JudgeWord passed={r.passed} score={r.score} />
            </td>
            <td>{r.reason}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function CalibrationTable({ rows }: { rows: Calibration[] }) {
  return (
    <table>
      <thead>
        <tr>
          <th scope="col">Evaluation</th>
          <th scope="col">Stored</th>
          <th scope="col">Judge and criteria</th>
          <th scope="col">Agreement</th>
          <th scope="col">Precision for fail</th>
          <th scope="col">Recall for fail</th>
          <th scope="col">Disagreements</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={`${r.evaluation_id} ${seriesName(r)}`}>
            <th scope="row">
              <Link to={withEvaluation("/checks", r.evaluation_id, { tab: "judge" })}>
                <code>{short(r.evaluation_id, 12)}</code>
              </Link>
            </th>
            <td>{when(r.at)}</td>
            <td>{seriesName(r)}</td>
            <td>{agreement(r)}</td>
            <td>{percent(r.precision_fail)}</td>
            <td>{percent(r.recall_fail)}</td>
            <td>
              <details>
                <summary>{r.disagreements.length} runs</summary>
                <Misses rows={r.disagreements} eid={r.evaluation_id} />
              </details>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const lines = (text: string) =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

function NewCriteria({ base }: { base?: Criteria }) {
  const add = useAddCriteria();
  const [name, setName] = useState("");
  const [steps, setSteps] = useState((base?.steps ?? []).join("\n"));
  const [types, setTypes] = useState<Record<string, string>>({});
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const by_request_type = Object.fromEntries(
      Object.entries(types)
        .map(([k, v]) => [k, lines(v)] as const)
        .filter(([, v]) => v.length),
    );
    add.mutate({ name, steps: lines(steps), by_request_type });
  };
  return (
    <form onSubmit={submit} className="stack">
      <h3>New criteria version</h3>
      <p className="muted">
        One step per line. A rubric for a request type replaces the steps for runs of that type. Saved text is never
        edited: changed text is a new version.
      </p>
      <label>
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required />
      </label>
      <label>
        Steps
        <textarea value={steps} onChange={(e) => setSteps(e.target.value)} rows={6} required />
      </label>
      {REQUEST_TYPES.map((t) => (
        <label key={t}>
          Rubric for {t} (optional)
          <textarea value={types[t] ?? ""} onChange={(e) => setTypes({ ...types, [t]: e.target.value })} rows={3} />
        </label>
      ))}
      <button type="submit" disabled={add.isPending}>
        Save criteria version
      </button>
      <MutationError mutation={add} />
      {add.data && (
        <p role="status">
          Saved as version <code>{add.data.version}</code>.
        </p>
      )}
    </form>
  );
}

function StartAlignment({ eid, criteria, onStarted }: { eid: string; criteria: Criteria[]; onStarted: (id: string) => void }) {
  const start = useStartAlignment();
  const runs = useRuns(eid, {});
  const [versions, setVersions] = useState<string[]>(["1"]);
  const [picked, setPicked] = useState<Set<string> | null>(null);
  const labelled = (runs.data ?? []).filter((r) => r.expected_label === "good" || r.expected_label === "bad");
  const chosen = picked ?? new Set(labelled.filter((r) => !r.trials).map((r) => `${r.case_id}/${r.version}/${r.run_id}`));
  const toggle = <T,>(set: Set<T>, item: T) => {
    const next = new Set(set);
    if (next.has(item)) next.delete(item);
    else next.add(item);
    return next;
  };
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const list = labelled
      .map((r) => [r.case_id, r.version, r.run_id] as [string, string, string])
      .filter((k) => chosen.has(k.join("/")));
    start.mutate({ evaluation_id: eid, criteria_versions: versions, runs: list }, { onSuccess: (a) => onStarted(a.alignment_id) });
  };
  return (
    <form onSubmit={submit} className="stack">
      <h3>Run an alignment</h3>
      <fieldset>
        <legend>Criteria versions (up to 4), shown side by side</legend>
        {criteria.map((c) => (
          <label key={c.version} className="inline">
            <input
              type="checkbox"
              checked={versions.includes(c.version)}
              disabled={!versions.includes(c.version) && versions.length >= 4}
              onChange={() =>
                setVersions(versions.includes(c.version) ? versions.filter((v) => v !== c.version) : [...versions, c.version])
              }
            />
            <code>{c.version}</code> {c.name}
          </label>
        ))}
      </fieldset>
      <details>
        <summary>
          Labelled runs: {chosen.size} of {labelled.length} picked (the labelled examples by default)
        </summary>
        {labelled.map((r) => {
          const key = `${r.case_id}/${r.version}/${r.run_id}`;
          return (
            <label key={key} className="inline">
              <input type="checkbox" checked={chosen.has(key)} onChange={() => setPicked(toggle(chosen, key))} />
              {key} ({r.expected_label})
            </label>
          );
        })}
      </details>
      <button type="submit" disabled={start.isPending || !versions.length || !chosen.size}>
        Queue judge jobs
      </button>
      <MutationError mutation={start} />
    </form>
  );
}

function AlignmentView({ aid, eid }: { aid: string; eid: string }) {
  const found = useAlignment(aid);
  return (
    <Query query={found} what="alignment">
      {(a) => (
        <section aria-labelledby="align-title">
          <h3 id="align-title">
            Alignment <code>{a.alignment_id}</code>
          </h3>
          <p className="muted">
            {a.provider} {a.model}, {a.runs.length} runs, started by {a.created_by} at {when(a.created_at)}.
          </p>
          <Advisory />
          <table>
            <thead>
              <tr>
                <th scope="col">Criteria version</th>
                <th scope="col">Agreement</th>
                <th scope="col">Precision for fail</th>
                <th scope="col">Recall for fail</th>
                <th scope="col">Done</th>
                <th scope="col">Pending</th>
                <th scope="col">Missing</th>
              </tr>
            </thead>
            <tbody>
              {a.versions.map((v) => (
                <tr key={v.criteria_version}>
                  <th scope="row">
                    <code>{v.criteria_version}</code> {v.name}
                  </th>
                  <td>{agreement(v)}</td>
                  <td>{percent(v.precision_fail)}</td>
                  <td>{percent(v.recall_fail)}</td>
                  <td>{v.done}</td>
                  <td>{v.pending}</td>
                  <td>{v.missing}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h4>Runs, side by side</h4>
          <table>
            <thead>
              <tr>
                <th scope="col">Run</th>
                <th scope="col">Label</th>
                <th scope="col">Rules' verdict</th>
                {a.criteria_versions.map((v) => (
                  <th scope="col" key={v}>
                    Judge, <code>{v}</code>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {a.runs.map((r) => (
                <tr key={`${r.case_id}/${r.version}/${r.run_id}`}>
                  <th scope="row">
                    <RunLink run={r} eid={eid} />
                  </th>
                  <td>{r.expected_label}</td>
                  <td>
                    <Verdict value={r.verdict} />
                  </td>
                  {r.results.map((x) => (
                    <td key={x.criteria_version}>
                      {x.status === "done" && x.passed !== null && x.passed !== undefined && x.score !== null && x.score !== undefined ? (
                        <>
                          <JudgeWord passed={x.passed} score={x.score} />
                          {(x.passed ? "good" : "bad") !== r.expected_label && <span className="badge mismatch">≠ label</span>}
                        </>
                      ) : (
                        <span className="muted">{x.status === "pending" ? "… pending" : "– missing"}</span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </Query>
  );
}

function Align({ eid }: { eid: string }) {
  const [params, setParams] = useSearchParams();
  const criteria = useCriteria();
  const list = useAlignments(eid);
  const selected = params.get("alignment") ?? undefined;
  const open = (id: string) => {
    const next = new URLSearchParams(params);
    next.set("alignment", id);
    setParams(next);
  };
  return (
    <section aria-labelledby="align">
      <h2 id="align">Align</h2>
      <p className="muted">
        Try a candidate judge rubric against the labels of this evaluation: pick labelled runs and criteria versions, and
        the worker judges each run with each version.
      </p>
      <Query query={criteria} what="criteria versions">
        {(rows) => (
          <>
            <table>
              <thead>
                <tr>
                  <th scope="col">Version</th>
                  <th scope="col">Name</th>
                  <th scope="col">Steps</th>
                  <th scope="col">Rubrics per request type</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr key={c.version}>
                    <th scope="row">
                      <code>{c.version}</code>
                      {c.builtin && <span className="muted"> (built in)</span>}
                    </th>
                    <td>{c.name}</td>
                    <td>
                      <details>
                        <summary>{c.steps.length} steps</summary>
                        <ol>
                          {c.steps.map((s, i) => (
                            <li key={i}>{s}</li>
                          ))}
                        </ol>
                      </details>
                    </td>
                    <td>{Object.keys(c.by_request_type).join(", ") || <span className="muted">none</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="two-col">
              <NewCriteria base={rows[0]} />
              <StartAlignment eid={eid} criteria={rows} onStarted={open} />
            </div>
          </>
        )}
      </Query>
      <h3>Alignments of this evaluation</h3>
      <Query query={list} what="alignments" empty="No alignments yet.">
        {(rows) => (
          <ul className="plain">
            {rows.map((a) => (
              <li key={a.alignment_id}>
                <button type="button" className="link" onClick={() => open(a.alignment_id)} aria-pressed={a.alignment_id === selected}>
                  <code>{a.alignment_id}</code>
                </button>{" "}
                {a.criteria_versions.join(" vs ")}, {a.runs} runs, {when(a.created_at)}
              </li>
            ))}
          </ul>
        )}
      </Query>
      {selected && <AlignmentView aid={selected} eid={eid} />}
    </section>
  );
}

/** S5 judge tab (M4.6, PL14): agreement over time, disagreements, and the Align view. */
export function JudgeTab({ eid }: { eid?: string }) {
  const me = useMe();
  const calibration = useCalibration();
  return (
    <>
      <Advisory />
      <h2>Agreement with labels over time</h2>
      <Query
        query={calibration}
        what="judge calibration"
        empty="No judged evaluations yet. Judge one from the Jobs screen, or store a judged report."
      >
        {(rows) => (
          <>
            <AgreementChart rows={rows} />
            <CalibrationTable rows={rows} />
          </>
        )}
      </Query>
      {eid && can(me.data, "judge.align") && <Align eid={eid} />}
    </>
  );
}
