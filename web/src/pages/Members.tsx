import { useState } from "react";
import { useAddMember, useMe, useMembers, useRemoveMember, type Schemas } from "../api/client";
import { MutationError, Query } from "../components/States";
import { when } from "../format";

type Role = Schemas["Member"]["role"];
export const ROLES: Role[] = ["viewer", "author", "maintainer", "admin"];

function RoleSelect({ value, onChange, label }: { value: Role; onChange: (role: Role) => void; label: string }) {
  return (
    <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value as Role)}>
      {ROLES.map((r) => (
        <option key={r} value={r}>
          {r}
        </option>
      ))}
    </select>
  );
}

/** S15: members and roles (PL2). Admins only; the server keeps at least one admin. */
export function Members() {
  const me = useMe();
  const members = useMembers();
  const add = useAddMember();
  const remove = useRemoveMember();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [removing, setRemoving] = useState<string | null>(null);
  return (
    <>
      <h1>Members and roles</h1>
      <form
        className="row"
        aria-label="Add a member"
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate({ email, role }, { onSuccess: () => setEmail("") });
        }}
      >
        <label>
          Email
          <input type="email" required value={email} onChange={(event) => setEmail(event.target.value)} />
        </label>
        <label>
          Role
          <RoleSelect value={role} onChange={setRole} label="Role of the new member" />
        </label>
        <button type="submit" disabled={add.isPending}>
          Add member
        </button>
      </form>
      <p className="muted">People must sign in once before they can be added.</p>
      <MutationError mutation={add} />
      <MutationError mutation={remove} />
      <Query query={members} what="members" empty="No members.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Email</th>
                <th scope="col">Name</th>
                <th scope="col">Role</th>
                <th scope="col">Member since</th>
                <th scope="col">Last seen</th>
                <th scope="col">
                  <span className="sr-only">Remove</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.user_id}>
                  <td>{m.email}</td>
                  <td>{m.name}</td>
                  <td>
                    <RoleSelect
                      value={m.role}
                      label={`Role of ${m.email}`}
                      onChange={(next) => add.mutate({ email: m.email, role: next })}
                    />
                  </td>
                  <td>{when(m.created_at)}</td>
                  <td>{m.last_seen_at ? when(m.last_seen_at) : <span className="muted">not recorded</span>}</td>
                  <td>
                    {m.user_id === me.data?.user?.user_id ? (
                      <span className="muted">you</span>
                    ) : removing === m.user_id ? (
                      <>
                        <button type="button" className="danger" onClick={() => remove.mutate(m.user_id)}>
                          Confirm removal of {m.email}
                        </button>{" "}
                        <button type="button" className="link" onClick={() => setRemoving(null)}>
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button type="button" className="link" aria-label={`Remove ${m.email}`} onClick={() => setRemoving(m.user_id)}>
                        Remove
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </>
  );
}
