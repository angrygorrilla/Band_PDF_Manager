import { useCallback, useEffect, useState } from 'react';
import { useAuth0 } from '@auth0/auth0-react';
import './App.css';
import { useApi } from './useApi';

import Header from './components/Header';
import HowItWorks from './components/HowItWorks';
import SingleFileUploader from './components/SingleFileUploader';
import FileList from './components/FileList';
import ConnectDriveButton from './components/ConnectDriveButton';
import ReviewSplit from './components/ReviewSplit';

// The page before logging in: what the app does, and how.
const Welcome = () => {
  const { loginWithRedirect } = useAuth0();
  return (
    <>
      <section className="hero">
        <h1>Split a band score into parts, straight into Google Drive</h1>
        <p className="lead">
          Upload one scanned PDF with every part in it. Band PDF Manager reads the part names on the pages,
          lets you check where each part starts and ends, and saves one PDF per instrument to your Google Drive.
        </p>
        <button className="primary large" onClick={() => loginWithRedirect()}>Log in to get started</button>
      </section>
      <HowItWorks />
    </>
  );
};

// Asks the API once whether this login may use the app (the hosted app has an allow list).
// Returns "checking", "allowed", or the reason it was refused.
const REFUSED = ["not_allowed", "email_not_verified"];
function useAccess(isAuthenticated) {
  const api = useApi();
  const [access, setAccess] = useState({ state: "checking" });
  useEffect(() => {
    if (!isAuthenticated) return undefined;
    let current = true;
    api.json("/me")
      .then(() => current && setAccess({ state: "allowed" }))
      .catch((e) => {
        if (!current) return;
        // anything but a refusal (the API asleep, a network blip) is left to the tools to report
        setAccess(e.status === 403 && REFUSED.includes(e.code)
          ? { state: "refused", code: e.code, message: e.message }
          : { state: "allowed" });
      });
    return () => { current = false; };
  }, [api, isAuthenticated]);
  return access;
}

const NotAllowed = ({ code, message }) => {
  const { user, logout } = useAuth0();
  return (
    <section className="card refused" aria-labelledby="refused-title">
      <h2 id="refused-title">{code === "email_not_verified" ? "Verify your email address" : "This app is invite-only for now"}</h2>
      <p>{message}</p>
      {code === "not_allowed" && (
        <p className="hint">
          You're logged in as {user?.email ?? "this account"}. If you were invited with another address, log out and
          log in with that one, or <a href="https://github.com/angrygorrilla/Band_PDF_Manager/issues">ask for access</a>.
        </p>
      )}
      <button onClick={() => logout({ logoutParams: { returnTo: window.location.origin } })}>Log out</button>
    </section>
  );
};

// The tools once logged in: connect Drive, upload a score, then the scores waiting and saved.
const Home = ({ job, setJob, setReviewJobId, filesVersion, refreshFiles }) => (
  <>
    <div className="tools">
      <section className="card" aria-labelledby="drive-step">
        <h2 id="drive-step"><span className="step-number">1</span> Google Drive</h2>
        <ConnectDriveButton onChange={refreshFiles} />
      </section>
      <section className="card" aria-labelledby="upload-step">
        <h2 id="upload-step"><span className="step-number">2</span> Upload a full score</h2>
        <SingleFileUploader job={job} onJobChange={setJob} onReview={setReviewJobId} onJobDone={refreshFiles} />
      </section>
    </div>
    <FileList refreshKey={filesVersion} onReview={setReviewJobId} />
    <details className="help">
      <summary>How it works, and what it puts in your Drive</summary>
      <HowItWorks />
    </details>
  </>
);

function App() {
  const { isAuthenticated, isLoading } = useAuth0();
  const access = useAccess(isAuthenticated);
  // bumped whenever the files in Drive or the list of jobs may have changed, so the list reloads
  const [filesVersion, setFilesVersion] = useState(0);
  const refreshFiles = useCallback(() => setFilesVersion((v) => v + 1), []);
  // the job the uploader is following: the latest upload, or the last one the librarian saved
  const [job, setJob] = useState(null);
  // the job whose split is being checked, or null
  const [reviewJobId, setReviewJobId] = useState(null);

  const closeReview = useCallback(() => {
    setReviewJobId(null);
    refreshFiles();
  }, [refreshFiles]);
  const reviewDone = useCallback((updated) => {
    setJob(updated);
    closeReview();
  }, [closeReview]);

  let content;
  if (isLoading) {
    content = <p className="hint">Loading…</p>;
  } else if (!isAuthenticated) {
    content = <Welcome />;
  } else if (access.state === "checking") {
    content = <p className="hint">Loading…</p>;
  } else if (access.state === "refused") {
    content = <NotAllowed code={access.code} message={access.message} />;
  } else if (reviewJobId) {
    content = (
      <ReviewSplit
        key={reviewJobId}
        jobId={reviewJobId}
        onClose={closeReview}
        onSaved={reviewDone}
        onCancelled={reviewDone}
      />
    );
  } else {
    content = (
      <Home job={job} setJob={setJob} setReviewJobId={setReviewJobId}
            filesVersion={filesVersion} refreshFiles={refreshFiles} />
    );
  }

  return (
    <>
      <Header />
      <main>{content}</main>
      <footer className="app-footer">
        <a href="/roadmap.html">What's next</a>
        <span aria-hidden="true">·</span>
        <a href="/privacy.html">Privacy policy</a>
        <span aria-hidden="true">·</span>
        <a href="https://github.com/angrygorrilla/Band_PDF_Manager/issues" target="_blank" rel="noreferrer">
          Report a problem
        </a>
      </footer>
    </>
  );
}

export default App;
