import { useCallback, useEffect, useState } from "react";
import { useAuth0 } from "@auth0/auth0-react";
import { API_BASE, AUTH0_TOKEN_PARAMS } from "../config";

// The user's split scores, read from their Google Drive. refreshKey changes when it should reload.
const FileList = ({ refreshKey }) => {
  const { isAuthenticated, getAccessTokenSilently } = useAuth0();
  const [scores, setScores] = useState(null); // null until the first load finishes
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setMessage(null);
    try {
      const token = await getAccessTokenSilently(AUTH0_TOKEN_PARAMS);
      const res = await fetch(`${API_BASE}/files`, { headers: { Authorization: `Bearer ${token}` } });
      const body = await res.json().catch(() => ({}));
      if (res.status === 409) {
        setScores([]);
        setMessage(body.description || "Connect Google Drive to see your parts.");
      } else if (!res.ok) {
        setMessage(`❌ ${body.description || `Could not load your files (${res.status})`}`);
      } else {
        setScores(body);
      }
    } catch (error) {
      console.error("Could not load files", error);
      setMessage("❌ Could not load your files.");
    } finally {
      setLoading(false);
    }
  }, [getAccessTokenSilently]);

  useEffect(() => {
    if (isAuthenticated) load();
  }, [isAuthenticated, load, refreshKey]);

  if (!isAuthenticated) return null;

  return (
    <section className="file-list">
      <h2>
        Your scores{" "}
        <button onClick={load} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>
      </h2>
      {message && <p>{message}</p>}
      {scores?.length === 0 && !message && <p>No scores yet. Upload a full score above to split it into parts.</p>}
      {scores?.map((score) => (
        <article key={score.job_id} className="score">
          <h3>
            <a href={score.folder_url} target="_blank" rel="noreferrer">{score.title}</a>
          </h3>
          <ul>
            {score.parts.map((part) => (
              <li key={part.id}>
                <a href={part.url} target="_blank" rel="noreferrer">{part.name}</a>
              </li>
            ))}
            {score.score && (
              <li key={score.score.id}>
                <a href={score.score.url} target="_blank" rel="noreferrer">{score.score.name}</a> (full score)
              </li>
            )}
          </ul>
        </article>
      ))}
    </section>
  );
};

export default FileList;
