import { useState } from "react";
import { useApi } from "../useApi";

const people = (n) => `${n} ${n === 1 ? "person" : "people"}`;
const TEMPLATE = `data:text/csv;charset=utf-8,${encodeURIComponent(
  "Name,Email,Instrument,Role\r\nAnn Lee,ann@example.com,Trumpet 2,member\r\nBob Cole,bob@example.com,Baritone/Euphonium,librarian\r\n")}`;

const playing = (row) => (row.plays.length ? `plays ${row.plays.join(", ")}` : "no instrument");
const CHANGED = {
  role: (row) => `from ${row.was} to ${row.role}`, name: () => "name", plays: (row) => `now ${playing(row)}`,
};
const WHAT = {
  add: (row) => `Add as ${row.role}, ${playing(row)}`,
  change: (row) => `Change: ${row.changes.map((what) => CHANGED[what](row)).join(", ")}`,
  same: () => "No change",
  skip: () => "Left out",
};
const ORDER = ["skip", "add", "change", "same"]; // what needs a look comes first

// Adds many people to the band from a CSV file: choose it, see what it would do to each person, then save.
// onSaved() is called once the band has changed.
const BandList = ({ bandId, onSaved }) => {
  const api = useApi();
  const [file, setFile] = useState(null);
  const [found, setFound] = useState(null); // what the server read: {rows, ignored}
  const [done, setDone] = useState(null); // what was saved, in words
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const send = async (chosen, save) => {
    const form = new FormData();
    form.append("file", chosen);
    if (save) form.append("save", "yes");
    setBusy(true);
    setError(null);
    try {
      return await api.json(`/bands/${bandId}/members/csv`, { method: "POST", body: form });
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  };
  const forget = () => {
    setFile(null);
    setFound(null);
    setError(null);
  };
  const choose = async (e) => {
    const chosen = e.target.files?.[0];
    e.target.value = ""; // so the same file can be chosen again once it is corrected
    if (!chosen) return;
    forget();
    setDone(null);
    setFile(chosen);
    setFound(await send(chosen, false));
  };
  const count = (rows, action) => rows.filter((r) => r.action === action).length;
  const save = async () => {
    const saved = await send(file, true);
    if (!saved) return;
    const [added, changed] = [count(saved.rows, "add"), count(saved.rows, "change")];
    setDone([added && `${people(added)} added`, changed && `${people(changed)} changed`].filter(Boolean).join(", ") || "Nothing to change");
    forget();
    onSaved();
  };

  const rows = found && [...found.rows].sort((a, b) => ORDER.indexOf(a.action) - ORDER.indexOf(b.action)
    || !!b.note - !!a.note || a.line - b.line);
  const changes = found ? count(found.rows, "add") + count(found.rows, "change") : 0;
  const silent = found ? found.rows.filter((r) => r.action !== "skip" && r.role === "member" && !r.plays.length).length : 0;
  const admins = found ? found.rows.filter((r) => r.role === "admin" && (r.action === "add" || (r.action === "change" && r.was !== "admin"))) : [];

  return (
    <section className="band-list" aria-labelledby="band-list-title">
      <h3 id="band-list-title">Upload a band list</h3>
      <p className="hint">
        A CSV file, which Excel and Google Sheets can save, with a column called Email. Name, Instrument, Part and Role
        columns are used too. A role is member, librarian or admin, and blank means member.{" "}
        <a href={TEMPLATE} download="band-list.csv">Download an example</a>
      </p>
      <input type="file" accept=".csv,text/csv" aria-label="Choose a band list, as a CSV file"
             disabled={busy} onChange={choose} />
      {busy && <p className="hint">{found ? "Saving…" : "Reading the list…"}</p>}
      {error && <p role="alert">{error}</p>}
      {done && <p role="status" className="ok">✓ {done}.</p>}
      {found && (
        <>
          <p>
            <strong>{file.name}:</strong>{" "}
            {[["add", "to add"], ["change", "to change"], ["same", "already up to date"], ["skip", "left out"]]
              .filter(([action]) => count(found.rows, action)).map(([action, words]) => `${count(found.rows, action)} ${words}`).join(", ")
              || "nobody in it"}.{" "}
            {found.ignored.length > 0 && `Columns not used: ${found.ignored.join(", ")}. `}
            Nobody is removed.
          </p>
          {admins.length > 0 && (
            <p className="problem">
              {people(admins.length)} will be able to change everything in the band: {admins.map((r) => r.name || r.email).join(", ")}.
            </p>
          )}
          {silent > 0 && (
            <p className="problem">{people(silent)} {silent === 1 ? "has" : "have"} no instrument, so {silent === 1 ? "that member" : "those members"} will see no parts.</p>
          )}
          <div className="row">
            <button type="button" className="primary" disabled={busy || !changes} onClick={save}>
              {changes ? `Save ${people(changes)}` : "Nothing to save"}
            </button>
            <button type="button" disabled={busy} onClick={forget}>Cancel</button>
          </div>
          <table>
            <thead>
              <tr><th scope="col">Line</th><th scope="col">Person</th><th scope="col">What happens</th></tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.line} className={row.action}>
                  <td>{row.line}</td>
                  <td>{row.name || row.email || "—"}{row.name && row.email && <span className="hint">{row.email}</span>}</td>
                  <td>{WHAT[row.action](row)}{row.note && <span className="hint">{row.note}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
};

export default BandList;
