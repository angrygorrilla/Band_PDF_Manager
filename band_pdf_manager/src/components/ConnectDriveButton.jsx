import { useCallback, useEffect, useState } from "react";
import { useAuth0 } from "@auth0/auth0-react";
import { API_BASE, AUTH0_TOKEN_PARAMS, GOOGLE_CLIENT_ID } from "../config";

// drive.file only gives access to files this app creates (or the user picks)
const GOOGLE_SCOPES = "openid email https://www.googleapis.com/auth/drive.file";
const GIS_SRC = "https://accounts.google.com/gsi/client";

let gisPromise;
// Load Google Identity Services once
function loadGis() {
  if (!gisPromise) {
    gisPromise = new Promise((resolve, reject) => {
      if (window.google?.accounts?.oauth2) {
        resolve(window.google);
        return;
      }
      const script = document.createElement("script");
      script.src = GIS_SRC;
      script.async = true;
      script.onload = () => resolve(window.google);
      script.onerror = () => {
        gisPromise = undefined;
        reject(new Error("Could not load Google sign-in"));
      };
      document.head.appendChild(script);
    });
  }
  return gisPromise;
}

// onChange is called after Drive is connected or disconnected
const ConnectDriveButton = ({ onChange }) => {
  const { isAuthenticated, getAccessTokenSilently } = useAuth0();
  const [drive, setDrive] = useState(null); // {connected, google_email} once loaded
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const api = useCallback(
    async (path, options = {}) => {
      const token = await getAccessTokenSilently(AUTH0_TOKEN_PARAMS);
      const res = await fetch(`${API_BASE}${path}`, {
        ...options,
        headers: { ...options.headers, Authorization: `Bearer ${token}` },
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.description || `Request failed (${res.status})`);
      return body;
    },
    [getAccessTokenSilently]
  );

  useEffect(() => {
    if (!isAuthenticated) return;
    loadGis().catch(() => {}); // preload so the popup opens straight from the click
    api("/google/status")
      .then((status) => {
        setDrive(status);
        setError(null);
      })
      .catch((e) => {
        console.error("Google Drive status check failed", e.error ?? "", e);
        setError(e.message);
      });
  }, [isAuthenticated, api]);

  const connect = async () => {
    setError(null);
    if (!GOOGLE_CLIENT_ID) {
      setError("VITE_GOOGLE_CLIENT_ID is not set (see .env.example)");
      return;
    }
    try {
      const google = await loadGis();
      const client = google.accounts.oauth2.initCodeClient({
        client_id: GOOGLE_CLIENT_ID,
        scope: GOOGLE_SCOPES,
        ux_mode: "popup",
        callback: async (response) => {
          if (response.error) {
            setError(`Google: ${response.error}`);
            return;
          }
          setBusy(true);
          try {
            const result = await api("/google/connect", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ code: response.code }),
            });
            setDrive(result);
            onChange?.();
          } catch (e) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        },
        error_callback: (err) => setError(err.message || "Google sign-in was closed"),
      });
      client.requestCode();
    } catch (e) {
      setError(e.message);
    }
  };

  const disconnect = async () => {
    setError(null);
    setBusy(true);
    try {
      setDrive(await api("/google/disconnect", { method: "POST" }));
      onChange?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!isAuthenticated) return null;

  return (
    <section className="drive-connect">
      {drive === null && !error && <p className="hint">Checking Google Drive…</p>}
      {drive?.connected && (
        <>
          <p className="connected">
            <span className="ok">✓ Connected</span>
            {drive.google_email && <span>as {drive.google_email}</span>}
            <button onClick={disconnect} disabled={busy}>
              Disconnect
            </button>
          </p>
          <p className="hint">Parts are saved in the “Band PDF Manager” folder in this Drive.</p>
        </>
      )}
      {drive && !drive.connected && (
        <>
          <p className="hint">
            Connect the Google Drive the parts should go to. The app can only see the files it creates there, and any you choose to add.
          </p>
          <button className="primary" onClick={connect} disabled={busy}>
            {busy ? "Connecting…" : "Connect Google Drive"}
          </button>
        </>
      )}
      {error && <p role="alert">❌ {error}</p>}
    </section>
  );
};

export default ConnectDriveButton;
