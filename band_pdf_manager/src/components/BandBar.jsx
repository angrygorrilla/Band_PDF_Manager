import { useState } from "react";
import { useApi } from "../useApi";
import { rememberBand } from "../band";
import "./Band.css";

const ROLES = { admin: "Admin", librarian: "Librarian", member: "Member" };

// A button to start another band, kept in your Drive. onCreated(band) is called with it.
export const NewBand = ({ onCreated }) => {
  const api = useApi();
  const [name, setName] = useState(null); // while it is being typed
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const create = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const made = await api.json("/bands", { method: "POST", body: { name } });
      setName(null);
      rememberBand(made.id);
      onCreated(made);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {name === null ? <button type="button" className="small" onClick={() => setName("")}>New band</button> : (
        <form className="row" onSubmit={create}>
          <input autoFocus aria-label="New band's name" placeholder="Town Concert Band" maxLength={80} value={name}
                 onChange={(e) => setName(e.target.value)} />
          <button type="submit" className="primary" disabled={busy || !name.trim()}>Create band</button>
          <button type="button" onClick={() => setName(null)}>Cancel</button>
          <span className="hint">Its scores will be saved in your Drive.</span>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
    </>
  );
};

// Which band this is, and your role in it; a choice if you are in several. canCreate: whether you may start another.
// onChoose(id) opens one; onCreated(band) is called with a new one.
const BandBar = ({ bands, band, canCreate, onChoose, onCreated }) => (
  <div className="band-bar">
    {bands.length > 1 ? (
      <label>
        Band{" "}
        <select value={band.id} onChange={(e) => { rememberBand(e.target.value); onChoose(e.target.value); }}>
          {bands.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </label>
    ) : <strong className="band-name">{band.name}</strong>}
    <span className="hint">You are {band.role === "admin" ? "an" : "a"} {(ROLES[band.role] ?? band.role).toLowerCase()}</span>
    {canCreate && <NewBand onCreated={onCreated} />}
  </div>
);

export default BandBar;
