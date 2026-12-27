import { useEffect, useState } from "react";
import { useApi } from "../useApi";
import CheckFiles from "./CheckFiles";
import Confirm from "./Confirm";

// The review screen of a zipped folder: which part each file in it is, before they go to Drive.
// onClose() leaves it waiting; onSaved(job) and onCancelled(job) get the changed job.
const ReviewZip = ({ jobId, onClose, onSaved, onCancelled }) => {
  const api = useApi();
  const [scan, setScan] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let stopped = false;
    api.json(`/jobs/${jobId}/zip`).then((got) => !stopped && setScan(got.scan), (e) => !stopped && setError(e.message));
    return () => {
      stopped = true;
    };
  }, [api, jobId]);

  const run = async (what, action) => {
    setBusy(what);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e.message);
      setBusy(null);
    }
  };

  return (
    <section className="card import-box review-zip" aria-labelledby="zip-title">
      <p><button type="button" onClick={onClose} disabled={!!busy}>← Back to your scores</button></p>
      <h2 id="zip-title">Check the parts</h2>
      {!scan && !error && <p className="hint">Loading…</p>}
      {scan && (
        <CheckFiles scan={scan} busy={busy} addLabel="Save to Google Drive"
                    onAdd={(choices) => run("Saving…", async () => onSaved(await api.json(`/jobs/${jobId}/zip`, { method: "PUT", body: choices })))}>
          <Confirm label="Cancel upload" question="Remove this upload? Nothing is saved to Google Drive." disabled={!!busy}
                   choices={[{ label: "Remove it", danger: true, onChoose: () => run("Removing…", async () =>
                     onCancelled(await api.json(`/jobs/${jobId}`, { method: "DELETE" }))) }]} />
        </CheckFiles>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
};

export default ReviewZip;
