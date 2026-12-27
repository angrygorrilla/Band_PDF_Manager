import { useId, useState } from "react";
import { useApi } from "../useApi";
import { nameKey } from "../splitModel";

// The last step of adding a score, in a dialog: it is in the list, and can go straight into concerts.
// score: {job_id, title}. The dialog is labelled by import-title.
const AddedScore = ({ score, concerts, onConcerts, onClose }) => {
  const api = useApi();
  const id = useId();
  const [ticked, setTicked] = useState([]);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const add = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    let list = concerts;
    // typing the name of a concert that exists means that one
    const same = concerts.find((c) => nameKey(c.name) === nameKey(name));
    try {
      for (const concert of concerts.filter((c) => (ticked.includes(c.id) || c === same) && !c.score_ids.includes(score.job_id))) {
        const updated = await api.json(`/concerts/${concert.id}`, {
          method: "PUT", body: { score_ids: [...concert.score_ids, score.job_id] },
        });
        list = list.map((c) => (c.id === updated.id ? updated : c));
        onConcerts(list);
      }
      if (name.trim() && !same) {
        onConcerts([await api.json("/concerts", { method: "POST", body: { name, score_ids: [score.job_id] } }), ...list]);
      }
      onClose();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form onSubmit={add}>
      <h2 id="import-title">“{score.title}” is in your scores</h2>
      <p>Add it to a concert?</p>
      {concerts.length > 0 && (
        <ul className="import-concerts">
          {concerts.map((c) => (
            <li key={c.id}>
              <label>
                <input type="checkbox" checked={ticked.includes(c.id)}
                       onChange={(e) => setTicked(e.target.checked ? [...ticked, c.id] : ticked.filter((t) => t !== c.id))} />{" "}
                {c.name}
              </label>
            </li>
          ))}
        </ul>
      )}
      <p>
        <label htmlFor={`${id}-new`}>{concerts.length > 0 ? "Or a new concert" : "New concert"}</label>
        <input id={`${id}-new`} className="wide" placeholder="Christmas 2026" maxLength={80} value={name}
               onChange={(e) => setName(e.target.value)} />
      </p>
      <p className="hint">Players get the parts when you next press Update Drive on the concert.</p>
      {error && <p role="alert">{error}</p>}
      <div className="report-buttons end">
        <button type="button" onClick={onClose} disabled={busy}>Not now</button>
        <button type="submit" className="primary" disabled={busy || (ticked.length === 0 && !name.trim())}>
          {busy ? "Adding…" : "Add to concert"}
        </button>
      </div>
    </form>
  );
};

export default AddedScore;
