import React, { useCallback, useEffect, useState } from "react"
import { useAuth0 } from "@auth0/auth0-react";
import { API_BASE, AUTH0_TOKEN_PARAMS } from "../config";

const POLL_MS = 3000
const FINISHED = ["done", "error"]

// onJobDone is called when an upload has finished and its parts are in Drive
const SingleFileUploader = ({ onJobDone }) => {
  const [file, setFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState(null)
  const [job, setJob] = useState(null) // the latest upload's job, as returned by the API
  const { getAccessTokenSilently } = useAuth0();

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

  // check the job every few seconds until it is done or has failed
  const jobId = job?.id
  const jobFinished = job ? FINISHED.includes(job.status) : true
  useEffect(() => {
    if (!jobId || jobFinished) return
    let stopped = false
    const timer = setInterval(async () => {
      try {
        const latest = await api(`/jobs/${jobId}`)
        if (stopped) return
        setJob(latest)
        if (latest.status === "done") onJobDone?.()
      } catch (error) {
        console.error("Could not check the job", error)
      }
    }, POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [api, jobId, jobFinished, onJobDone])

  const handleFileChange = e => {
    if (e.target.files) {
      setUploadError(null)
      setFile(e.target.files[0])
    }
  }

  const handleUpload = async () => {
    if (!file) return
    setUploading(true)
    setUploadError(null)
    setJob(null)
    try {
      const formData = new FormData()
      formData.append("file", file)
      setJob(await api("/", { method: "POST", body: formData }))
    } catch (error) {
      console.error(error)
      setUploadError(error.message)
    } finally {
      setUploading(false)
    }
  }

  return (
    <>
      <div className="input-group">
        <input id="file" type="file" accept="application/pdf,.pdf" onChange={handleFileChange} />
      </div>
      {file && (
        <section>
          File details:
          <ul>
            <li>Name: {file.name}</li>
            <li>Type: {file.type}</li>
            <li>Size: {file.size} bytes</li>
          </ul>
        </section>
      )}

      {file && (
        <button onClick={handleUpload} className="submit" disabled={uploading || !jobFinished}>
          Upload a file
        </button>
      )}

      {uploading && <p>⏳ Uploading selected file...</p>}
      {uploadError && <p role="alert">❌ Upload failed: {uploadError}</p>}
      {job && <JobStatus job={job} />}
    </>
  )
}

const JobStatus = ({ job }) => {
  switch (job.status) {
    case "queued":
      return <p>⏳ {job.filename}: waiting to be split…</p>
    case "processing":
      return <p>⏳ {job.filename}: reading pages and splitting into parts… (this can take a few minutes)</p>
    case "uploading":
      return <p>⏳ {job.filename}: uploading {job.parts_count} parts to Google Drive…</p>
    case "done":
      return (
        <p>
          ✅ {job.filename}: {job.parts_count} parts saved.{" "}
          <a href={job.drive_folder_url} target="_blank" rel="noreferrer">Open in Google Drive</a>
        </p>
      )
    case "error":
      return <p role="alert">❌ {job.filename}: {job.error}</p>
    default:
      return null
  }
}

export default SingleFileUploader
