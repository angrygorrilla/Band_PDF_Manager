import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../useApi";
import { pickFromDrive, pickerAvailable } from "../drivePicker";
import AddedScore from "./AddedScore";
import CheckFiles from "./CheckFiles";
import "./ReportProblem.css"; // the box and what is behind it
import "./ImportScore.css";

// "Add existing score from Drive": choose the score's files, check which part each one is, then offer to put the
// score in concerts. onAdded() is called once it is in the list of scores; onConcerts gets the changed concerts.
const ImportScore = ({ concerts, onConcerts, onAdded }) => {
  const [open, setOpen] = useState(false);
  const button = useRef(null);
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <>
      {pickerAvailable() && (
        <button type="button" ref={button} onClick={() => setOpen(true)}>Add existing score from Drive</button>
      )}
      {open && createPortal(
        <ImportBox concerts={concerts} onConcerts={onConcerts} onAdded={onAdded} onClose={close} />, document.body)}
    </>
  );
};

// The same last step for a score that came another way, in a box of its own.
export const AddedBox = ({ onClose, ...props }) => {
  const box = useRef(null);
  useEffect(() => box.current?.focus(), []);
  return createPortal(
    <div className="report-backdrop">
      <div className="report-box import-box" role="dialog" aria-modal="true" aria-labelledby="import-title" tabIndex={-1}
           ref={box} onKeyDown={(e) => e.key === "Escape" && onClose()}>
        <AddedScore {...props} onClose={onClose} />
      </div>
    </div>, document.body);
};

const ImportBox = ({ concerts, onConcerts, onAdded, onClose }) => {
  const api = useApi();
  const box = useRef(null);
  const [chosen, setChosen] = useState([]); // the ids of everything chosen in Google's picker
  const [scan, setScan] = useState(null); // what the server read from them
  const [added, setAdded] = useState(null); // the new score
  const [busy, setBusy] = useState(null); // what is going on
  const [error, setError] = useState(null);

  useEffect(() => box.current?.focus(), [scan === null, added]); // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (what, action) => {
    setBusy(what);
    setError(null);
    try {
      return await action();
    } catch (e) {
      setError(e.message);
      return undefined;
    } finally {
      setBusy(null);
    }
  };

  const read = async (ids, folderNames) => {
    const found = await api.json("/import/scan", { method: "POST", body: { ids, folder_names: folderNames } });
    setChosen(ids);
    if (found.files.length === 0) {
      setScan(null);
      throw new Error(found.empty_folders.length > 0
        ? `Google showed us the folder “${found.empty_folders[0]}”, but not what is in it. Choose again: double-click the folder to open it, and select the files inside.`
        : "Google didn’t let us open those files. Choose them again. Files on shared drives can’t be added yet.");
    }
    setScan(found);
  };

  const choose = (folderNames = {}) => run("Opening Google Drive…", async () => {
    const { access_token: token } = await api.json("/google/picker-token", { method: "POST" });
    const ids = await pickFromDrive(token);
    if (ids.length === 0) return;
    setBusy("Reading the file names…");
    await read([...new Set([...chosen, ...ids])], folderNames);
  });

  const add = (score) => run("Adding the score…", async () => {
    const made = await api.json("/import", { method: "POST", body: score });
    setAdded(made);
    onAdded();
  });

  return (
    <div className="report-backdrop">
      <div className="report-box import-box" role="dialog" aria-modal="true" aria-labelledby="import-title" tabIndex={-1}
           ref={box} onKeyDown={(e) => e.key === "Escape" && !busy && onClose()}>
        {added ? (
          <AddedScore score={added} concerts={concerts} onConcerts={onConcerts} onClose={onClose} />
        ) : (
          <>
            <h2 id="import-title">Add existing score from Drive</h2>
            {scan ? (
              <CheckFiles scan={scan} busy={busy} onAdd={add} onChooseMore={choose}
                          onNameFolders={(names) => run("Reading the folder names…", () => read(chosen, names))}>
                <button type="button" onClick={onClose} disabled={!!busy}>Cancel</button>
              </CheckFiles>
            ) : (
              <>
                <ol className="import-steps">
                  <li>In Google’s file window, <strong>double-click the score’s folder to open it</strong>.</li>
                  <li>Select all the files in it: click the first, then Shift+click the last.</li>
                  <li>If its parts are in folders of their own (Trumpets, Flutes…), do the same in each. You can come
                    back for more.</li>
                </ol>
                <p className="hint">
                  Google lets the app open only what you select, so selecting just the folder isn’t enough. Your files
                  are not moved, renamed or copied.
                </p>
                <p className="hint">
                  Lots of folders? In Google Drive, right-click the score’s folder and choose Download, then upload the
                  .zip under “Upload a score”. The app saves its own copy of the parts.
                </p>
                <div className="report-buttons end">
                  <button type="button" onClick={onClose} disabled={!!busy}>Cancel</button>
                  <button type="button" className="primary" onClick={() => choose()} disabled={!!busy}>
                    {busy ?? "Choose files in Google Drive"}
                  </button>
                </div>
              </>
            )}
            {error && <p role="alert">{error}</p>}
          </>
        )}
      </div>
    </div>
  );
};

export default ImportScore;
