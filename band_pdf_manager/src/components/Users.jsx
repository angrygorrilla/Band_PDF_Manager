import { useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import Confirm from "./Confirm";
import "./Admin.css";
import "./Users.css";

const formatDate = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
const label = (role) => role.charAt(0).toUpperCase() + role.slice(1);
const byEmail = (a, b) => a.email.localeCompare(b.email);

const RoleOptions = ({ roles }) => roles.map((r) => <option key={r.name} value={r.name}>{label(r.name)}</option>);

// Who may use the app, for the admins: add someone, change their role, or remove them.
const Users = ({ onClose }) => {
  const api = useApi();
  const [users, setUsers] = useState(null);
  const [roles, setRoles] = useState([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("user");
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState(null); // the address just added
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const found = await api.json("/users");
      setUsers(found.users);
      setRoles(found.roles);
    } catch (e) {
      setError(e.message);
    }
  }, [api]);
  useEffect(() => {
    load();
  }, [load]);

  const add = async (event) => {
    event.preventDefault();
    setError(null);
    setAdded(null);
    setAdding(true);
    try {
      const user = await api.json("/users", { method: "POST", body: { email, role } });
      setUsers((prev) => [...prev, user].sort(byEmail));
      setAdded(user.email);
      setEmail("");
      setRole("user");
    } catch (e) {
      setError(e.message);
    }
    setAdding(false);
  };

  const changeRole = async (user, newRole) => {
    setError(null);
    try {
      const updated = await api.json(`/users/${user.id}`, { method: "PATCH", body: { role: newRole } });
      setUsers((prev) => prev.map((u) => (u.id === user.id ? updated : u)));
    } catch (e) {
      setError(`The role wasn't changed: ${e.message}`);
    }
  };

  const remove = async (user) => {
    setError(null);
    setAdded(null);
    try {
      await api.json(`/users/${user.id}`, { method: "DELETE" });
      setUsers((prev) => prev.filter((u) => u.id !== user.id));
    } catch (e) {
      setError(`${user.email} wasn't removed: ${e.message}`);
    }
  };

  return (
    <section className="admin-page users-page" aria-labelledby="users-title">
      <button type="button" className="admin-back" onClick={onClose}>← Back to my scores</button>
      <h1 id="users-title">Users</h1>
      {users && (
        <>
          <form className="add-user" onSubmit={add}>
            <label className="email">
              Google account email
              <input type="email" required maxLength={254} autoComplete="off" placeholder="name@example.com"
                     value={email} onChange={(e) => setEmail(e.target.value)} />
            </label>
            <label>
              Role
              <select value={role} onChange={(e) => setRole(e.target.value)}><RoleOptions roles={roles} /></select>
            </label>
            <button type="submit" className="primary" disabled={adding}>{adding ? "Adding…" : "Add user"}</button>
          </form>
          <ul className="roles hint">
            {roles.map((r) => <li key={r.name}><strong>{label(r.name)}:</strong> {r.description}</li>)}
          </ul>
        </>
      )}
      {added && (
        <p role="status">
          {added} can now log in at {window.location.origin}. The app doesn&apos;t email them, so send them the link.
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {!users && !error && <p className="hint">Loading…</p>}
      {users && (
        <table>
          <thead>
            <tr>
              <th scope="col">Person</th>
              <th scope="col">Role</th>
              <th scope="col"><span className="visually-hidden">Remove</span></th>
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <tr key={user.id}>
                <td className="person">
                  {user.email}{user.is_you && " (you)"}
                  <span className="hint">
                    Added {formatDate(user.added_at)}{user.added_by && ` by ${user.added_by}`}
                  </span>
                </td>
                <td>
                  <select aria-label={`Role of ${user.email}`} value={user.role} disabled={user.is_you}
                          onChange={(e) => changeRole(user, e.target.value)}>
                    <RoleOptions roles={roles} />
                  </select>
                </td>
                <td>
                  {!user.is_you && (
                    <Confirm
                      label="Remove"
                      ariaLabel={`Remove ${user.email}`}
                      question="They won't be able to use the app. Scores they saved stay in their Google Drive."
                      choices={[{ label: "Remove", danger: true, onChoose: () => remove(user) }]}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};

export default Users;
