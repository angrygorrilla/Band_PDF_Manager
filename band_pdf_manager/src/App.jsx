import { Fragment, useCallback, useEffect, useState } from 'react';
import './App.css';
import { SETTLED } from './jobStatus';

import { BandContext, lastBand, may, useBand } from './band';
import Band from './components/Band';
import BandBar, { NewBand } from './components/BandBar';
import Concerts from './components/Concerts';
import DeletedBands from './components/DeletedBands';
import Header from './components/Header';
import HowItWorks from './components/HowItWorks';
import SingleFileUploader from './components/SingleFileUploader';
import FileList from './components/FileList';
import ConnectDriveButton from './components/ConnectDriveButton';
import MyParts from './components/MyParts';
import ReviewSplit from './components/ReviewSplit';
import ReviewZip from './components/ReviewZip';
import ReportProblem from './components/ReportProblem';
import Triage from './components/Triage';
import { ENVIRONMENT } from './config';
import Users from './components/Users';
import { recordActions } from './actionLog';
import { useApi } from './useApi';
import { useAuth } from './useAuth';

// A login that failed: usually the API turning away someone who isn't on its list (the Users page).
const LoginRefused = ({ error }) => (
  <section className="card refused" role="alert" aria-labelledby="refused-title">
    <h2 id="refused-title">
      {error.code === "not_invited" ? "Band PDF Manager is invite-only for now" : "You couldn't be logged in"}
    </h2>
    <p>{error.message}</p>
    {error.code === "not_invited" && (
      <p className="hint">
        If you were invited with another Google account, log in with that one, or{" "}
        <a href="https://github.com/angrygorrilla/Band_PDF_Manager/issues">ask for access</a>.
      </p>
    )}
  </section>
);

// The page before logging in: what the app does, and how.
const Welcome = () => {
  const { login, error } = useAuth();
  return (
    <>
      {error && <LoginRefused error={error} />}
      <section className="hero">
        <h1>Split a band score into parts, straight into Google Drive</h1>
        <p className="lead">
          Upload one scanned PDF with every part in it. Band PDF Manager reads the part names on the pages,
          lets you check where each part starts and ends, and saves one PDF per instrument to your Google Drive.
        </p>
        <button className="primary large" onClick={login}>Log in with Google to get started</button>
      </section>
      <HowItWorks />
    </>
  );
};

// The app once logged in: for a member, the parts they play. Librarians and admins have the band's scores too, and
// admins its concerts and members.
const Home = ({ onRenamed, onDeleted, ...props }) => {
  const band = useBand();
  const tabs = [may(band, "manage_scores") && ["scores", "Scores"], ["mine", "My parts"], may(band, "manage_concerts") && ["concerts", "Concerts"],
    may(band, "manage_members") && ["band", "Band"]].filter(Boolean);
  const [tab, setTab] = useState(tabs[0][0]);
  return (
    <>
      {tabs.length > 1 && (
        <nav className="tabs" aria-label="Main">
          {tabs.map(([id, label]) => (
            <button key={id} type="button" aria-current={tab === id ? "page" : undefined} onClick={() => setTab(id)}>
              {label}
            </button>
          ))}
        </nav>
      )}
      {tab === "scores" && <Scores {...props} />}
      {tab === "mine" && <MyParts />}
      {tab === "concerts" && <Concerts />}
      {tab === "band" && <Band onRenamed={onRenamed} onDeleted={onDeleted} />}
    </>
  );
};

// The Scores tab: connect Drive, upload a score, then the scores waiting and saved.
const Scores = ({ job, setJob, openReview, filesVersion, refreshFiles }) => {
  const band = useBand();
  const [added, setAdded] = useState(null); // a score just saved from a zipped folder
  const jobDone = (done) => {
    refreshFiles();
    if (done.kind === "zip") setAdded({ job_id: done.id, title: done.title });
  };
  return (
  <>
    <div className="tools">
      <section className="card" aria-labelledby="drive-step">
        <h2 id="drive-step"><span className="step-number">1</span> Google Drive</h2>
        {band.drive.yours ? <ConnectDriveButton onChange={refreshFiles} /> : (
          <p className="hint">
            This band&apos;s scores are saved in {band.drive.email}&apos;s Drive. You don&apos;t need to connect your own.
          </p>
        )}
      </section>
      <section className="card" aria-labelledby="upload-step">
        <h2 id="upload-step"><span className="step-number">2</span> Upload a score</h2>
        <SingleFileUploader job={job} onJobChange={setJob} onReview={openReview} onJobDone={jobDone} />
      </section>
    </div>
    <FileList refreshKey={filesVersion} onReview={openReview} onReopened={setJob}
              busy={!!job && !SETTLED.includes(job.status)} added={added} onAddedDone={() => setAdded(null)} />
    <details className="help">
      <summary>How it works, and what it puts in your Drive</summary>
      <HowItWorks />
    </details>
  </>
  );
};

// What the logged-in user's role in the app lets them do, and the bands they are in (null until they are known).
// The API checks it all again; this only shows the way in.
const useAccess = () => {
  const { isAuthenticated } = useAuth();
  const api = useApi();
  const [permissions, setPermissions] = useState([]);
  const [bands, setBands] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!isAuthenticated) return;
    api.json("/me").then((me) => setPermissions(me.permissions ?? []),
      (e) => console.error("Could not check what this account may do", e));
    api.json("/bands").then(setBands, (e) => setError(e.message));
  }, [api, isAuthenticated]);
  return { permissions, bands, setBands, error };
};

// The admins' pages: what each is called, and the permission it needs (the names are auth.py's)
const ADMIN_PAGES = [
  { title: "Users", permission: "manage_users", Page: Users },
  { title: "Bug reports", permission: "triage_reports", Page: Triage },
];

// what the banner calls the sites that aren't live
const SITE_NAMES = { dev: "Development site", test: "Test site" };

function Session() {
  const { isAuthenticated, isLoading } = useAuth();
  const { permissions, bands, setBands, error } = useAccess();
  const [bandId, setBandId] = useState(lastBand);
  // the one that was open last, or else one of their own
  const band = bands?.find((b) => b.id === bandId) ?? bands?.find((b) => b.drive.yours) ?? bands?.[0];
  const adminPages = isAuthenticated ? ADMIN_PAGES.filter((p) => permissions.includes(p.permission)) : [];
  // the buttons pressed lately, to go with a bug report
  useEffect(recordActions, []);
  // bumped whenever the files in Drive or the list of jobs may have changed, so the list reloads
  const [filesVersion, setFilesVersion] = useState(0);
  const refreshFiles = useCallback(() => setFilesVersion((v) => v + 1), []);
  // the job the uploader is following: the latest upload, or the last one the librarian saved
  const [job, setJob] = useState(null);
  // the job whose parts are being checked, {id, kind}, or null
  const [review, setReview] = useState(null);
  const reviewJobId = review?.id ?? null;
  const openReview = useCallback((id, kind) => setReview({ id, kind }), []);
  // the title of the admin page that is open, or null
  const [adminTitle, setAdminTitle] = useState(null);
  const closeAdminPage = useCallback(() => setAdminTitle(null), []);
  const adminPage = adminPages.find((p) => p.title === adminTitle);

  const openBand = (id) => {
    setBandId(id);
    setJob(null); // it is in the other band
  };
  const bandCreated = (made) => {
    setBands((prev) => [...prev, made].sort((a, b) => a.name.localeCompare(b.name)));
    openBand(made.id);
  };
  const bandRenamed = (renamed) => setBands((prev) => prev.map((b) => (b.id === renamed.id ? renamed : b)));

  const bandDeleted = (id) => {
    setBands((prev) => prev.filter((b) => b.id !== id));
    setJob(null);
  };

  const closeReview = useCallback(() => {
    setReview(null);
    refreshFiles();
  }, [refreshFiles]);
  const reviewDone = useCallback((updated) => {
    setJob(updated);
    closeReview();
  }, [closeReview]);

  let content;
  let screen = "Home";
  if (isLoading) {
    content = <p className="hint">Loading…</p>;
  } else if (!isAuthenticated) {
    content = <Welcome />;
  } else if (adminPage && !reviewJobId) {
    screen = adminPage.title;
    content = <adminPage.Page onClose={closeAdminPage} />;
  } else if (!band) {
    content = error ? <p role="alert">{error}</p> : bands ? (
      <section className="card">
        <h2>You aren&apos;t in a band any more</h2>
        <DeletedBands onRestored={bandCreated} />
        <p>Ask your band&apos;s admin to add you, with the address you log in with{permissions.includes("use_app") && ", or start a band of your own"}.</p>
        {permissions.includes("use_app") && <NewBand onCreated={bandCreated} />}
      </section>
    ) : <p className="hint">Loading…</p>;
  } else if (reviewJobId) {
    screen = "Check the parts";
    const Review = review.kind === "zip" ? ReviewZip : ReviewSplit;
    content = (
      <Review
        key={reviewJobId}
        jobId={reviewJobId}
        onClose={closeReview}
        onSaved={reviewDone}
        onCancelled={reviewDone}
      />
    );
  } else {
    content = (
      <>
        <BandBar bands={bands} band={band} canCreate={permissions.includes("use_app")} onChoose={openBand}
                 onCreated={bandCreated} />
        <DeletedBands key={bands.length} onRestored={bandCreated} />
        <Home key={band.id} job={job} setJob={setJob} openReview={openReview} filesVersion={filesVersion}
              refreshFiles={refreshFiles} onRenamed={bandRenamed} onDeleted={bandDeleted} />
      </>
    );
  }

  return (
    <>
      {SITE_NAMES[ENVIRONMENT] && (
        <p className="site-banner" role="note">
          <strong>{SITE_NAMES[ENVIRONMENT]}.</strong> Scores and users here are separate from the live app, but Google Drive and
          the emails it sends are real.
        </p>
      )}
      <Header />
      <main>{band ? <BandContext.Provider value={band}>{content}</BandContext.Provider> : content}</main>
      <footer className="app-footer">
        <a href="/roadmap.html">What's next</a>
        <span aria-hidden="true">·</span>
        <a href="/privacy.html">Privacy policy</a>
        {/* once logged in, the tab at the edge of the window sends a report from here instead */}
        {!isAuthenticated && (
          <>
            <span aria-hidden="true">·</span>
            <a href="https://github.com/angrygorrilla/Band_PDF_Manager/issues" target="_blank" rel="noreferrer">
              Report a problem
            </a>
          </>
        )}
        {/* not while checking a score: leaving that screen could lose changes */}
        {!reviewJobId && adminPages.filter((p) => p !== adminPage).map(({ title }) => (
          <Fragment key={title}>
            <span aria-hidden="true">·</span>
            <button type="button" className="footer-link" onClick={() => setAdminTitle(title)}>{title}</button>
          </Fragment>
        ))}
      </footer>
      {isAuthenticated && <ReportProblem screen={screen} jobId={reviewJobId ?? job?.id ?? null} />}
    </>
  );
}

// Logging in and out doesn't reload the page, so each person starts afresh: nobody is left following the score,
// or looking at the screen, of whoever used this browser before them.
const App = () => {
  const { user } = useAuth();
  return <Session key={user?.id ?? "logged out"} />;
};

export default App;
