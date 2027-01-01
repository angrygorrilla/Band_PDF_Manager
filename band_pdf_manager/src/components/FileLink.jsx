import { useState } from "react";
import { useApi } from "../useApi";

// Opens one of a score's PDFs. For the person whose Drive it is in, that is a link to it there. Anyone else has no
// access to that Drive, so the app fetches the file and shows it in a new tab.
const FileLink = ({ jobId, file, children }) => {
  const api = useApi();
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState(null);
  if (file.url) return <a href={file.url} target="_blank" rel="noreferrer" title={file.name}>{children}</a>;

  const open = async () => {
    // opened before waiting for the file, or the browser would take it for a pop-up
    const tab = window.open("", "_blank");
    setOpening(true);
    setError(null);
    try {
      const url = URL.createObjectURL(await api.blob(`/scores/${jobId}/files/${file.id}`));
      if (tab) tab.location = url;
      else window.location.assign(url);
      setTimeout(() => URL.revokeObjectURL(url), 60_000); // the tab has it by then
    } catch (err) {
      tab?.close();
      setError(err.message);
    } finally {
      setOpening(false);
    }
  };
  return (
    <>
      <button type="button" className="link" title={file.name} disabled={opening} onClick={open}>{children}</button>
      {opening && <span className="hint"> opening…</span>}
      {error && <span role="alert"> {error}</span>}
    </>
  );
};

export default FileLink;
