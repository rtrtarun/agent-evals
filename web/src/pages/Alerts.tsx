import { useState } from "react";
import { Link } from "react-router";
import {
  can,
  useAddAlertRule,
  useAlertMutes,
  useAlertRules,
  useAlerts,
  useDeleteAlertRule,
  useMe,
  useMuteAlertRule,
  type Alert,
  type AlertRule,
  type Schemas,
} from "../api/client";
import { MutationError, Query } from "../components/States";

type Metric = Schemas["AlertRuleRequest"]["metric"];

const METRICS: [Metric, string, string][] = [
  ["regression", "New regression", "A comparison stored with an evaluation has regressions. Links to Compare."],
  ["pass_rate", "Pass rate below a threshold", "An evaluation's pass rate is below the threshold. Links to Overview."],
  ["label_mismatch", "Label mismatch", "A run's verdict differs from its label. Links to Runs."],
  ["new_cluster", "New failure cluster", "A failure cluster is absent from the comparison's base. Links to Runs."],
  [
    "judge_agreement",
    "Judge agreement falling",
    "The advisory judge agrees with labels less than in the previous evaluation it judged. Links to the Judge tab.",
  ],
  ["unknown_tool", "Unknown tool in imported traces", "An imported trace calls a tool name not seen before. Links to the draft."],
  ["dead_letter", "Dead letters", "A job went dead. Links to Jobs."],
  [
    "online_pass_rate",
    "Online pass rate below a threshold",
    "A UTC day's pass rate over live traces, once 20 are scored, is below the threshold. Links to Overview.",
  ],
];
const NAMES = Object.fromEntries(METRICS.map(([m, name]) => [m, name])) as Record<Metric, string>;
const MUTES: [number, string][] = [
  [60, "1 hour"],
  [240, "4 hours"],
  [1440, "1 day"],
  [10080, "7 days"],
];

const time = (value?: string | null) => (value ? value.replace("T", " ").slice(0, 19) : "");
const percent = (value: number) => `${Math.round(value * 100)}%`;

function condition(rule: AlertRule) {
  if ((rule.metric === "pass_rate" || rule.metric === "online_pass_rate") && rule.threshold != null)
    return `below ${percent(rule.threshold)}`;
  if (rule.metric === "judge_agreement")
    return rule.threshold ? `falls by more than ${percent(rule.threshold)}` : "falls at all";
  return "";
}

/** How sending went: an icon and a word, never colour alone. */
function Delivery({ alert }: { alert: Alert }) {
  const [icon, word, kind] = alert.muted
    ? ["–", "muted, not sent", "not_applicable"]
    : alert.delivery === "done"
      ? ["✓", "sent", "pass"]
      : alert.delivery === "queued" || alert.delivery === "running"
        ? ["◐", alert.delivery_error ? "retrying" : "sending", "partial"]
        : ["✗", "not sent", "fail"];
  return (
    <>
      <span className={`badge status-${kind}`}>
        <span aria-hidden="true">{icon} </span>
        {word}
      </span>
      {alert.delivery_error && <div className="muted">{alert.delivery_error}</div>}
    </>
  );
}

function RecentAlerts() {
  const alerts = useAlerts();
  return (
    <section aria-labelledby="recent">
      <h2 id="recent">Recent alerts</h2>
      <Query query={alerts} what="alerts">
        {(list) =>
          list.length === 0 ? (
            <p className="muted">No alerts yet.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Opened</th>
                  <th scope="col">Rule</th>
                  <th scope="col">What happened</th>
                  <th scope="col">Subject</th>
                  <th scope="col">Events</th>
                  <th scope="col">Sending</th>
                </tr>
              </thead>
              <tbody>
                {list.map((a) => (
                  <tr key={a.alert_id}>
                    <td>{time(a.opened_at)}</td>
                    <td>{a.rule}</td>
                    <td>
                      <Link to={a.link}>{a.title}</Link>
                    </td>
                    <td>{a.subject}</td>
                    <td>{a.events}</td>
                    <td>
                      <Delivery alert={a} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        }
      </Query>
    </section>
  );
}

function RuleActions({ rule }: { rule: AlertRule }) {
  const mute = useMuteAlertRule();
  const remove = useDeleteAlertRule();
  const [minutes, setMinutes] = useState(60);
  const [reason, setReason] = useState("");
  const [sure, setSure] = useState(false);
  return (
    <div className="actions">
      {rule.muted_until ? (
        <button type="button" onClick={() => mute.mutate({ rule_id: rule.rule_id, minutes: 0, reason: "" })} disabled={mute.isPending}>
          End mute
        </button>
      ) : (
        <>
          <label>
            Mute for{" "}
            <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              {MUTES.map(([m, label]) => (
                <option key={m} value={m}>
                  {label}
                </option>
              ))}
            </select>
          </label>{" "}
          <label>
            Reason <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200} size={12} />
          </label>{" "}
          <button
            type="button"
            onClick={() => mute.mutate({ rule_id: rule.rule_id, minutes, reason })}
            disabled={mute.isPending}
          >
            Mute
          </button>
        </>
      )}{" "}
      {sure ? (
        <>
          <button type="button" onClick={() => remove.mutate(rule.rule_id)} disabled={remove.isPending}>
            Delete {rule.name}
          </button>{" "}
          <button type="button" onClick={() => setSure(false)}>
            Keep
          </button>
        </>
      ) : (
        <button type="button" onClick={() => setSure(true)}>
          Delete
        </button>
      )}
      <MutationError mutation={mute} />
      <MutationError mutation={remove} />
    </div>
  );
}

function Rules({ manage }: { manage: boolean }) {
  const rules = useAlertRules();
  return (
    <section aria-labelledby="rules">
      <h2 id="rules">Rules</h2>
      <Query query={rules} what="alert rules">
        {(list) =>
          list.length === 0 ? (
            <p className="muted">No rules. {manage ? "Add one below." : "A maintainer can add one."}</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Watches</th>
                  <th scope="col">Sends to</th>
                  <th scope="col">Groups repeats for</th>
                  <th scope="col">Muted until</th>
                  {manage && <th scope="col">Actions</th>}
                </tr>
              </thead>
              <tbody>
                {list.map((r) => (
                  <tr key={r.rule_id}>
                    <td>{r.name}</td>
                    <td>
                      {NAMES[r.metric]} {condition(r)}
                    </td>
                    <td>
                      {r.channel}: {r.target}
                    </td>
                    <td>{r.window_minutes} min</td>
                    <td>{r.muted_until ? time(r.muted_until) : <span className="muted">not muted</span>}</td>
                    {manage && (
                      <td>
                        <RuleActions rule={r} />
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          )
        }
      </Query>
    </section>
  );
}

function NewRule() {
  const add = useAddAlertRule();
  const [name, setName] = useState("");
  const [metric, setMetric] = useState<Metric>("regression");
  const [threshold, setThreshold] = useState("80");
  const [channel, setChannel] = useState<"email" | "webhook">("email");
  const [target, setTarget] = useState("");
  const [minutes, setMinutes] = useState(60);
  const [secret, setSecret] = useState<string | null>(null);
  const rate = metric === "pass_rate" || metric === "online_pass_rate";
  const needs = rate || metric === "judge_agreement";
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    add.mutate(
      { name, metric, channel, target, window_minutes: minutes, threshold: needs ? Number(threshold) / 100 : null },
      {
        onSuccess: (made) => {
          setTarget("");
          setSecret(made.signing_secret ?? null);
        },
      },
    );
  };
  return (
    <form onSubmit={submit} className="stack" aria-labelledby="new-rule">
      <h2 id="new-rule">Add a rule</h2>
      <label>
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required />
      </label>
      <label>
        Watch
        <select value={metric} onChange={(e) => setMetric(e.target.value as Metric)}>
          {METRICS.map(([m, label]) => (
            <option key={m} value={m}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <p className="muted">{METRICS.find(([m]) => m === metric)?.[2]}</p>
      {needs && (
        <label>
          {rate ? "Alert below (%)" : "Alert on a drop of more than (percentage points)"}
          <input
            type="number"
            min={rate ? 1 : 0}
            max={rate ? 100 : 99}
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            required
          />
        </label>
      )}
      <label>
        Send by
        <select value={channel} onChange={(e) => setChannel(e.target.value as "email" | "webhook")}>
          <option value="email">email</option>
          <option value="webhook">webhook</option>
        </select>
      </label>
      <label>
        {channel === "email" ? "Email address" : "Webhook URL (https; stored encrypted, only its host is shown)"}
        <input
          type={channel === "email" ? "email" : "url"}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
          maxLength={500}
          required
        />
      </label>
      <label>
        Group repeats for (minutes)
        <input type="number" min={1} max={1440} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} />
      </label>
      <button type="submit" disabled={add.isPending}>
        Add rule
      </button>
      <MutationError mutation={add} />
      {secret && (
        <div role="status" className="stack">
          <p>
            Signing secret for this webhook. It is shown only now: copy it to the receiver, which checks the{" "}
            <code>webhook-signature</code> header (HMAC-SHA256 of id, timestamp and body).
          </p>
          <code>{secret}</code>
          <button type="button" onClick={() => setSecret(null)}>
            I have copied it
          </button>
        </div>
      )}
    </form>
  );
}

function Mutes() {
  const mutes = useAlertMutes();
  return (
    <section aria-labelledby="mutes">
      <h2 id="mutes">Mutes</h2>
      <Query query={mutes} what="mutes">
        {(list) =>
          list.length === 0 ? (
            <p className="muted">No mutes.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Rule</th>
                  <th scope="col">Until</th>
                  <th scope="col">Reason</th>
                  <th scope="col">By</th>
                  <th scope="col">When</th>
                </tr>
              </thead>
              <tbody>
                {list.map((m) => (
                  <tr key={`${m.rule_id}-${m.created_at}`}>
                    <td>{m.name}</td>
                    <td>{time(m.until)}</td>
                    <td>{m.reason}</td>
                    <td>{m.created_by}</td>
                    <td>{time(m.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        }
      </Query>
    </section>
  );
}

/** S13 Alerts (PL18): rules, recent alerts and mutes. */
export function Alerts() {
  const me = useMe();
  const manage = can(me.data, "alerts.manage");
  return (
    <>
      <h1>Alerts</h1>
      <p className="muted">
        Rules watch the stored results. The worker checks them every minute and sends each new alert once, by email or
        webhook, with a link to the screen that explains it. Repeats within a rule's window join the open alert.
      </p>
      <RecentAlerts />
      <Rules manage={manage} />
      {manage && <NewRule />}
      <Mutes />
    </>
  );
}
