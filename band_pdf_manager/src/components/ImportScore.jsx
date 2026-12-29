import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../useApi";
import { pickFromDrive, pickerAvailable } from "../drivePicker";
import { example, importProblem, isFullScore, repeated, suggested, unnamedFolders } from "../importModel";
import { ALL_INSTRUMENTS, FULL_SCORE } from "../sectionModel";
import { nameKey } from "../splitModel";
import "./ReportProblem.css"; // the box and what is behind it
import "./ImportScore.css";

// "Add existing score from Drive": choose the score's files, check which part each one is, then offer to put the
// score in concerts. onAdded() is called once it is in the list of scores; onConcerts gets the changed concerts.
const ImportScore = ({ concerts, onConcerts, onAdded }) => {
  const [open, setOpen] = useState(false);
  const button = useRef(null);
  if (!pickerAvailable()) return null;
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <>
      <button type="button" ref={button} onClick={() => setOpen(true)}>Add existing score from Drive</button>
      {open && createPortal(
        <ImportBox concerts={concerts} onConcerts={onConcerts} onAdded={onAdded} onClose={close} />, document.body)}
    </>
  );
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
              <CheckFiles scan={scan} busy={busy} onAdd={add} onChooseMore={choose} onClose={onClose}
                          onNameFolders={(names) => run("Reading the folder names…", () => read(chosen, names))} />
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

const WAYS = [
  ["names", "The file names say the part"],
  ["folders", "The folder names say the instrument"],
];

// The second step: how the parts are marked, and which part each file is.
const CheckFiles = ({ scan, busy, onAdd, onChooseMore, onNameFolders, onClose }) => {
  const id = useId();
  const [title, setTitle] = useState(scan.title);
  const [use, setUse] = useState(scan.use);
  const [typed, setTyped] = useState({}); // {file id: the part name the librarian typed}
  const [skipped, setSkipped] = useState([]); // files unticked
  const [folderNames, setFolderNames] = useState({});

  // more files, or folder names, can change the best way to read them
  const [read, setRead] = useState(scan);
  if (scan !== read) {
    setRead(scan);
    setUse(scan.use);
    if (!title.trim()) setTitle(scan.title);
  }

  const rows = scan.files.filter((f) => !f.problem).map((file) => ({
    file, part: typed[file.id] ?? suggested(file, use), chosen: !skipped.includes(file.id),
  }));
  const refused = scan.files.filter((f) => f.problem);
  const folders = unnamedFolders(scan.files, folderNames);
  const problem = importProblem(title, rows);
  const twice = repeated(rows);

  const submit = (e) => {
    e.preventDefault();
    onAdd({
      title,
      files: rows.filter((r) => r.chosen).map(({ file, part }) => ({ id: file.id, part, score: isFullScore(part) })),
    });
  };

  return (
    <form onSubmit={submit}>
      <p>
        <label htmlFor={`${id}-title`}>Title</label>
        <input id={`${id}-title`} className="wide" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
      </p>

      <fieldset>
        <legend>How are the parts marked?</legend>
        {WAYS.map(([way, label]) => {
          const shown = example(scan.files, way);
          return (
            <label key={way} className={shown ? "way" : "way none"}>
              <input type="checkbox" checked={use[way] && !!shown} disabled={!shown}
                     onChange={(e) => setUse({ ...use, [way]: e.target.checked })} />
              <span>
                {label}
                <span className="hint">
                  {shown ? <>For example, {shown.from} → <strong>{shown.part}</strong></> : "None found"}
                </span>
              </span>
            </label>
          );
        })}
        <p className="hint">Not right? Change the ticks, or type over any part below.</p>
      </fieldset>

      {folders.length > 0 && (
        <fieldset>
          <legend>What are these folders called?</legend>
          <p className="hint">Google doesn’t tell us the names of folders you didn’t select. If they say the instrument, type them here.</p>
          {folders.map((folder) => (
            <p key={folder.id} className="folder-name">
              <input aria-label={`Name of the folder holding ${folder.names.join(", ")}`} placeholder="Trumpets"
                     value={folderNames[folder.id] ?? ""}
                     onChange={(e) => setFolderNames({ ...folderNames, [folder.id]: e.target.value })} />
              <span className="hint">
                holds {folder.names.slice(0, 3).join(", ")}{folder.names.length > 3 && ` and ${folder.names.length - 3} more`}
              </span>
            </p>
          ))}
          <button type="button" className="small" disabled={!!busy || !folders.some((f) => folderNames[f.id]?.trim())}
                  onClick={() => onNameFolders(folderNames)}>
            Use these names
          </button>
        </fieldset>
      )}

      <h3>{rows.length} {rows.length === 1 ? "file" : "files"}</h3>
      <datalist id={`${id}-parts`}>
        {[FULL_SCORE, ...ALL_INSTRUMENTS].map((name) => <option key={name} value={name} />)}
      </datalist>
      <ul className="import-files">
        {rows.map(({ file, part, chosen }) => (
          <li key={file.id} className={chosen ? undefined : "skipped"}>
            <input type="checkbox" aria-label={`Add ${file.name}`} checked={chosen}
                   onChange={(e) => setSkipped(e.target.checked ? skipped.filter((s) => s !== file.id) : [...skipped, file.id])} />
            <a href={file.url} target="_blank" rel="noreferrer">
              {file.folder && scan.files.some((f) => f.folder !== file.folder) && `${file.folder} / `}{file.name}
            </a>
            <input aria-label={`Part in ${file.name}`} placeholder="Part name" list={`${id}-parts`} maxLength={80}
                   value={part} disabled={!chosen} aria-invalid={chosen && !part.trim()}
                   onChange={(e) => setTyped({ ...typed, [file.id]: e.target.value })} />
          </li>
        ))}
      </ul>
      {refused.length > 0 && (
        <details open={rows.length === 0}>
          <summary>{refused.length} {refused.length === 1 ? "file" : "files"} can’t be added</summary>
          <ul>{refused.map((f) => <li key={f.id}>{f.name}: {f.problem}</li>)}</ul>
        </details>
      )}
      {scan.empty_folders.length > 0 && (
        <p className="hint">
          Google didn’t show us what is in {scan.empty_folders.map((name) => `“${name}”`).join(", ")}. Choose more files,
          open the folder, and select what is inside.
        </p>
      )}
      {twice.length > 0 && <p className="hint">More than one file is called {twice.join(", ")}. That’s fine if it’s meant.</p>}

      <div className="report-buttons">
        <button type="button" disabled={!!busy} onClick={() => onChooseMore(folderNames)}>Choose more files</button>
      </div>
      {problem && <p className="hint" role="status">{problem}</p>}
      <div className="report-buttons end">
        <button type="button" onClick={onClose} disabled={!!busy}>Cancel</button>
        <button type="submit" className="primary" disabled={!!busy || !!problem}>{busy ?? "Add score"}</button>
      </div>
    </form>
  );
};

// The last step: the score is in the list, and can go straight into concerts.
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

export default ImportScore;
