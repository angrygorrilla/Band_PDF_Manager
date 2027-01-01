import { useState } from "react";
import { useApi } from "../useApi";
import { useBand, whoseDrive } from "../band";
import Confirm from "./Confirm";

// Under a saved score: open it again to change its parts, or remove it. One whose parts came as separate files
// has no split to change. Removing one that was added from the user's Drive leaves its files alone.
// onReopened(job) gets the job that changes the score; onRemoved() is called once its folder is in the trash.
// busy: another job is being followed, so a second one can't be started yet.
const ScoreActions = ({ score, concerts, busy, onReopened, onRemoved }) => {
  const api = useApi();
  const drive = whoseDrive(useBand());
  const [working, setWorking] = useState(false);
  const [error, setError] = useState(null);
  const inConcerts = concerts.filter((c) => c.score_ids.includes(score.job_id)).map((c) => c.name);

  const run = async (action) => {
    setWorking(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err.message);
    } finally {
      setWorking(false);
    }
  };

  return (
    <div className="row">
      {score.has_split !== false && <button type="button" className="small" disabled={busy || working} aria-label={`Change the parts of ${score.title}`}
              onClick={() => run(async () => onReopened(await api.json(`/jobs/${score.job_id}/reopen`, { method: "POST" })))}>
        Change parts
      </button>}
      <Confirm
        label="Remove"
        ariaLabel={`Remove ${score.title}`}
        disabled={working}
        question={score.imported
          ? "Take this score off the list? Its files stay in Drive as they are, and it can be added again."
          : `Move this score's folder, and everything in it, to the trash in ${drive}? ${inConcerts.length > 0
          ? `Parts already copied for ${inConcerts.join(", ")} stay there. ` : ""}Google deletes it after 30 days; until then, restoring the folder in Drive brings the score back.`}
        choices={[{ label: score.imported ? "Take off the list" : "Move to trash", danger: !score.imported, onChoose: () => run(async () => {
          await api.json(`/scores/${score.job_id}`, { method: "DELETE" });
          await onRemoved();
        }) }]}
      />
      {error && <p role="alert">{error}</p>}
    </div>
  );
};

export default ScoreActions;
