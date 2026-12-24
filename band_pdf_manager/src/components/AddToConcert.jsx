import { useId, useState } from "react";
import { useApi } from "../useApi";
import { nameKey } from "../splitModel";

// The concerts a saved score is in, and a box to put it in another: typing the name of a concert that exists
// adds the score to it, and any other name starts a new concert. onChange gets the updated list of concerts.
const AddToConcert = ({ score, concerts, onChange }) => {
  const api = useApi();
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const isIn = (concert) => concert.score_ids.includes(score.job_id);
  const existing = concerts.find((c) => nameKey(c.name) === nameKey(name));

  const add = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (existing) {
        if (!isIn(existing)) {
          const updated = await api.json(`/concerts/${existing.id}`, {
            method: "PUT", body: { score_ids: [...existing.score_ids, score.job_id] },
          });
          onChange(concerts.map((c) => (c.id === updated.id ? updated : c)));
        }
      } else {
        onChange([await api.json("/concerts", { method: "POST", body: { name, score_ids: [score.job_id] } }), ...concerts]);
      }
      setName("");
      setOpen(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="add-to-concert">
      {concerts.filter(isIn).map((c) => <span key={c.id} className="chip">{c.name}</span>)}
      {open ? (
        <form onSubmit={add}>
          <input
            autoFocus
            aria-label={`Concert for ${score.title}`}
            placeholder="Concert name"
            list={listId}
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <datalist id={listId}>
            {concerts.filter((c) => !isIn(c)).map((c) => <option key={c.id} value={c.name} />)}
          </datalist>
          <button type="submit" className="primary" disabled={busy || !name.trim()}>
            {existing || !name.trim() ? "Add" : "Create and add"}
          </button>
          <button type="button" onClick={() => setOpen(false)}>Cancel</button>
        </form>
      ) : (
        <button type="button" className="small" onClick={() => setOpen(true)}>Add to a concert</button>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
};

export default AddToConcert;
