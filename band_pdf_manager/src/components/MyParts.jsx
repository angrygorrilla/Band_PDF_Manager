import { useCallback, useEffect, useState } from "react";
import { may, useBand } from "../band";
import { fileName, getAll, joinPdfs, saveAs } from "../printSet";
import { compareParts } from "../scoreOrder";
import { useApi } from "../useApi";
import FileLink from "./FileLink";
import "./MyParts.css";

const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const list = (names) => names.join(", ");

// Asks which parts are someone's own: for a member, out of those that what they play can mean ("Trumpet": 1, 2 or 3);
// for a librarian or admin, out of all the band's parts. found: what /my-parts gave.
// onSave(parts) saves the choice; onCancel is missing the first time, when there is nothing to go back to.
const ChooseParts = ({ found, onSave, onCancel }) => {
  const any = may(useBand(), "view_parts") ? "Tick every part you play." : null;
  // what they had stays ticked, except a name that now means several parts
  const had = found.ask && !found.unclear.length ? [] : found.mine.filter((p) => !found.unclear.includes(p));
  const [ticked, setTicked] = useState(had);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const options = [...new Set([...found.options, ...had])].sort(compareParts);

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSave(ticked);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form className="card choose-parts" onSubmit={save}>
      <fieldset>
        <legend>Which parts are yours?</legend>
        {found.unclear.length > 0 && (
          <p role="status">The band now has more than one part for {list(found.unclear)}. Tick the ones that are yours.</p>
        )}
        <p className="hint">
          {any ?? `You play ${list(found.said)}, and the band has more than one part for that. Tick all of yours.`}
        </p>
        <div className="checks">
          {options.map((part) => (
            <label key={part}>
              <input type="checkbox" checked={ticked.includes(part)}
                     onChange={(e) => setTicked(e.target.checked ? [...ticked, part] : ticked.filter((t) => t !== part))} />
              {part}
            </label>
          ))}
        </div>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <div className="row">
        <button type="submit" className="primary" disabled={busy || ticked.length === 0}>{busy ? "Saving…" : "Show my parts"}</button>
        {onCancel && <button type="button" onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
};

// What someone plays, in every one of the band's scores: open or download one, or get them all as one PDF to print.
// For a member, this is all there is of the band's scores.
const MyParts = () => {
  const api = useApi();
  const band = useBand();
  const [found, setFound] = useState(null); // what the server gave: {said, options, mine, ask, unclear, parts, scores, without}
  const [choosing, setChoosing] = useState(false);
  const [left, setLeft] = useState([]); // ids of the parts unticked, to leave out of the one PDF
  const [newSheet, setNewSheet] = useState(false);
  const [working, setWorking] = useState(null); // what is being downloaded, in words
  const [done, setDone] = useState(null);
  const [error, setError] = useState(null);

  const show = useCallback((answer) => setFound({
    ...answer, parts: [...answer.parts].sort((a, b) => a.title.localeCompare(b.title) || compareParts(a.part, b.part)),
  }), []);
  useEffect(() => {
    let stopped = false;
    api.json("/my-parts").then((answer) => !stopped && show(answer), (e) => !stopped && setError(e.message));
    return () => {
      stopped = true;
    };
  }, [api, show]);

  if (!found) return error ? <p role="alert">{error}</p> : <p className="hint">Loading your parts…</p>;

  const get = async (part) => {
    try {
      return await api.blob(`/scores/${part.job_id}/files/${part.id}`);
    } catch (e) {
      throw new Error(`“${part.title}” couldn't be downloaded: ${e.message}`);
    }
  };
  const run = async (what, action) => {
    setWorking(what);
    setError(null);
    setDone(null);
    try {
      await action();
    } catch (e) {
      setError(e.message);
    }
    setWorking(null);
  };
  const one = (part) => run(`Downloading ${part.title}…`, async () => {
    saveAs(await get(part), fileName(`${part.title} - ${part.part}`));
  });
  const ticked = found.parts.filter((p) => !left.includes(p.id));
  const together = () => run(`Downloading 0 of ${ticked.length}…`, async () => {
    const blobs = await getAll(ticked, get, { onProgress: (n) => setWorking(`Downloading ${n} of ${ticked.length}…`) });
    setWorking("Putting them together…");
    const joined = await joinPdfs(ticked.map((p, i) => ({ name: p.title, blob: blobs[i] })), { newSheet });
    saveAs(joined.blob, fileName(`${band.name} - ${list(found.mine)}`));
    setDone(`Downloaded ${count(ticked.length, "part")} as one PDF of ${count(joined.pages, "page")}.`);
  });
  const choose = async (parts) => {
    show(await api.json("/my-parts", { method: "PUT", body: { parts } }));
    setLeft([]);
    setDone(null);
    setChoosing(false);
  };

  if (found.scores === 0) {
    return <p className="hint">The band has no scores yet. Once a librarian adds one, you can find your part here.</p>;
  }
  if (!found.said.length && !may(band, "view_parts")) {
    return (
      <section className="card">
        <h2>Nobody has said what you play yet</h2>
        <p>Ask one of the band&apos;s admins to set it on their Band tab. Your parts will then be here.</p>
      </section>
    );
  }
  if (choosing || found.ask) {
    return <ChooseParts found={found} onSave={choose} onCancel={choosing ? () => setChoosing(false) : undefined} />;
  }
  return (
    <section className="my-parts" aria-labelledby="my-parts-title">
      <h2 id="my-parts-title">My parts</h2>
      <p>
        You play <strong>{list(found.mine)}</strong>{" "}
        {found.options.length > 0 && (
          <button type="button" className="small" disabled={!!working} onClick={() => setChoosing(true)}>Change</button>
        )}
      </p>
      {found.parts.length === 0 ? <p className="hint">None of the band&apos;s scores has a part for you yet.</p> : (
        <>
          <div className="card print-all">
            <button type="button" className="primary" disabled={!!working || ticked.length === 0} onClick={together}>
              Download {ticked.length === found.parts.length ? `all ${ticked.length}` : ticked.length} as one PDF
            </button>
            <label>
              <input type="checkbox" checked={newSheet} onChange={(e) => setNewSheet(e.target.checked)} />
              Start each piece on a new sheet, for printing double-sided
            </label>
            {working && <p role="status" className="hint">⏳ {working}</p>}
            {done && <p role="status" className="ok">✓ {done}</p>}
            {error && <p role="alert">{error}</p>}
          </div>
          <p>
            <button type="button" className="small" disabled={left.length === 0} onClick={() => setLeft([])}>Tick all</button>{" "}
            <button type="button" className="small" disabled={ticked.length === 0}
                    onClick={() => setLeft(found.parts.map((p) => p.id))}>Untick all</button>
          </p>
          <ul>
            {found.parts.map((part) => (
              <li key={part.id}>
                <input type="checkbox" aria-label={`Put ${part.title} (${part.part}) in the one PDF`} checked={!left.includes(part.id)}
                       onChange={(e) => setLeft(e.target.checked ? left.filter((id) => id !== part.id) : [...left, part.id])} />
                <span className="piece">
                  <FileLink jobId={part.job_id} file={{ id: part.id, name: `${part.title} - ${part.part}` }}>{part.title}</FileLink>{" "}
                  <span className="hint">{part.part}</span>
                </span>
                <button type="button" className="small" disabled={!!working} aria-label={`Download ${part.title} (${part.part})`}
                        onClick={() => one(part)}>Download</button>
              </li>
            ))}
          </ul>
        </>
      )}
      {found.without > 0 && found.parts.length > 0 && (
        <p className="hint">{count(found.without, "other score")} {found.without === 1 ? "has" : "have"} no part for you.</p>
      )}
    </section>
  );
};

export default MyParts;
