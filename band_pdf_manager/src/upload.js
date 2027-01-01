import { reportError } from "./errorReports";

// Sends a file with an HTTP PUT and reports how far it has got, from 0 to 1 (fetch can't report upload
// progress). Used to send a score straight to where the API asked for it: a signed Cloud Storage URL, or
// the API itself (plan step G3).
export function putFile(url, file, headers = {}, onProgress) {
  return new Promise((resolve, reject) => {
    // never with the url: a signed one lets whoever has it send a file
    const fail = (message, status) => {
      const error = new Error(message);
      reportError({ kind: "upload", message, status }, error);
      reject(error);
    };
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded / e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else fail(`the file was not accepted (HTTP ${xhr.status})`, xhr.status);
    };
    xhr.onerror = () => fail("the connection was lost while sending the file");
    xhr.send(file);
  });
}
