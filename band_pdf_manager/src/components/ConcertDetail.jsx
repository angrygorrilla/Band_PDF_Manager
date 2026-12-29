import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../useApi";
import Confirm from "./Confirm";

export const POLL_MS = 2000;
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

const KIND = { concert: "the concert's folder", section: "a shared folder", file: "a part" };
const DROP = {
  concert: "Delete this concert from the app",
  section: "Leave this folder out of the concert",
  file: "Leave this part out",
};

// What was deleted in Drive since the last update, and whether to make each thing again or drop it.
const MissingInDrive = ({ missing, onResolve, disabled }) => {
  const [choices, setChoices] = useState({});
  const answered = missing.every((m) => choices[m.key]);
  const all = (choice) => setChoices(Object.fromEntries(missing.map((m) => [m.key, choice])));
  return (
    <section className="card missing" aria-labelledby="missing-title">
      <h3 id="missing-title">Missing from your Drive</h3>
      <p>These were made for this concert, but have since been deleted in Google Drive.</p>
      {missing.length > 1 && (
        <div className="row">
          <button type="button" className="small" onClick={() => all("recreate")}>Make all again</button>
          <button type="button" className="small" onClick={() => all("drop")}>Drop all</button>
        </div>
      )}
      {missing.map((m) => (
        <fieldset key={m.key}>
          <legend>{m.name} <span className="hint">({KIND[m.kind]}{m.section && ` for ${m.section}`})</span></legend>
          {[["recreate", "Make it again at the next update"], ["drop", DROP[m.kind]]].map(([value, label]) => (
            <label key={value}>
              <input type="radio" name={m.key} checked={choices[m.key] === value}
                     onChange={() => setChoices({ ...choices, [m.key]: value })} />
              {label}
            </label>
          ))}
        </fieldset>
      ))}
      <button type="button" className="primary" disabled={disabled || !answered} onClick={() => onResolve(choices)}>
        Continue
      </button>
    </section>
  );
};

// an email to everyone in a section, opened in the librarian's own mail app
const mailto = (section, concertName) =>
  `mailto:?bcc=${section.people.map((p) => encodeURIComponent(p.email)).join(",")}` +
  `&subject=${encodeURIComponent(`${concertName}: ${section.name} music`)}` +
  `&body=${encodeURIComponent(`The ${section.name} music for ${concertName} is here:\n${section.folder_url}\n`)}`;

const SectionPlan = ({ section, concertName }) => {
  const people = section.people.filter((p) => !p.has_access);
  const files = [...section.copied.map((name) => [name, ""]), ...section.to_copy.map((name) => [name, "new"]),
    ...section.to_remove.map((name) => [name, "will be removed"])];
  if (section.empty) {
    return section.no_part.length > 0
      ? <p className="problem">No {section.name} part in {section.no_part.join(", ")}.</p>
      : <p className="hint">Nothing for {section.name} in these scores.</p>;
  }
  return (
    <>
      <details>
        <summary>
          {count(section.copied.length + section.to_copy.length, "part")}
          {section.to_copy.length > 0 && `, ${section.to_copy.length} new`}
          {section.to_remove.length > 0 && `, ${section.to_remove.length} to remove`}
          {" · "}{count(section.people.length, "person", "people")}
          {people.length > 0 && `, ${people.length} without access yet`}
          {section.to_unshare.length > 0 && `, ${section.to_unshare.length} losing access`}
        </summary>
        <ul>
          {files.map(([name, note]) => <li key={name + note}>{name} {note && <span className="hint">({note})</span>}</li>)}
        </ul>
        <ul>
          {section.people.map((p) => (
            <li key={p.email}>{p.email} <span className="hint">({p.has_access ? "has access" : "no access yet"})</span></li>
          ))}
          {section.to_unshare.map((email) => <li key={email}>{email} <span className="hint">(will lose access)</span></li>)}
        </ul>
      </details>
      {section.no_part.length > 0 && (
        <p className="problem">No {section.name} part in {section.no_part.join(", ")}, so there is nothing to send for it.</p>
      )}
      {section.folder_url && (
        <p className="links">
          <a href={section.folder_url} target="_blank" rel="noreferrer">Open folder</a>
          {section.people.length > 0 && <a href={mailto(section, concertName)}>Write to the section</a>}
        </p>
      )}
    </>
  );
};

// what pressing "Update Drive" will do, as a list of sentences
function planned(plan) {
  const live = plan.sections.filter((s) => !s.empty);
  const total = (field) => live.reduce((n, s) => n + s[field].length, 0);
  const newPeople = live.reduce((n, s) => n + s.people.filter((p) => !p.has_access).length, 0);
  const newFolders = live.filter((s) => !s.folder_url).length;
  return {
    newPeople,
    lines: [
      newFolders && `Make ${count(newFolders, "shared folder")}`,
      total("to_copy") && `Copy ${count(total("to_copy"), "part")}`,
      total("to_remove") && `Remove ${count(total("to_remove"), "part")}`,
      total("to_rename") && `Rename ${count(total("to_rename"), "part")} to match`,
      plan.rename && "Rename folders to match",
      plan.remove_folders.length && `Move to the trash, and stop sharing: ${plan.remove_folders.join(", ")}`,
      newPeople && `Give ${count(newPeople, "person", "people")} access`,
      total("to_unshare") && `Take access away from ${count(total("to_unshare"), "person", "people")}`,
    ].filter(Boolean),
  };
}

const WORKING = { sync: "Updating Drive", clean: "Removing the folders from Drive", delete: "Deleting the concert" };

// One concert: the scores in it, what each section gets, and the button that puts it all in Drive.
const ConcertDetail = ({ concertId, scores, sections, onClose }) => {
  const api = useApi();
  const [concert, setConcert] = useState(null);
  const [plan, setPlan] = useState(null); // null while it is being worked out
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState(null); // while renaming
  const [notify, setNotify] = useState(true);
  const [message, setMessage] = useState("");
  const latest = useRef(0); // only the newest load may set the plan
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const load = useCallback(async () => {
    const mine = ++latest.current;
    try {
      const { plan: newPlan, ...rest } = await api.json(`/concerts/${concertId}`);
      if (mine !== latest.current || !mounted.current) return;
      setConcert(rest);
      setPlan(newPlan);
      setError(null);
    } catch (err) {
      if (mine !== latest.current || !mounted.current) return;
      if (err.status === 404) onClose(); // it has been deleted
      else setError(err.message);
    }
  }, [api, concertId, onClose]);

  useEffect(() => { load(); }, [load]);
  // `concert` is new after every load, so this goes on until the work is done
  useEffect(() => {
    if (!concert?.busy) return;
    const timer = setTimeout(load, POLL_MS);
    return () => clearTimeout(timer);
  }, [concert, load]);

  // send a change, then work the plan out again; returns whether it was accepted
  const send = async (path, options) => {
    setSaving(true);
    setError(null);
    try {
      const result = await api.json(`/concerts/${concertId}${path}`, options);
      if (!mounted.current) return true;
      if (result.deleted) {
        onClose();
        return true;
      }
      setConcert(result);
      setPlan(null);
      if (!result.busy) load();
      return true;
    } catch (err) {
      if (!mounted.current) return false;
      if (err.code === "missing_in_drive" || err.code === "busy") load();
      setError(err.message);
      return false;
    } finally {
      if (mounted.current) setSaving(false);
    }
  };
  // a tick shows at once, and is taken back if the change is refused
  const change = async (body) => {
    const before = concert;
    setConcert({ ...concert, ...body });
    if (!await send("", { method: "PUT", body }) && mounted.current) setConcert(before);
  };
  const toggle = (list, id) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

  const back = <button type="button" className="small" onClick={onClose}>← All concerts</button>;
  if (!concert) {
    return <>{back}{error ? <p role="alert">{error}</p> : <p className="hint">Loading…</p>}</>;
  }

  const { busy } = concert;
  const locked = busy || saving;
  const inDrive = new Set(scores.map((s) => s.job_id));
  const gone = (plan?.scores ?? []).filter((s) => !s.in_drive && !inDrive.has(s.job_id));
  const todo = plan && planned(plan);
  const missing = plan?.missing ?? [];

  return (
    <div className="concert">
      {back}
      {name === null ? (
        <h1>
          {concert.name}{" "}
          <button type="button" className="small" disabled={locked} onClick={() => setName(concert.name)}>Rename</button>
        </h1>
      ) : (
        <form className="row" onSubmit={(e) => { e.preventDefault(); setName(null); change({ name }); }}>
          <input autoFocus aria-label="Concert name" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
          <button type="submit" className="primary" disabled={!name.trim()}>Save</button>
          <button type="button" onClick={() => setName(null)}>Cancel</button>
        </form>
      )}
      {concert.folder_url && !missing.some((m) => m.kind === "concert") && (
        <p><a href={concert.folder_url} target="_blank" rel="noreferrer">📁 Open in Google Drive</a></p>
      )}

      {busy && (
        <div className="card" role="status">
          <p>{WORKING[concert.action] ?? "Working"}… You can leave this page.</p>
          <progress className="progress" value={concert.progress_total ? concert.progress_done : undefined}
                    max={concert.progress_total || undefined} />
        </div>
      )}
      {error && <p role="alert">{error} <button type="button" className="small" onClick={load}>Try again</button></p>}
      {concert.error && <p role="alert">{concert.error}</p>}
      {concert.problems.length > 0 && (
        <div className="card" role="alert">
          <p>Some things did not work. Updating again tries them again.</p>
          <ul>{concert.problems.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}
      {missing.length > 0 && (
        <MissingInDrive key={missing.map((m) => m.key).join()} missing={missing} disabled={locked}
                        onResolve={(choices) => send("/resolve", { method: "POST", body: { choices } })} />
      )}

      <section aria-labelledby="concert-scores">
        <h2 id="concert-scores">Scores <span className="hint">· {concert.score_ids.length} in this concert</span></h2>
        {scores.length === 0 && <p className="hint">No scores in your Drive yet. Upload one on the Scores tab.</p>}
        <div className="checks">
          {scores.map((s) => (
            <label key={s.job_id}>
              <input type="checkbox" disabled={locked} checked={concert.score_ids.includes(s.job_id)}
                     onChange={() => change({ score_ids: toggle(concert.score_ids, s.job_id) })} />
              {s.title}
            </label>
          ))}
        </div>
        {gone.map((s) => (
          <p key={s.job_id} className="row">
            <span><strong>{s.title}</strong> is no longer in your Drive. Parts already copied for this concert stay.</span>
            <button type="button" className="small" disabled={locked} aria-label={`Remove ${s.title} from the concert`}
                    onClick={() => change({ score_ids: toggle(concert.score_ids, s.job_id) })}>Remove it</button>
          </p>
        ))}
      </section>

      <section aria-labelledby="concert-sections">
        <h2 id="concert-sections">Sections</h2>
        {sections.length === 0 && <p className="hint">No sections yet. Go back to all concerts to add some.</p>}
        <ul className="cards">
          {sections.map((s) => {
            const row = (id) => plan?.sections.find((p) => p.id === id);
            const off = concert.skip_sections.includes(s.id);
            return (
              <li key={s.id} className="score">
                <label>
                  <input type="checkbox" disabled={locked} checked={!off}
                         onChange={() => change({ skip_sections: toggle(concert.skip_sections, s.id) })} />
                  <strong>{s.name}</strong>
                </label>
                {row(s.id) && <SectionPlan section={row(s.id)} concertName={concert.name} />}
                {!off && s.chairs.map((chair) => (
                  <div key={chair.id} className="chair">
                    <label>
                      <input type="checkbox" disabled={locked} checked={!concert.skip_sections.includes(chair.id)}
                             onChange={() => change({ skip_sections: toggle(concert.skip_sections, chair.id) })} />
                      {chair.name} <span className="hint">only</span>
                    </label>
                    {row(chair.id) && <SectionPlan section={row(chair.id)} concertName={concert.name} />}
                  </div>
                ))}
              </li>
            );
          })}
        </ul>
        {plan?.unassigned.length > 0 && sections.length > 0 && (
          <p className="hint">Not in any of these sections, so not copied: {plan.unassigned.join(", ")}.</p>
        )}
        {concert.dropped_count > 0 && (
          <p className="row">
            <span>{count(concert.dropped_count, "part")} left out.</span>
            <button type="button" className="small" disabled={locked} onClick={() => change({ put_back: true })}>Put back</button>
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="concert-update">
        <h2 id="concert-update">Update Drive</h2>
        {!plan && !busy && !error && <p className="hint">Comparing with your Drive…</p>}
        {todo && missing.length === 0 && (todo.lines.length === 0 ? (
          <p className="ok">{concert.folder_url ? "✓ Drive is up to date." : "Nothing to put in Drive yet."}</p>
        ) : (
          <ul>{todo.lines.map((line) => <li key={line}>{line}</li>)}</ul>
        ))}
        {todo?.newPeople > 0 && (
          <>
            <label>
              <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
              Email new people a link to their folder
            </label>
            {notify && (
              <label className="block">
                Message to go with it <span className="hint">(optional)</span>
                <textarea rows={2} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} />
              </label>
            )}
          </>
        )}
        <button type="button" className="primary" disabled={locked || !todo?.lines.length || missing.length > 0}
                onClick={() => send("/sync", { method: "POST", body: { notify, message } })}>
          Update Drive
        </button>
      </section>

      <section aria-labelledby="concert-cleanup">
        <h2 id="concert-cleanup">Clean up</h2>
        <div className="row">
          {concert.folder_url && (
            <Confirm label="Remove from Drive" disabled={locked}
                     question="Move this concert's folders, and everything in them, to your Drive's trash? Players lose access. The concert stays here, and your scores are not touched."
                     choices={[{ label: "Move to trash", danger: true, onChoose: () => send("/clean", { method: "POST" }) }]} />
          )}
          <Confirm label="Delete concert" disabled={locked}
                   question={concert.folder_url ? "Delete this concert? Your scores are not touched." : "Delete this concert?"}
                   choices={concert.folder_url ? [
                     { label: "Delete, and trash its folders", danger: true, onChoose: () => send("?drive=trash", { method: "DELETE" }) },
                     { label: "Delete, but keep its folders shared", onChoose: () => send("?drive=keep", { method: "DELETE" }) },
                   ] : [{ label: "Delete it", danger: true, onChoose: () => send("?drive=keep", { method: "DELETE" }) }]} />
        </div>
      </section>
    </div>
  );
};

export default ConcertDetail;
