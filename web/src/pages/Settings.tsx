import { useState } from "react";
import {
  can,
  exportUrl,
  useApiKeys,
  useCreateKey,
  useMe,
  useOnlineSettings,
  useRevokeKey,
  useSetOnline,
  type Schemas,
} from "../api/client";
import { MutationError, Query } from "../components/States";
import { percent, when } from "../format";
import { Integrations, Tenants } from "./SettingsAdmin";
import { ROLES } from "./Members";

type Role = Schemas["ApiKey"]["role"];

function ApiKeys() {
  const keys = useApiKeys();
  const create = useCreateKey();
  const revoke = useRevokeKey();
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [days, setDays] = useState("90");
  return (
    <section aria-labelledby="keys-heading">
      <h2 id="keys-heading">API keys</h2>
      <p className="muted">For CI and scripts. A key has one tenant and one role, and is shown once.</p>
      <form
        className="row"
        aria-label="Create an API key"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate({ name, role, expires_in_days: days ? Number(days) : null }, { onSuccess: () => setName("") });
        }}
      >
        <label>
          Name
          <input required maxLength={100} value={name} onChange={(event) => setName(event.target.value)} />
        </label>
        <label>
          Role
          <select value={role} onChange={(event) => setRole(event.target.value as Role)}>
            {ROLES.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
        <label>
          Expires in days
          <input type="number" min={1} max={366} value={days} onChange={(event) => setDays(event.target.value)} />
        </label>
        <button type="submit" disabled={create.isPending}>
          Create key
        </button>
      </form>
      <MutationError mutation={create} />
      {create.data && (
        <div role="status">
          <p>
            Key <strong>{create.data.name}</strong> created. Copy it now: it is not shown again.
          </p>
          <pre className="secret" aria-label="New API key">
            {create.data.key}
          </pre>
        </div>
      )}
      <MutationError mutation={revoke} />
      <Query query={keys} what="API keys" empty="No API keys.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Role</th>
                <th scope="col">Created</th>
                <th scope="col">Expires</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((k) => (
                <tr key={k.key_id} className={k.revoked_at ? "dim" : undefined}>
                  <td>
                    {k.name} <code className="muted">{k.key_id}</code>
                  </td>
                  <td>{k.role}</td>
                  <td>
                    {when(k.created_at)} <span className="muted">by {k.created_by}</span>
                  </td>
                  <td>{k.expires_at ? when(k.expires_at) : "never"}</td>
                  <td>
                    {k.revoked_at ? (
                      `revoked ${when(k.revoked_at)}`
                    ) : (
                      <button type="button" className="link" aria-label={`Revoke ${k.name}`} onClick={() => revoke.mutate(k.key_id)}>
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </section>
  );
}

/** PL22: online evaluation of live traces, on or off, and the tag a trace must carry (D7). */
function OnlineSettings() {
  const settings = useOnlineSettings();
  return (
    <section aria-labelledby="online-settings-heading">
      <h2 id="online-settings-heading">Online evaluation</h2>
      <Query query={settings} what="online evaluation settings">
        {(s) => <OnlineForm key={`${s.enabled}-${s.tag ?? ""}-${s.default_request_type ?? ""}`} current={s} />}
      </Query>
    </section>
  );
}

// Backlog B12: never cleanup_confirmed, which the API refuses: a confirmation belongs to one conversation
const DEFAULT_TYPES = ["read_only", "cleanup_unconfirmed", "explanation"] as const;
type DefaultType = (typeof DEFAULT_TYPES)[number];

function OnlineForm({ current }: { current: Schemas["OnlineSettings"] }) {
  const save = useSetOnline();
  const [enabled, setEnabled] = useState(current.enabled);
  const [tag, setTag] = useState(current.tag ?? "");
  const [type, setType] = useState(current.default_request_type ?? "");
  return (
    <>
      <p className="muted">
        Scores {percent(current.rate)} of the live traces that carry the tag, at most {current.daily_cap} a UTC day. A trace
        is graded with the type in its <code>request_type:&lt;type&gt;</code> tag. Without one, it takes the default type
        below, or is not graded. The worker polls the Langfuse integration; OTLP exports go to{" "}
        <code>POST /api/v1/online/traces</code>.
      </p>
      <form
        className="row"
        aria-label="Online evaluation"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ enabled, tag: tag || null, default_request_type: (type || null) as DefaultType | null });
        }}
      >
        <label>
          <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> On
        </label>
        <label>
          Tag
          <input maxLength={100} required={enabled} value={tag} onChange={(event) => setTag(event.target.value)} />
        </label>
        <label>
          Default request type
          <select value={type} onChange={(event) => setType(event.target.value)}>
            <option value="">none: not graded</option>
            {DEFAULT_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" disabled={save.isPending}>
          Save
        </button>
      </form>
      <MutationError mutation={save} />
      {current.updated_by && current.updated_at && (
        <p className="muted">
          Last changed {when(current.updated_at)} by {current.updated_by}
          {current.cursor ? ` · Langfuse read up to ${when(current.cursor)}` : ""}
        </p>
      )}
    </>
  );
}

/** S16: tenant, API keys, integrations and, for service admins, every tenant (PL1, PL2). */
export function Settings() {
  const me = useMe();
  const tenant = me.data?.tenants.find((t) => t.tenant_id === me.data?.tenant_id);
  return (
    <>
      <h1>Settings</h1>
      {me.data?.tenant_id && (
        <section aria-labelledby="tenant-heading">
          <h2 id="tenant-heading">Tenant</h2>
          <p>
            {tenant?.name ?? me.data.tenant_id} <code className="muted">{me.data.tenant_id}</code> · your role:{" "}
            {me.data.role}
          </p>
          {can(me.data, "tenant.export") && (
            <p>
              <a href={exportUrl(me.data.tenant_id)} download>
                Export this tenant
              </a>{" "}
              <span className="muted">(a .tar.gz of every row but secrets; the export is audited)</span>
            </p>
          )}
        </section>
      )}
      {can(me.data, "keys.manage") && <ApiKeys />}
      {can(me.data, "integrations.manage") && <Integrations />}
      {can(me.data, "online.manage") && <OnlineSettings />}
      {can(me.data, "tenants.manage") && <Tenants />}
    </>
  );
}
