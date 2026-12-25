import { useState } from "react";
import { useApi } from "../useApi";
import { INSTRUMENT_NAMES } from "../folderMatch";
import { FULL_SCORE, emailsIn, partInstrument, suggestInstruments } from "../sectionModel";
import Confirm from "./Confirm";

const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

// The form for a new section, or for changing one. Its instruments are filled in from its name until the
// librarian changes them. found: the instruments the librarian's scores have parts for; partNames: those parts.
const SectionForm = ({ section, found, partNames, onSaved, onCancel }) => {
  const api = useApi();
  const [name, setName] = useState(section?.name ?? "");
  const [chosen, setChosen] = useState(section?.instruments ?? null); // null: follow the name
  const [other, setOther] = useState("");
  const [emails, setEmails] = useState(section?.emails.join("\n") ?? "");
  // what each person plays, as typed: { email: "Trumpet 1, Cornet" }; nothing means all the section's parts
  const [players, setPlayers] = useState(
    Object.fromEntries(Object.entries(section?.players ?? {}).map(([email, parts]) => [email, parts.join(", ")])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const people = emailsIn(emails);
  const instruments = chosen ?? suggestInstruments(name);
  const options = [...new Set([...instruments, ...found, FULL_SCORE])];
  const toggle = (instrument) => setChosen(
    instruments.includes(instrument) ? instruments.filter((i) => i !== instrument) : [...instruments, instrument]);
  const addOther = () => {
    const instrument = partInstrument(other.trim());
    if (instrument && !instruments.includes(instrument)) setChosen([...instruments, instrument]);
    setOther("");
  };

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.json(section ? `/sections/${section.id}` : "/sections", {
        method: section ? "PUT" : "POST", body: {
          name, instruments, emails,
          players: Object.fromEntries(people.filter((e) => players[e]?.trim()).map((e) => [e, players[e].split(",")])),
        },
      }));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form className="card section-form" onSubmit={save} aria-label={section ? `Change ${section.name}` : "New section"}>
      <label>
        Section name
        <input autoFocus value={name} maxLength={80} placeholder="Trumpets" onChange={(e) => setName(e.target.value)} />
      </label>
      <fieldset>
        <legend>Parts it gets</legend>
        <div className="checks">
          {options.map((instrument) => (
            <label key={instrument}>
              <input type="checkbox" checked={instruments.includes(instrument)} onChange={() => toggle(instrument)} />
              {instrument}
            </label>
          ))}
        </div>
        <div className="row">
          <input aria-label="Another instrument" placeholder="Another instrument" list="all-instruments" value={other}
                 onChange={(e) => setOther(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addOther(); } }} />
          <datalist id="all-instruments">{INSTRUMENT_NAMES.map((i) => <option key={i} value={i} />)}</datalist>
          <button type="button" onClick={addOther} disabled={!other.trim()}>Add</button>
        </div>
      </fieldset>
      <label>
        Email addresses
        <textarea rows={4} value={emails} placeholder={"ann@example.com\nbob@example.com"}
                  onChange={(e) => setEmails(e.target.value)} />
        <span className="hint">One per line, or paste a list with commas. Nobody is contacted until you update a concert.</span>
      </label>
      {people.length > 0 && (
        <details open={Object.keys(section?.players ?? {}).length > 0}>
          <summary>Send someone only their own part</summary>
          <p className="hint">Leave a box empty to send that person all the section's parts. For two parts, put a comma between them.</p>
          <datalist id="section-parts">
            {partNames.filter((p) => instruments.includes(partInstrument(p))).map((p) => <option key={p} value={p} />)}
          </datalist>
          {people.map((email) => (
            <label key={email} className="player">
              <span>{email}</span>
              <input list="section-parts" placeholder="All parts" value={players[email] ?? ""}
                     onChange={(e) => setPlayers({ ...players, [email]: e.target.value })} />
            </label>
          ))}
        </details>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="row">
        <button type="submit" className="primary" disabled={busy || !name.trim()}>Save section</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
};

// The sections of the band: the parts each gets, and who to share them with. Kept for every concert.
const Sections = ({ sections, scores, onChange }) => {
  const api = useApi();
  const [editing, setEditing] = useState(null); // a section's id, "new", or null
  const [error, setError] = useState(null);
  const found = [...new Set(scores.flatMap((s) => s.parts.map((p) => partInstrument(p.instrument ?? p.name))))].sort();
  const partNames = [...new Set(scores.flatMap((s) => s.parts.map((p) => p.instrument).filter(Boolean)))].sort();

  const saved = () => {
    setEditing(null);
    onChange();
  };
  const remove = async (section) => {
    setError(null);
    try {
      await api.json(`/sections/${section.id}`, { method: "DELETE" });
      onChange();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <section aria-labelledby="sections-title">
      <h2 id="sections-title">Sections</h2>
      <p className="hint">Who plays what, and where to send it. Every concert uses these.</p>
      {error && <p role="alert">{error}</p>}
      <ul className="cards">
        {sections.map((section) => (
          <li key={section.id}>
            {editing === section.id ? (
              <SectionForm section={section} found={found} partNames={partNames} onSaved={saved} onCancel={() => setEditing(null)} />
            ) : (
              <div className="score">
                <h3>{section.name} <span className="hint">· {count(section.emails.length, "address", "addresses")}</span></h3>
                <p className="hint">{section.instruments.join(", ")}</p>
                {section.emails.length > 0 && (
                  <p className="emails">
                    {section.emails.map((e) => (section.players[e] ? `${e} (${section.players[e].join(", ")})` : e)).join(", ")}
                  </p>
                )}
                <div className="row">
                  <button type="button" className="small" aria-label={`Change ${section.name}`}
                          onClick={() => setEditing(section.id)}>Change</button>
                  <Confirm label="Delete" ariaLabel={`Delete ${section.name}`}
                           question={`Delete ${section.name}? Folders already shared stay shared until you update each concert.`}
                           choices={[{ label: "Delete section", danger: true, onChoose: () => remove(section) }]} />
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>
      {editing === "new"
        ? <SectionForm found={found} partNames={partNames} onSaved={saved} onCancel={() => setEditing(null)} />
        : <button type="button" onClick={() => setEditing("new")}>Add a section</button>}
    </section>
  );
};

export default Sections;
