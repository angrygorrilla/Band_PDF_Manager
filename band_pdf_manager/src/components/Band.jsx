import { useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import { useBand } from "../band";
import { INSTRUMENT_NAMES } from "../folderMatch";
import BandList from "./BandList";
import Confirm from "./Confirm";
import MoveBand from "./MoveBand";
import "./Admin.css";
import "./Users.css";
import "./Band.css";

const label = (role) => role.charAt(0).toUpperCase() + role.slice(1);
const NOBODY = { email: "", name: "", role: "member", plays: "" };
const byEmail = (a, b) => a.email.localeCompare(b.email);
// most people are members, so that comes first
const RoleOptions = ({ roles }) => [...roles].reverse().map((r) => <option key={r.name} value={r.name}>{label(r.name)}</option>);

// What a person plays, and a box to change it. onSave(text) returns a promise of whether it was saved.
const Plays = ({ member, onSave }) => {
  const [text, setText] = useState(null); // while it is being changed
  const save = async (event) => {
    event.preventDefault();
    if (await onSave(text)) setText(null);
  };
  if (text !== null) {
    return (
      <form className="row plays" onSubmit={save}>
        <input autoFocus aria-label={`What ${member.email} plays`} list="instruments" placeholder="Trumpet" maxLength={300}
               value={text} onChange={(e) => setText(e.target.value)} />
        <button type="submit" className="primary">Save</button>
        <button type="button" onClick={() => setText(null)}>Cancel</button>
      </form>
    );
  }
  const ticked = member.ticked.filter((p) => !member.plays.includes(p));
  return (
    <span className={member.plays.length || member.role !== "member" ? "plays hint" : "plays problem"}>
      {member.plays.length ? `Plays ${member.plays.join(", ")}` : member.role === "member" ? "No instrument, so they see no parts" : "No instrument"}
      {ticked.length > 0 && ` · ticked ${ticked.join(", ")}`}{" "}
      <button type="button" className="link" aria-label={`Change what ${member.email} plays`}
              onClick={() => setText(member.plays.join(", "))}>{member.plays.length ? "Change" : "Set"}</button>
    </span>
  );
};

// The Band tab, for the band's admins: its name, who is in it and what they may do. onRenamed gets the band with its
// new name, or in its new Drive; onDeleted gets its id, once it is deleted.
const Band = ({ onRenamed, onDeleted }) => {
  const api = useApi();
  const band = useBand();
  const path = `/bands/${band.id}`;
  const [members, setMembers] = useState(null);
  const [roles, setRoles] = useState([]);
  const [bandName, setBandName] = useState(null); // while it is being changed
  const [person, setPerson] = useState(NOBODY);
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState(null); // the address just added
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const found = await api.json(`${path}/members`);
      setMembers(found.members);
      setRoles(found.roles);
    } catch (e) {
      setError(e.message);
    }
  }, [api, path]);
  useEffect(() => {
    load();
  }, [load]);

  const attempt = async (action, what = "") => {
    setError(null);
    try {
      await action();
      return true;
    } catch (e) {
      setError(what + e.message);
      return false;
    }
  };
  const rename = (event) => {
    event.preventDefault();
    return attempt(async () => {
      onRenamed(await api.json(path, { method: "PATCH", body: { name: bandName } }));
      setBandName(null);
    });
  };
  const add = async (event) => {
    event.preventDefault();
    setAdded(null);
    setAdding(true);
    await attempt(async () => {
      const member = await api.json(`${path}/members`, { method: "POST", body: person });
      setMembers((prev) => [...prev, member].sort(byEmail));
      setAdded(member.email);
      setPerson(NOBODY);
    });
    setAdding(false);
  };
  const change = (member, body, what) => attempt(async () => {
    const updated = await api.json(`${path}/members/${member.id}`, { method: "PATCH", body });
    setMembers((prev) => prev.map((m) => (m.id === member.id ? updated : m)));
  }, `The ${what} wasn't changed: `);
  const remove = (member) => attempt(async () => {
    setAdded(null);
    await api.json(`${path}/members/${member.id}`, { method: "DELETE" });
    setMembers((prev) => prev.filter((m) => m.id !== member.id));
  }, `${member.email} wasn't removed: `);
  const deleteBand = () => attempt(async () => {
    await api.json(path, { method: "DELETE" });
    onDeleted(band.id);
  }, "The band wasn't deleted: ");
  const typed = (field) => (e) => setPerson({ ...person, [field]: e.target.value });

  return (
    <section className="admin-page users-page band-page" aria-labelledby="band-title">
      {bandName === null ? (
        <h2 id="band-title">
          {band.name}{" "}
          <button type="button" className="small" onClick={() => setBandName(band.name)}>Rename</button>
        </h2>
      ) : (
        <form className="row" onSubmit={rename}>
          <input autoFocus aria-label="Band name" id="band-title" maxLength={80} value={bandName} onChange={(e) => setBandName(e.target.value)} />
          <button type="submit" className="primary" disabled={!bandName.trim()}>Save</button>
          <button type="button" onClick={() => setBandName(null)}>Cancel</button>
        </form>
      )}
      <p className="hint">
        Everyone here can log in and use this band, even if they weren&apos;t in the app before. The app doesn&apos;t email
        them, so send them the link: {window.location.origin}
      </p>
      {error && <p role="alert">{error}</p>}
      {!members && !error && <p className="hint">Loading…</p>}
      {members && (
        <>
          <ul className="roles hint">
            {[...roles].reverse().map((r) => <li key={r.name}><strong>{label(r.name)}:</strong> {r.description}</li>)}
          </ul>
          <h3>Add one person</h3>
          <form className="add-user" onSubmit={add}>
            <label className="email">
              Google account email
              <input type="email" required maxLength={254} autoComplete="off" placeholder="name@example.com"
                     value={person.email} onChange={typed("email")} />
            </label>
            <label>
              Name
              <input maxLength={80} autoComplete="off" placeholder="Optional" value={person.name} onChange={typed("name")} />
            </label>
            <label>
              Plays
              <input maxLength={300} autoComplete="off" list="instruments" placeholder="Trumpet" value={person.plays}
                     onChange={typed("plays")} />
            </label>
            <label>
              Role
              <select value={person.role} onChange={typed("role")}><RoleOptions roles={roles} /></select>
            </label>
            <button type="submit" className="primary" disabled={adding}>{adding ? "Adding…" : "Add"}</button>
          </form>
          <datalist id="instruments">{INSTRUMENT_NAMES.map((i) => <option key={i} value={i} />)}</datalist>
          <p className="hint">
            Members see only the parts for what they play. Give an instrument (Trumpet, Percussion) and they tick which
            parts are theirs, or give the part itself (Trumpet 2). Put a comma between two.
          </p>
          {added && <p role="status" className="ok">✓ {added} is in the band.</p>}
          <BandList bandId={band.id} onSaved={load} />
          <h3>{members.length} in the band</h3>
          <table>
            <thead>
              <tr>
                <th scope="col">Person</th>
                <th scope="col">Role</th>
                <th scope="col"><span className="visually-hidden">Remove</span></th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.id}>
                  <td className="person">
                    {member.name || member.email}{member.is_you && " (you)"}
                    {member.name && <span className="hint">{member.email}</span>}
                    <Plays member={member} onSave={(plays) => change(member, { plays }, "instrument")} />
                  </td>
                  <td>
                    <select aria-label={`Role of ${member.email}`} value={member.role} disabled={!!member.fixed}
                            title={member.fixed ?? undefined} onChange={(e) => change(member, { role: e.target.value }, "role")}>
                      <RoleOptions roles={roles} />
                    </select>
                  </td>
                  <td>
                    {!member.fixed && (
                      <Confirm
                        label="Remove"
                        ariaLabel={`Remove ${member.email}`}
                        question="They won't be able to open this band. Concert folders already shared with them stay shared."
                        choices={[{ label: "Remove", danger: true, onChoose: () => remove(member) }]}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <MoveBand onMoved={onRenamed} />
      {band.drive.yours && (
        <div className="delete-band">
          <h3>Delete this band</h3>
          <Confirm
            label="Delete band…"
            question={<>Delete <strong>{band.name}</strong>? Nobody will be able to open it from now on. In a week, the
              scores and concert folders the app made for it move to your Drive&apos;s trash, and its members and sections are
              forgotten. Until then you can bring it all back. Files that were in your Drive before you added them stay there.</>}
            choices={[{ label: "Delete band", danger: true, onChoose: deleteBand }]}
          />
        </div>
      )}
    </section>
  );
};

export default Band;
