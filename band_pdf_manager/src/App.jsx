import { useCallback, useState } from 'react';
import './App.css';

import SingleFileUploader from './components/SingleFileUploader';
import FileList from './components/FileList';
import LoginButton from './components/LoginButton';
import LogoutButton from './components/Logout_Button';
import Profile from './components/Profile';
import ConnectDriveButton from './components/ConnectDriveButton';
import ReviewSplit from './components/ReviewSplit';

function App() {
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

  if (reviewJobId) {
    return (
      <ReviewSplit
        key={reviewJobId}
        jobId={reviewJobId}
        onClose={closeReview}
        onSaved={reviewDone}
        onCancelled={reviewDone}
      />
    );
  }

  return (
    <>
      <Profile/>
      <h1>Band PDF Scanner</h1>
      <LoginButton/>
      <LogoutButton/>
      <ConnectDriveButton onChange={refreshFiles}/>
      <SingleFileUploader job={job} onJobChange={setJob} onReview={setReviewJobId} onJobDone={refreshFiles}/>
      <FileList refreshKey={filesVersion} onReview={setReviewJobId}/>
    </>
  );
}

export default App;
