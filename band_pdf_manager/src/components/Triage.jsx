import { Fragment, useCallback, useEffect, useState } from "react";
import { useApi } from "../useApi";
import "./Admin.css";
import "./Triage.css";

// the values are reports.py's
const STATUSES = [["new", "New"], ["accepted", "Accepted"], ["in_progress", "In progress"], ["fixed", "Fixed"],
  ["wont_fix", "Won't fix"]];
const PRIORITIES = [["high", "High"], ["medium", "Medium"], ["low", "Low"]];
const CLOSED = ["fixed", "wont_fix"];
const FILTERS = [["open", "Open"], ["all", "All"], ...STATUSES];

const formatDate = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const matches = (report, filter) =>
  filter === "all" || (filter === "open" ? !CLOSED.includes(report.status) : report.status === filter);

// The problems users have reported, for the admins to work through: a table, newest first, where each report's
// status and priority can be changed, and opened to see everything sent with it.
const Triage = ({ onClose }) => {
  const api = useApi();
  const [reports, setReports] = useState(null);
  const [filter, setFilter] = useState("open");
  const [opened, setOpened] = useState(null); // id
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setReports(await api.json("/reports"));
    } catch (e) {
      setError(e.message);
    }
  }, [api]);
  useEffect(() => {
    load();
  }, [load]);

  // returns whether it was saved
  const change = useCallback(async (id, body) => {
    setError(null);
    try {
      const updated = await api.json(`/reports/${id}`, { method: "PATCH", body });
      setReports((prev) => prev.map((r) => (r.id === id ? updated : r)));
      return true;
    } catch (e) {
      setError(`The change wasn't saved: ${e.message}`);
      return false;
    }
  }, [api]);

  const remove = async (id) => {
    if (!window.confirm("Delete this report and its screenshot? This can't be undone.")) return;
    setError(null);
    try {
      await api.json(`/reports/${id}`, { method: "DELETE" });
      setReports((prev) => prev.filter((r) => r.id !== id));
    } catch (e) {
      setError(`The report wasn't deleted: ${e.message}`);
    }
  };

  const shown = reports?.filter((r) => matches(r, filter)) ?? [];
  return (
    <section className="admin-page triage" aria-labelledby="triage-title">
      <button type="button" className="admin-back" onClick={onClose}>← Back to my scores</button>
      <h1 id="triage-title">Bug reports</h1>
      <div className="admin-bar">
        <label>
          Show{" "}
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            {FILTERS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}{reports ? ` (${reports.filter((r) => matches(r, value)).length})` : ""}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={load}>Refresh</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!reports && !error && <p className="hint">Loading…</p>}
      {reports && shown.length === 0 && <p className="hint">No reports here.</p>}
      {shown.length > 0 && (
        <table>
          <thead>
            <tr>
              <th scope="col">Reported</th>
              <th scope="col">Problem</th>
              <th scope="col">Status</th>
              <th scope="col">Priority</th>
              <th scope="col"><span className="visually-hidden">Details</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map((report) => (
              <Fragment key={report.id}>
                <tr className={report.status === "new" ? "is-new" : undefined}>
                  <td className="when">{formatDate(report.reported_at)}</td>
                  <td className="problem">
                    <span className="about-line">{report.about}</span>
                    <span className="hint">{[report.email, report.screen].filter(Boolean).join(" · ")}</span>
                  </td>
                  <td>
                    <select
                      aria-label="Status"
                      value={report.status}
                      onChange={(e) => change(report.id, { status: e.target.value })}
                    >
                      {STATUSES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                  </td>
                  <td>
                    <select
                      aria-label="Priority"
                      value={report.priority ?? ""}
                      onChange={(e) => change(report.id, { priority: e.target.value || null })}
                    >
                      <option value="">Not set</option>
                      {PRIORITIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                  </td>
                  <td>
                    <button
                      type="button"
                      aria-expanded={opened === report.id}
                      onClick={() => setOpened(opened === report.id ? null : report.id)}
                    >
                      {opened === report.id ? "Hide" : "Details"}
                    </button>
                  </td>
                </tr>
                {opened === report.id && (
                  <tr className="details">
                    <td colSpan={5}>
                      <Details report={report} onChange={change} onDelete={() => remove(report.id)} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};

function Details({ report, onChange, onDelete }) {
  const [notes, setNotes] = useState(report.notes);
  const [saving, setSaving] = useState(false);
  const saveNotes = async () => {
    setSaving(true);
    await onChange(report.id, { notes });
    setSaving(false);
  };

  return (
    <div className="report-details">
      <div>
        <h3>What went wrong</h3>
        <p className="about">{report.about}</p>
        <h3>Buttons pressed before it</h3>
        {report.actions.length ? (
          <ol>
            {report.actions.map((a, i) => (
              <li key={i}>
                <span className="hint">{new Date(a.at).toLocaleTimeString(undefined, { timeStyle: "medium" })}</span>{" "}
                {a.label}
              </li>
            ))}
          </ol>
        ) : <p className="hint">None</p>}
        <h3>Where</h3>
        <ul>
          {report.screen && <li>Screen: {report.screen}</li>}
          {report.job_id && <li>Score: job {report.job_id}</li>}
          {report.window_size && <li>Window: {report.window_size}</li>}
          {report.browser && <li>Browser: {report.browser}</li>}
        </ul>
      </div>
      <div>
        <h3>Screenshot</h3>
        {report.has_screenshot ? <Screenshot id={report.id} /> : <p className="hint">None sent</p>}
        <h3><label htmlFor={`notes-${report.id}`}>Notes</label></h3>
        <textarea id={`notes-${report.id}`} rows={3} maxLength={4000} value={notes}
                  onChange={(e) => setNotes(e.target.value)} />
        <div className="admin-bar">
          <button type="button" onClick={saveNotes} disabled={saving || notes === report.notes}>
            {saving ? "Saving…" : "Save notes"}
          </button>
          <button type="button" className="delete" onClick={onDelete}>Delete report</button>
        </div>
      </div>
    </div>
  );
}

// fetched with the token, so it can't be a plain <img src>
function Screenshot({ id }) {
  const api = useApi();
  const [url, setUrl] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let stopped = false;
    let made = null;
    api.blob(`/reports/${id}/screenshot`).then(
      (blob) => {
        if (stopped) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
      },
      () => !stopped && setFailed(true),
    );
    return () => {
      stopped = true;
      if (made) URL.revokeObjectURL(made);
    };
  }, [api, id]);
  if (failed) return <p role="alert">The screenshot could not be loaded.</p>;
  if (!url) return <p className="hint">Loading…</p>;
  return (
    <a href={url} target="_blank" rel="noreferrer">
      <img src={url} alt="What the user saw. Opens full size" />
    </a>
  );
}

export default Triage;
