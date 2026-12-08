import { useEffect, useRef, useState } from "react"
import { API_BASE } from "../config";
import { putFile } from "../upload";
import { useApi } from "../useApi";

const POLL_MS = 3000
// statuses where the worker has nothing more to do until the librarian acts (or ever)
const SETTLED = ["review", "done", "error", "cancelled", "expired"]

// Uploads a score and follows its job. The job lives in the parent, so it can also follow a job
// the librarian has just saved from the review screen.
// onReview(jobId) opens the review screen; it is called once when a followed job finishes reading.
// onJobDone is called when a job's parts are in Drive.
const SingleFileUploader = ({ job, onJobChange, onReview, onJobDone }) => {
  const [file, setFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState(0)
  const [uploadError, setUploadError] = useState(null)
  const api = useApi()

  // keep the callbacks in a ref so a parent re-render doesn't restart the polling
  const callbacks = useRef({ onJobChange, onReview, onJobDone })
  useEffect(() => {
    callbacks.current = { onJobChange, onReview, onJobDone }
  })

  // check the job every few seconds until the worker is finished with it
  const jobId = job?.id
  const jobSettled = job ? SETTLED.includes(job.status) : true
  useEffect(() => {
    if (!jobId || jobSettled) return
    let stopped = false
    const timer = setInterval(async () => {
      try {
        const latest = await api.json(`/jobs/${jobId}`)
        if (stopped) return
        const { onJobChange, onReview, onJobDone } = callbacks.current
        onJobChange(latest)
        if (latest.status === "review") onReview?.(latest.id)
        if (latest.status === "done") onJobDone?.()
      } catch (error) {
        console.error("Could not check the job", error)
      }
    }, POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [api, jobId, jobSettled])

  const handleFileChange = e => {
    if (e.target.files) {
      setUploadError(null)
      setFile(e.target.files[0])
    }
  }

  // three steps (plan step G3): start the job, send the PDF where the API says (a Cloud Storage URL,
  // or the API itself), then tell the API it has arrived so it is read
  const handleUpload = async () => {
    if (!file) return
    setUploading(true)
    setProgress(0)
    setUploadError(null)
    onJobChange(null)
    try {
      const { job: started, upload } = await api.json("/jobs", {
        method: "POST", body: { filename: file.name, size: file.size },
      })
      onJobChange(started)
      const url = upload.api ? `${API_BASE}${upload.url}` : upload.url
      const headers = { ...upload.headers, ...(upload.api ? await api.authHeader() : {}) }
      await putFile(url, file, headers, setProgress)
      onJobChange(await api.json(`/jobs/${started.id}/uploaded`, { method: "POST" }))
    } catch (error) {
      console.error(error)
      onJobChange(null)
      setUploadError(error.message)
    } finally {
      setUploading(false)
    }
  }

  return (
    <>
      <p className="hint">One PDF with every part in it, up to 100 MB.</p>
      <div className="picker">
        <input id="file" type="file" accept="application/pdf,.pdf" onChange={handleFileChange}
               aria-label="Choose a PDF score" />
        {file && (
          <button onClick={handleUpload} className="submit" disabled={uploading || !jobSettled}>
            Upload score
          </button>
        )}
      </div>
      {file && <p className="chosen hint">{file.name} · {formatSize(file.size)}</p>}

      {uploading && (
        <>
          <p>⏳ Uploading selected file... {Math.round(progress * 100)}%</p>
          <progress className="progress" value={progress} max={1} />
        </>
      )}
      {uploadError && <p role="alert">❌ Upload failed: {uploadError}</p>}
      {job && <JobStatus job={job} onReview={onReview} />}
    </>
  )
}

const formatSize = (bytes) =>
  bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`

const JobStatus = ({ job, onReview }) => {
  switch (job.status) {
    case "awaiting_file":
      return null // the upload message above says how far it has got
    case "queued":
      return <p>⏳ {job.filename}: waiting to be read…</p>
    case "reading":
    case "processing":
      return <p>⏳ {job.filename}: reading the pages… (this can take a few minutes)</p>
    case "review":
      return (
        <p>
          📝 {job.filename}: pages read. Waiting for you to check the parts.{" "}
          <button onClick={() => onReview?.(job.id)}>Check parts</button>
        </p>
      )
    case "splitting":
      return <p>⏳ {job.filename}: splitting into {job.parts_count} parts…</p>
    case "uploading":
      return <p>⏳ {job.filename}: uploading {job.parts_count} parts to Google Drive…</p>
    case "done":
      return (
        <p>
          ✅ {job.filename}: {job.parts_count} parts saved.{" "}
          <a href={job.drive_folder_url} target="_blank" rel="noreferrer">Open in Google Drive</a>
        </p>
      )
    case "cancelled":
      return <p>{job.filename}: upload cancelled. Nothing was saved to Google Drive.</p>
    case "expired":
    case "error":
      return <p role="alert">❌ {job.filename}: {job.error}</p>
    default:
      return null
  }
}

export default SingleFileUploader
