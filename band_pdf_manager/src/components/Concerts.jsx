import { useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import ConcertDetail, { POLL_MS } from "./ConcertDetail";
import Confirm from "./Confirm";
import Sections from "./Sections";
import "./Concerts.css";

const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const formatDate = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });

const state = (concert) => {
  if (concert.busy) return "updating…";
  if (concert.status === "error") return "needs attention";
  return concert.synced_at ? `in Drive, updated ${formatDate(concert.synced_at)}` : "not in Drive yet";
};

// Concert folders left in Drive by concerts that are no longer here: bring one back, or trash it.
const Leftovers = ({ onChange }) => {
  const api = useApi();
  const [found, setFound] = useState(null); // null until asked for
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const run = async (action) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      setFound(await api.json("/concert-folders"));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const restore = (folder, trash) => run(async () => {
    await api.json(`/concert-folders/${folder.id}`, { method: "POST", body: { trash } });
    onChange();
  });

  return (
    <section aria-labelledby="leftovers-title">
      <h2 id="leftovers-title">Clean up old folders</h2>
      <p className="hint">Finds concert folders in Google Drive that no longer have a concert here.</p>
      <button type="button" disabled={busy} onClick={() => run(async () => {})}>{busy ? "Looking…" : "Look for old folders"}</button>
      {error && <p role="alert">{error}</p>}
      {found?.length === 0 && <p className="ok">✓ None found.</p>}
      <ul className="cards">
        {found?.map((folder) => (
          <li key={folder.id} className="score">
            <h3><a href={folder.url} target="_blank" rel="noreferrer">📁 {folder.name}</a></h3>
            <div className="row">
              <button type="button" className="small" disabled={busy} aria-label={`Bring back ${folder.name}`}
                      onClick={() => restore(folder, false)}>Bring back</button>
              <Confirm label="Move to trash" ariaLabel={`Move ${folder.name} to the trash`} disabled={busy}
                       question="Move this folder, and everything in it, to the trash in Drive? Players lose access."
                       choices={[{ label: "Move to trash", danger: true, onChoose: () => restore(folder, true) }]} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
};

// The Concerts tab: every concert, the band's sections, and cleaning up. Opening a concert shows ConcertDetail.
const Concerts = () => {
  const api = useApi();
  const [data, setData] = useState(null); // { concerts, sections, scores }
  const [openId, setOpenId] = useState(null);
  const [name, setName] = useState("");
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [concerts, sections, scores] = await Promise.all([
        api.json("/concerts"),
        api.json("/sections"),
        // without Drive there are no scores to choose, but the concerts and sections still show
        api.json("/files").catch((err) => {
          setError(err.message);
          return [];
        }),
      ]);
      setData({ concerts, sections, scores });
    } catch (err) {
      setError(err.message);
    }
  }, [api]);
  useEffect(() => { load(); }, [load]);

  // `data` is new after every load, so this goes on until no concert is being worked on
  const anyBusy = data?.concerts.some((c) => c.busy) ?? false;
  useEffect(() => {
    if (!anyBusy || openId) return;
    const timer = setTimeout(load, POLL_MS);
    return () => clearTimeout(timer);
  }, [anyBusy, data, openId, load]);

  const close = useCallback(() => {
    setOpenId(null);
    load();
  }, [load]);

  const create = async (e) => {
    e.preventDefault();
    setError(null);
    try {
      const concert = await api.json("/concerts", { method: "POST", body: { name } });
      setName("");
      setOpenId(concert.id);
    } catch (err) {
      setError(err.message);
    }
  };

  if (!data) return error ? <p role="alert">{error}</p> : <p className="hint">Loading…</p>;
  if (openId) {
    return <ConcertDetail key={openId} concertId={openId} scores={data.scores} sections={data.sections} onClose={close} />;
  }

  return (
    <div className="concerts">
      <p className="work-in-progress" role="note">
        <strong>Work in progress.</strong> Concerts are new and still being worked on. Before you update Drive, check
        the preview, and try it with your own address first.
      </p>
      {error && <p role="alert">{error}</p>}
      <section aria-labelledby="concerts-title">
        <h2 id="concerts-title">Concerts</h2>
        <form className="row" onSubmit={create}>
          <input aria-label="New concert name" placeholder="Christmas 2026" maxLength={80} value={name}
                 onChange={(e) => setName(e.target.value)} />
          <button type="submit" className="primary" disabled={!name.trim()}>Create concert</button>
        </form>
        {data.concerts.length === 0 && (
          <p className="hint">No concerts yet. Create one, choose its scores, and each section gets a shared folder with its parts.</p>
        )}
        <ul className="cards">
          {data.concerts.map((c) => (
            <li key={c.id} className="score">
              <h3>{c.name} <span className="hint">· {count(c.score_ids.length, "score")} · {state(c)}</span></h3>
              <button type="button" className="small" aria-label={`Open ${c.name}`} onClick={() => setOpenId(c.id)}>Open</button>
            </li>
          ))}
        </ul>
      </section>
      <Sections sections={data.sections} scores={data.scores} onChange={load} />
      <Leftovers onChange={load} />
    </div>
  );
};

export default Concerts;
