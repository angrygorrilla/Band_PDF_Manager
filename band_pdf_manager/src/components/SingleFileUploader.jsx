import React, { useState } from "react"
import { useAuth0 } from "@auth0/auth0-react";
import { API_BASE, AUTH0_TOKEN_PARAMS } from "../config";

const SingleFileUploader = () => {
  const [file, setFile] = useState(null)
  const [status, setStatus] = useState("initial")
  const { getAccessTokenSilently } = useAuth0();
  const handleFileChange = e => {
    if (e.target.files) {
      setStatus("initial")
      setFile(e.target.files[0])
    }
  }

  const handleUpload = async () => {
    if (file) {
      setStatus("uploading")

      try {
        const accessToken = await getAccessTokenSilently(AUTH0_TOKEN_PARAMS);
        const formData = new FormData()
        formData.append("file", file)

        const result = await fetch(`${API_BASE}/`, {
          method: "POST",
          body: formData,
          headers: {
            Authorization: `Bearer ${accessToken}`,
          },
        })
        const data = await result.json().catch(() => ({}))
        if (!result.ok) {
          throw new Error(data.description || `Upload failed (${result.status})`)
        }
        setStatus("success")
      } catch (error) {
        console.error(error)
        setStatus("fail")
      }
    }
  }

  return (
    <>
      <div className="input-group">
        <input id="file" type="file" onChange={handleFileChange} />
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
        <button onClick={handleUpload} className="submit">
          Upload a file
        </button>
      )}

      <Result status={status} />
    </>
  )
}

const Result = ({ status }) => {
  if (status === "success") {
    return <p>✅ File uploaded. It is being split now; use Get List(auth) in a few minutes.</p>
  } else if (status === "fail") {
    return <p>❌ File upload failed!</p>
  } else if (status === "uploading") {
    return <p>⏳ Uploading selected file...</p>
  } else {
    return null
  }
}

export default SingleFileUploader
