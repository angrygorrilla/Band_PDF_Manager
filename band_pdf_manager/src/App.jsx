import { useCallback, useState } from 'react';
import './App.css';

import SingleFileUploader from './components/SingleFileUploader';
import FileList from './components/FileList';
import LoginButton from './components/LoginButton';
import LogoutButton from './components/Logout_Button';
import Profile from './components/Profile';
import ConnectDriveButton from './components/ConnectDriveButton';
function App() {
  // bumped whenever the files in Drive may have changed, so the list reloads
  const [filesVersion, setFilesVersion] = useState(0);
  const refreshFiles = useCallback(() => setFilesVersion((v) => v + 1), []);

  return (
    <>
      <Profile/>
      <h1>Band PDF Scanner</h1>
      <LoginButton/>
      <LogoutButton/>
      <ConnectDriveButton onChange={refreshFiles}/>
      <SingleFileUploader onJobDone={refreshFiles}/>
      <FileList refreshKey={filesVersion}/>
    </>
  );
}

export default App;
