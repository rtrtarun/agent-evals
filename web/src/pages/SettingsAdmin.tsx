import { useState } from "react";
import {
  useCreateTenant,
  useDeleteTenant,
  useIntegrations,
  useRemoveIntegration,
  useSetGithub,
  useSetLangfuse,
  useSetLimit,
  useSetModel,
  useTenants,
  type Schemas,
} from "../api/client";
import { MutationError, Query } from "../components/States";
import { usd, when } from "../format";

/** A form's text fields, typed as the request body they become. */
function useFields<T extends Record<string, string>>(initial: T) {
  const [fields, setFields] = useState(initial);
  const bind = (name: keyof T & string) => ({
    name,
    value: fields[name],
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
      setFields({ ...fields, [name]: event.target.value }),
  });
  return { fields, bind, reset: () => setFields(initial) };
}

/** Integrations: secrets go in and never come back out; only summaries are listed (PL1.R3). */
export function Integrations() {
  const list = useIntegrations();
  const github = useSetGithub();
  const langfuse = useSetLangfuse();
  const remove = useRemoveIntegration();
  const gh = useFields({
    app_id: "", installation_id: "", repository: "", base_branch: "main", cases_path: "cases", private_key: "",
    webhook_secret: "",
  });
  const lf = useFields({ host: "", public_key: "", secret_key: "" });
  const setModel = useSetModel();
  const md = useFields({ model: "", api_key: "", base_url: "" });
  const [provider, setProvider] = useState<Schemas["ModelSecret"]["provider"]>("anthropic");
  const modelBody = (): Schemas["ModelSecret"] =>
    provider === "ollama"
      ? { provider, model: md.fields.model, base_url: md.fields.base_url }
      : { provider, model: md.fields.model || null, api_key: md.fields.api_key };
  return (
    <section aria-labelledby="integrations-heading">
      <h2 id="integrations-heading">Integrations</h2>
      <Query query={list} what="integrations" empty="None set up.">
        {(rows) => (
          <ul>
            {rows.map((i) => (
              <li key={i.name}>
                <strong>{i.name}</strong>{" "}
                {Object.entries(i.summary)
                  .map(([k, v]) => `${k}: ${String(v)}`)
                  .join(" · ")}{" "}
                <span className="muted">
                  set by {i.updated_by}, {when(i.updated_at)}
                </span>{" "}
                <button type="button" className="link" aria-label={`Remove ${i.name}`} onClick={() => remove.mutate(i.name)}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </Query>
      <MutationError mutation={remove} />
      <h3>GitHub App, for review pull requests</h3>
      <form
        className="stack"
        aria-label="Set up the GitHub App"
        onSubmit={(event) => {
          event.preventDefault();
          github.mutate({ ...gh.fields, webhook_secret: gh.fields.webhook_secret || null }, { onSuccess: gh.reset });
        }}
      >
        <label>
          App id <input required inputMode="numeric" {...gh.bind("app_id")} />
        </label>
        <label>
          Installation id <input required inputMode="numeric" {...gh.bind("installation_id")} />
        </label>
        <label>
          Repository (owner/name) <input required {...gh.bind("repository")} />
        </label>
        <label>
          Base branch <input required {...gh.bind("base_branch")} />
        </label>
        <label>
          Cases folder <input required {...gh.bind("cases_path")} />
        </label>
        <label>
          Private key (PEM) <textarea required rows={4} autoComplete="off" spellCheck={false} {...gh.bind("private_key")} />
        </label>
        <label>
          Webhook secret (optional: lets GitHub report merged drafts){" "}
          <input type="password" minLength={20} maxLength={200} autoComplete="off" {...gh.bind("webhook_secret")} />
        </label>
        <button type="submit" disabled={github.isPending}>
          Save GitHub App
        </button>
        <MutationError mutation={github} />
      </form>
      <h3>Langfuse</h3>
      <form
        className="stack"
        aria-label="Set up Langfuse"
        onSubmit={(event) => {
          event.preventDefault();
          langfuse.mutate(lf.fields, { onSuccess: lf.reset });
        }}
      >
        <label>
          Host (https) <input required type="url" {...lf.bind("host")} />
        </label>
        <label>
          Public key <input required {...lf.bind("public_key")} />
        </label>
        <label>
          Secret key <input required type="password" autoComplete="off" {...lf.bind("secret_key")} />
        </label>
        <button type="submit" disabled={langfuse.isPending}>
          Save Langfuse
        </button>
        <MutationError mutation={langfuse} />
      </form>
      <h3>Model, for synthetic drafts and the judge</h3>
      <p className="muted">
        Generated drafts send the brief and up to three non-holdout cases to this provider. For Anthropic, leave the
        model empty for the service default, Claude Sonnet 5.6; Claude Opus 5.6 needs an organization with 30-day
        data retention. OpenAI and Ollama need a model name. An Ollama server on a private address must be allowed by
        an operator.
      </p>
      <form
        className="stack"
        aria-label="Set up the model"
        onSubmit={(event) => {
          event.preventDefault();
          setModel.mutate(modelBody(), { onSuccess: md.reset });
        }}
      >
        <label>
          Provider
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value as Schemas["ModelSecret"]["provider"])}
          >
            <option value="anthropic">anthropic</option>
            <option value="openai">openai</option>
            <option value="ollama">ollama</option>
          </select>
        </label>
        <label>
          Model{" "}
          <input
            placeholder={provider === "anthropic" ? "service default: claude-sonnet-5-6" : "for example llama3.1:8b"}
            required={provider !== "anthropic"}
            {...md.bind("model")}
          />
        </label>
        {provider === "ollama" ? (
          <label>
            Server address{" "}
            <input type="url" required placeholder="https://ollama.example.com" {...md.bind("base_url")} />
          </label>
        ) : (
          <label>
            API key <input type="password" required minLength={20} autoComplete="off" {...md.bind("api_key")} />
          </label>
        )}
        <button type="submit" disabled={setModel.isPending}>
          Save model
        </button>
        <MutationError mutation={setModel} />
      </form>
    </section>
  );
}

/** Bytes as MiB with one decimal, as the API measured them (PL1.R5). */
const mib = (bytes: number) => (bytes / (1024 * 1024)).toFixed(1);

function TenantRow({ tenant }: { tenant: Schemas["TenantRow"] }) {
  const limit = useSetLimit();
  const remove = useDeleteTenant();
  const [cap, setCap] = useState(tenant.evaluations_per_hour?.toString() ?? "");
  const [judgeCap, setJudgeCap] = useState(tenant.judge_usd_per_day?.toString() ?? "");
  const [zone, setZone] = useState(tenant.time_zone ?? "UTC");
  const [storageCap, setStorageCap] = useState(tenant.storage_mb?.toString() ?? "");
  const [confirm, setConfirm] = useState("");
  return (
    <tr>
      <td>
        {tenant.name} <code className="muted">{tenant.tenant_id}</code>
      </td>
      <td>{tenant.members}</td>
      <td>{tenant.evaluations}</td>
      <td>
        <form
          className="row"
          aria-label={`Limit of ${tenant.tenant_id}`}
          onSubmit={(event) => {
            event.preventDefault();
            limit.mutate({
              tenant_id: tenant.tenant_id,
              evaluations_per_hour: cap ? Number(cap) : null,
              judge_usd_per_day: judgeCap ? Number(judgeCap) : null,
              time_zone: zone || "UTC",
              storage_mb: storageCap ? Number(storageCap) : null,
            });
          }}
        >
          <input type="number" min={1} aria-label="Evaluations per hour" placeholder="no limit" value={cap} onChange={(e) => setCap(e.target.value)} />
          <input
            type="number"
            min={0.01}
            step={0.01}
            aria-label="Judge USD per day"
            placeholder="no judge limit"
            value={judgeCap}
            onChange={(e) => setJudgeCap(e.target.value)}
          />
          <input aria-label="Time zone" placeholder="UTC" value={zone} onChange={(e) => setZone(e.target.value)} />
          <input
            type="number"
            min={1}
            aria-label="Storage MiB"
            placeholder="no storage limit"
            value={storageCap}
            onChange={(e) => setStorageCap(e.target.value)}
          />
          <button type="submit">Set</button>
        </form>
        <p className="muted">
          Judge spend today: {usd(tenant.judge_spent_today_usd)} ({tenant.time_zone})
        </p>
        <p className="muted">
          {tenant.storage_bytes === null || tenant.storage_bytes === undefined
            ? "Storage: not measured yet (the worker measures every hour)."
            : `Storage: ${mib(tenant.storage_bytes)} MiB, measured ${(tenant.storage_measured_at ?? "").replace("T", " ").slice(0, 16)} UTC.`}
        </p>
        <MutationError mutation={limit} />
      </td>
      <td>
        <form
          className="row"
          aria-label={`Delete ${tenant.tenant_id}`}
          onSubmit={(event) => {
            event.preventDefault();
            remove.mutate(tenant.tenant_id);
          }}
        >
          <input aria-label={`Type ${tenant.tenant_id} to delete it`} placeholder={tenant.tenant_id} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          <button type="submit" className="danger" disabled={confirm !== tenant.tenant_id}>
            Delete
          </button>
        </form>
        <MutationError mutation={remove} />
      </td>
    </tr>
  );
}

/** Every tenant, for service admins only (PL1.R5, R6). Deleting keeps the audit log. */
export function Tenants() {
  const list = useTenants();
  const create = useCreateTenant();
  const form = useFields({ tenant_id: "", name: "", admin_email: "" });
  return (
    <section aria-labelledby="tenants-heading">
      <h2 id="tenants-heading">All tenants (service admin)</h2>
      <form
        className="row"
        aria-label="Create a tenant"
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate(form.fields, { onSuccess: form.reset });
        }}
      >
        <label>
          Tenant id <input required pattern="[a-z][a-z0-9\-]{1,39}" {...form.bind("tenant_id")} />
        </label>
        <label>
          Name <input required {...form.bind("name")} />
        </label>
        <label>
          First admin's email <input required type="email" {...form.bind("admin_email")} />
        </label>
        <button type="submit" disabled={create.isPending}>
          Create tenant
        </button>
      </form>
      <MutationError mutation={create} />
      <Query query={list} what="tenants" empty="No tenants.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Tenant</th>
                <th scope="col">Members</th>
                <th scope="col">Evaluations</th>
                <th scope="col">Limits: evaluations per hour, judge USD per day, time zone, storage MiB</th>
                <th scope="col">Delete (keeps the audit log)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t) => (
                <TenantRow key={t.tenant_id} tenant={t} />
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </section>
  );
}
