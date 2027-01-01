import { useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import { useBand } from "../band";
import Confirm from "./Confirm";
import ConnectDriveButton from "./ConnectDriveButton";

const POLL_MS = 3000;
const BUSY = ["queued", "working"];

// Whose Drive the band is in, and moving it to your own if it is somebody else's. onMoved gets the band once it is
// in another Drive.
const MoveBand = ({ onMoved }) => {
  const api = useApi();
  const band = useBand();
  const path = `/bands/${band.id}/move`;
  const [move, setMove] = useState(null); // how far it has got, or null if the band isn't being moved
  const [error, setError] = useState(null);
  const busy = BUSY.includes(move?.status);

  const show = useCallback((found) => {
    setMove(found.move);
    if (!found.move && found.band.drive.email !== band.drive.email) onMoved(found.band);
  }, [band.drive.email, onMoved]);
  const ask = useCallback(async (method) => {
    setError(null);
    try {
      show(await api.json(path, method && { method }));
    } catch (e) {
      setError(e.message);
    }
  }, [api, path, show]);
  useEffect(() => {
    ask();
  }, [ask]);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(ask, POLL_MS, undefined);
    return () => clearInterval(timer);
  }, [ask, busy]);

  const whose = (who) => (who ? "your Drive" : `${move.to}'s Drive`);
  return (
    <div className="move-band">
      <h3>Whose Google Drive</h3>
      <p className="hint">
        {band.drive.yours ? <>This band&apos;s scores are in your Drive. If you leave, another admin of the band can move it to
          theirs from this tab. Do that before you disconnect your Drive.</>
          : <>This band&apos;s scores are in {band.drive.email}&apos;s Drive.</>}
      </p>
      {busy && (
        <p role="status">
          Copying to {whose(move.yours)}… {move.total !== null && `${move.done} of ${move.total} files. `}
          Scores and concerts can&apos;t be changed until this is finished. You can close this page.
        </p>
      )}
      {move?.status === "error" && <p role="alert">The band wasn&apos;t moved to {whose(move.yours)}. {move.error}</p>}
      {!band.drive.yours && !busy && (
        <>
          <ConnectDriveButton />
          <Confirm
            label={move?.yours ? "Try again" : "Move this band to my Drive…"}
            question={<>Copy every score of <strong>{band.name}</strong> to your Drive, and keep the band there from then on?
              The files in {band.drive.email}&apos;s Drive stay there, but the app won&apos;t use them any more. Concert folders
              aren&apos;t copied: press Update Drive on each concert afterwards, to make and share them from your Drive.</>}
            choices={[{ label: "Move it", onChoose: () => ask("POST") }]}
          />
        </>
      )}
      {move?.can_cancel && (
        <>{" "}<button type="button" className="small" onClick={() => ask("DELETE")}>Don&apos;t move it</button></>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
};

export default MoveBand;
