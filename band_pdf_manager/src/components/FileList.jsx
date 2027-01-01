import { useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import { useAuth } from "../useAuth";
import { may, useBand } from "../band";
import ScoreActions from "./ScoreActions";
import { partLabel } from "../partLabel";
import { compareParts } from "../scoreOrder";
import AddToConcert from "./AddToConcert";
import FileLink from "./FileLink";
import ImportScore, { AddedBox } from "./ImportScore";
import InstrumentLibrary from "./InstrumentLibrary";

const formatDate = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
// a file added from the user's Drive may be called anything: it is listed as the part the librarian said it is
const listedAs = (part, score) => (score.imported && part.instrument) || partLabel(part.name, score.title);
// a score's parts in score order: flutes first, percussion last
const inScoreOrder = (score) => {
  const name = (part) => part.instrument ?? partLabel(part.name, score.title);
  return [...score.parts].sort((a, b) => compareParts(name(a), name(b)));
};

// Uploads waiting for the librarian to check their parts, then the user's split scores from Google Drive.
// refreshKey changes when it should reload; onReview(jobId, kind) opens the review screen. onReopened(job) follows a
// saved score that is being opened again; busy says a job is already being followed.
// What the person's role in the band doesn't allow is left out: a member sees only the list, and the full scores.
// added is a score just saved from a zipped folder, to offer to concerts; onAddedDone() is called after that.
const FileList = ({ refreshKey, onReview, onReopened, busy, added, onAddedDone }) => {
  const { isAuthenticated } = useAuth();
  const api = useApi();
  const band = useBand();
  const manages = may(band, "manage_scores");
  const managesConcerts = may(band, "manage_concerts");
  const seesParts = may(band, "view_parts");
  const [scores, setScores] = useState(null); // null until the first load finishes
  const [waiting, setWaiting] = useState([]); // jobs in review
  const [concerts, setConcerts] = useState([]);
  const [view, setView] = useState("score"); // or "instrument"
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setMessage(null);
    const [jobs, files, allConcerts] = await Promise.allSettled([
      manages ? api.json("/jobs") : [], api.json("/files"), managesConcerts ? api.json("/concerts") : [],
    ]);
    if (allConcerts.status === "fulfilled") setConcerts(allConcerts.value);
    else console.error("Could not load concerts", allConcerts.reason);
    if (jobs.status === "fulfilled") {
      setWaiting(jobs.value.filter((job) => job.status === "review"));
    } else {
      console.error("Could not load uploads", jobs.reason);
    }
    if (files.status === "fulfilled") {
      setScores(files.value);
    } else if (files.reason.status === 409) {
      setScores([]);
      setMessage(files.reason.message || "Connect Google Drive to see your parts.");
    } else {
      console.error("Could not load files", files.reason);
      setMessage(`❌ ${files.reason.message || "Could not load your files."}`);
    }
    setLoading(false);
  }, [api, manages, managesConcerts]);

  useEffect(() => {
    if (isAuthenticated) load();
  }, [isAuthenticated, load, refreshKey]);

  if (!isAuthenticated) return null;

  // one that was open already may be waiting to be checked: go straight to it
  const reopened = (job) => (job.status === "review" ? onReview(job.id, job.kind) : onReopened(job));

  return (
    <section className="file-list">
      {waiting.length > 0 && (
        <section className="waiting">
          <h2>Waiting for you to check</h2>
          <ul>
            {waiting.map((job) => (
              <li key={job.id}>
                <strong>{job.title}</strong>{" "}
                <span className="hint">
                  · {job.replaces && "changing a saved score · "}{job.kind === "zip" ? "zipped folder" : `${job.page_count} pages`} · {job.replaces ? "opened" : "uploaded"} {formatDate(job.created_at)}
                  {job.expires_at && ` · removed on ${formatDate(job.expires_at)} if not saved`}
                </span>{" "}
                <button onClick={() => onReview(job.id, job.kind)}>Check parts</button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {added && scores && managesConcerts && (
        <AddedBox score={added} concerts={concerts} onConcerts={setConcerts} onClose={onAddedDone} />
      )}
      <h2>
        {band.drive.yours ? "Your scores" : "Scores"}{" "}
        <button onClick={load} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>{" "}
        {manages && band.drive.yours && <ImportScore concerts={concerts} onConcerts={setConcerts} onAdded={load} />}
      </h2>
      {message && <p className="hint">{message}</p>}
      {scores?.length === 0 && !message && (
        <p className="hint">
          No scores yet.{manages && ` Upload one above${band.drive.yours ? ", or add one that is in your Drive already" : ""}.`}
        </p>
      )}
      {scores?.length > 0 && seesParts && (
        <p className="view-choice" role="group" aria-label="Show scores">
          {[["score", "By score"], ["instrument", "By instrument"]].map(([id, label]) => (
            <button key={id} type="button" className="small" aria-pressed={view === id} onClick={() => setView(id)}>
              {label}
            </button>
          ))}
        </p>
      )}
      {scores?.length > 0 && seesParts && view === "instrument" && <InstrumentLibrary scores={scores} />}
      {scores?.length > 0 && view === "score" && (
        <div className="scores">
          {scores.map((score) => (
            <article key={score.job_id} className="score">
              <h3>
                {score.folder_url
                  ? <a href={score.folder_url} target="_blank" rel="noreferrer">📁 {score.title}</a>
                  : score.title}{" "}
                <span className="hint">· {score.parts_count ?? score.parts.length} parts</span>
              </h3>
              <ul>
                {score.score && (
                  <li key={score.score.id}>
                    <FileLink jobId={score.job_id} file={score.score}><strong>Full score</strong></FileLink>
                  </li>
                )}
                {!score.score && !seesParts && <li className="hint">It was saved without a full score.</li>}
                {inScoreOrder(score).map((part) => (
                  <li key={part.id}>
                    <FileLink jobId={score.job_id} file={part}>{listedAs(part, score)}</FileLink>
                    {part.copies > 1 && <span className="hint" title={`The score has ${part.copies} copies of this part`}> ×{part.copies}</span>}
                  </li>
                ))}
              </ul>
              {managesConcerts && <AddToConcert score={score} concerts={concerts} onChange={setConcerts} />}
              {manages && <ScoreActions score={score} concerts={concerts} busy={busy} onReopened={reopened} onRemoved={load} />}
            </article>
          ))}
        </div>
      )}
    </section>
  );
};

export default FileList;
