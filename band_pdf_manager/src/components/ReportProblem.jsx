import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { recentActions } from "../actionLog";
import { takeScreenshot } from "../screenshot";
import { useApi } from "../useApi";
import "./ReportProblem.css";

const MAX_ABOUT = 4000; // as in reports.py
const MAX_SCREENSHOT_MB = 5;

const formatTime = (iso) => new Date(iso).toLocaleTimeString(undefined, { timeStyle: "medium" });

// The tab at the edge of the window, and the box it opens. Opening it takes the screenshot, the time and the
// buttons pressed so far, all from the moment of the press.
// screen is what the user is looking at, and jobId the score it is about, if any.
const ReportProblem = ({ screen, jobId }) => {
  const [report, setReport] = useState(null); // what was captured when the box was opened
  const open = () => setReport({
    reportedAt: new Date().toISOString(),
    actions: recentActions(),
    screen,
    jobId,
    windowSize: `${window.innerWidth} × ${window.innerHeight}`,
    screenshot: takeScreenshot(),
  });
  const close = useCallback(() => setReport(null), []);

  return (
    <>
      <button type="button" className="report-tab" data-report-ui onClick={open} disabled={report !== null}>
        Report a problem
      </button>
      {report && createPortal(<ReportBox report={report} onClose={close} />, document.body)}
    </>
  );
};

function ReportBox({ report, onClose }) {
  const api = useApi();
  const [about, setAbout] = useState("");
  // the picture to send: "taking" | "ready" (blob, url) | "failed" | "none"
  const [picture, setPicture] = useState({ state: "taking" });
  const [pictureError, setPictureError] = useState(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [sent, setSent] = useState(false);
  const box = useRef(null);

  useEffect(() => {
    let stopped = false;
    // a picture the user has chosen or removed meanwhile stays as they left it
    const finish = (next) => !stopped && setPicture((now) => (now.state === "taking" ? next : now));
    report.screenshot.then(
      (blob) => finish({ state: "ready", blob }),
      (e) => {
        console.error("Could not take a screenshot", e);
        finish({ state: "failed" });
      },
    );
    return () => {
      stopped = true;
    };
  }, [report]);

  // the page behind can't be used meanwhile; the focus goes back to where it was afterwards
  useEffect(() => {
    const opener = document.activeElement;
    const app = document.getElementById("root");
    if (app) app.inert = true;
    return () => {
      if (app) app.inert = false;
      opener?.focus?.({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    if (sent) box.current.focus();
  }, [sent]);

  const close = () => {
    if (sending) return;
    if (!sent && about.trim() && !window.confirm("Close without sending your report?")) return;
    onClose();
  };

  const choosePicture = (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!["image/png", "image/jpeg"].includes(file.type)) setPictureError("Choose a PNG or JPEG picture.");
    else if (file.size > MAX_SCREENSHOT_MB * 1024 * 1024) {
      setPictureError(`Choose a picture smaller than ${MAX_SCREENSHOT_MB} MB.`);
    } else {
      setPictureError(null);
      setPicture({ state: "ready", blob: file });
    }
  };

  const send = async (e) => {
    e.preventDefault();
    if (!about.trim()) {
      setError("Say what went wrong.");
      return;
    }
    setSending(true);
    setError(null);
    const form = new FormData();
    form.append("report", JSON.stringify({
      about, reported_at: report.reportedAt, actions: report.actions, screen: report.screen, job_id: report.jobId,
      window_size: report.windowSize,
    }));
    if (picture.state === "ready") form.append("screenshot", picture.blob, "screenshot");
    try {
      await api.json("/reports", { method: "POST", body: form });
      setSent(true);
    } catch (e) {
      console.error("Could not send the report", e);
      setError(`Your report wasn't sent: ${e.message}`);
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="report-backdrop" data-report-ui>
      <div
        className="report-box"
        role="dialog"
        aria-modal="true"
        aria-labelledby="report-title"
        tabIndex={-1}
        ref={box}
        onKeyDown={(e) => e.key === "Escape" && close()}
      >
        {sent ? (
          <>
            <h2 id="report-title">Thanks, your report was sent</h2>
            <p>It’s in the list of problems to look at.</p>
            <div className="report-buttons">
              <button type="button" className="primary" onClick={close}>Close</button>
            </div>
          </>
        ) : (
          <form onSubmit={send}>
            <h2 id="report-title">Report a problem</h2>
            <label htmlFor="report-about">What went wrong?</label>
            <textarea
              id="report-about"
              value={about}
              onChange={(e) => setAbout(e.target.value)}
              placeholder="What were you trying to do, and what happened instead?"
              rows={4}
              maxLength={MAX_ABOUT}
              autoFocus
            />

            <h3>Screenshot</h3>
            <Picture picture={picture} />
            <div className="report-buttons">
              <label className="report-choose">
                <input type="file" accept="image/png,image/jpeg" onChange={choosePicture} />
                {picture.state === "ready" ? "Use another picture" : "Add a picture"}
              </label>
              {(picture.state === "ready" || picture.state === "taking") && (
                <button type="button" onClick={() => setPicture({ state: "none" })}>Remove</button>
              )}
            </div>
            {pictureError && <p role="alert">{pictureError}</p>}

            <details>
              <summary>Also sent with your report</summary>
              <ul>
                <li>Time: {new Date(report.reportedAt).toLocaleString()}</li>
                <li>Screen: {report.screen}</li>
                <li>Your email address, browser and window size ({report.windowSize})</li>
                <li>
                  {report.actions.length ? "The last buttons you pressed:" : "Buttons you pressed: none yet"}
                  {report.actions.length > 0 && (
                    <ol>
                      {report.actions.map((a, i) => <li key={i}>{formatTime(a.at)} · {a.label}</li>)}
                    </ol>
                  )}
                </li>
              </ul>
            </details>

            {error && <p role="alert">{error}</p>}
            <div className="report-buttons end">
              <button type="button" onClick={close} disabled={sending}>Cancel</button>
              <button type="submit" className="primary" disabled={sending || picture.state === "taking"}>
                {sending ? "Sending…" : "Send report"}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

function Picture({ picture }) {
  const [url, setUrl] = useState(null);
  const { blob } = picture;
  useEffect(() => {
    if (!blob) return undefined;
    const made = URL.createObjectURL(blob);
    setUrl(made);
    return () => {
      setUrl(null);
      URL.revokeObjectURL(made);
    };
  }, [blob]);

  switch (picture.state) {
    case "taking":
      return <p className="hint">Taking a screenshot…</p>;
    case "failed":
      return <p className="hint">The screenshot couldn’t be taken. You can add a picture of your own.</p>;
    case "none":
      return <p className="hint">No picture will be sent.</p>;
    default:
      return url && <img className="report-picture" src={url} alt="The picture that will be sent" />;
  }
}

export default ReportProblem;
