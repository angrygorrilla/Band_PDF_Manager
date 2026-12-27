import { useId, useState } from "react";
import { example, importProblem, isFullScore, repeated, suggested, unnamedFolders } from "../importModel";
import { ALL_INSTRUMENTS, FULL_SCORE } from "../sectionModel";
import "./ReportProblem.css"; // the rows of buttons
import "./ImportScore.css";

// a file in a zip has nowhere to link to
const FileName = ({ file, withFolder }) => {
  const name = `${file.folder && withFolder ? `${file.folder} / ` : ""}${file.name}`;
  return file.url ? <a href={file.url} target="_blank" rel="noreferrer">{name}</a> : <span>{name}</span>;
};

const WAYS = [
  ["names", "The file names say the part"],
  ["folders", "The folder names say the instrument"],
];

// How a score's parts are marked, and which part each of its files is: for files chosen in Drive (ImportScore) and
// for a zipped folder (ReviewZip). scan is what the server read from them; onAdd({title, files}) gets the choices.
// children are the buttons beside the one that adds the score. Without onChooseMore, there are no more to choose.
const CheckFiles = ({ scan, busy, onAdd, onChooseMore, onNameFolders, addLabel = "Add score", children }) => {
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
            <FileName file={file} withFolder={scan.files.some((f) => f.folder !== file.folder)} />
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

      {onChooseMore && (
        <div className="report-buttons">
          <button type="button" disabled={!!busy} onClick={() => onChooseMore(folderNames)}>Choose more files</button>
        </div>
      )}
      {problem && <p className="hint" role="status">{problem}</p>}
      <div className="report-buttons end">
        {children}
        <button type="submit" className="primary" disabled={!!busy || !!problem}>{busy ?? addLabel}</button>
      </div>
    </form>
  );
};

export default CheckFiles;
