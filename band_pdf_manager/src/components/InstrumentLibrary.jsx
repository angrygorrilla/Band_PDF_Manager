import { useState } from "react";
import { partLabel } from "../partLabel";
import { compareParts } from "../scoreOrder";
import { partInstrument } from "../sectionModel";
import FileLink from "./FileLink";

const partName = (part, score) => part.instrument ?? partLabel(part.name, score.title);

// Every part for one instrument, across all the saved scores: what a player looks for.
const InstrumentLibrary = ({ scores }) => {
  const [chosen, setChosen] = useState("");
  const parts = scores.flatMap((score) => score.parts.map((part) => {
    const name = partName(part, score);
    return { ...part, label: name, score, instrument: partInstrument(name) };
  }));
  const instruments = [...new Set(parts.map((p) => p.instrument))].sort(compareParts);
  // the chosen instrument can vanish when the list is refreshed
  const instrument = instruments.includes(chosen) ? chosen : instruments[0];
  const mine = parts.filter((p) => p.instrument === instrument);
  const withParts = scores.filter((score) => mine.some((p) => p.score === score))
    .sort((a, b) => a.title.localeCompare(b.title));

  if (instruments.length === 0) return <p className="hint">No parts saved yet.</p>;
  return (
    <>
      <p>
        <label>
          Instrument{" "}
          <select value={instrument} onChange={(e) => setChosen(e.target.value)}>
            {instruments.map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
        </label>{" "}
        <span className="hint">
          · {mine.length} {mine.length === 1 ? "part" : "parts"} in {withParts.length} of {scores.length} scores
        </span>
      </p>
      <div className="scores">
        {withParts.map((score) => (
          <article key={score.job_id} className="score">
            <h3>{score.title}</h3>
            <ul>
              {mine.filter((p) => p.score === score).sort((a, b) => compareParts(a.label, b.label)).map((part) => (
                <li key={part.id}>
                  <FileLink jobId={score.job_id} file={part}>{part.label}</FileLink>
                  {part.copies > 1 && <span className="hint" title={`The score has ${part.copies} copies of this part`}> ×{part.copies}</span>}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </div>
    </>
  );
};

export default InstrumentLibrary;
