import { useEffect, useState } from "react";
import { useApi } from "../useApi";
import { rememberBand } from "../band";
import "./Band.css";

const day = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long" });

// The bands you deleted whose scores aren't gone yet, each with a button to bring it back. Nothing if there are none.
// onRestored(band) is called with one that is back.
const DeletedBands = ({ onRestored }) => {
  const api = useApi();
  const [deleted, setDeleted] = useState([]);
  const [error, setError] = useState(null);
  useEffect(() => {
    api.json("/bands/deleted").then(setDeleted, (e) => console.error("Could not list deleted bands", e));
  }, [api]);

  const restore = async (id) => {
    setError(null);
    try {
      const band = await api.json(`/bands/${id}/restore`, { method: "POST" });
      setDeleted((prev) => prev.filter((b) => b.id !== id));
      rememberBand(id);
      onRestored(band);
    } catch (e) {
      setError(e.message);
    }
  };

  if (!deleted.length) return null;
  return (
    <section className="deleted-bands hint" aria-label="Deleted bands">
      {deleted.map((b) => (
        <p key={b.id}>
          {b.can_restore ? (
            <>
              <strong>{b.name}</strong> was deleted. Its scores move to your Drive&apos;s trash after {day(b.removed_after)}.{" "}
              <button type="button" className="small" aria-label={`Bring ${b.name} back`} onClick={() => restore(b.id)}>Bring it back</button>
            </>
          ) : <><strong>{b.name}</strong> was deleted, and its scores are being moved to your Drive&apos;s trash.</>}
        </p>
      ))}
      {error && <p role="alert">{error}</p>}
    </section>
  );
};

export default DeletedBands;
