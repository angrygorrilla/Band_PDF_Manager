// Tells the API about errors only the browser sees, so they show up in its logs (src/endpoints/client_errors.py):
// uncaught errors, calls to the API that failed, and scores that could not be sent to storage. The API cleans what it
// is sent, and doesn't log who sent it.
//
// It uses fetch itself rather than useApi, and says nothing when it fails, so a report can't cause another report.
import { API_BASE } from "./config";

const MAX_REPORTS = 10; // while the page is open. An error that keeps happening is sent once
const MAX_TEXT = 1000;

let getToken = null; // null until startErrorReports
let sent = new Set();
const seen = new WeakSet(); // errors reported already, which may also turn up as uncaught

const text = (value) => (typeof value === "string" ? value.slice(0, MAX_TEXT) : undefined);

// the first place in the site's own code that a stack names: "https://site/assets/index-ab12.js:1:234"
const sourceOf = (error) => String(error?.stack ?? "").match(/https?:\/\/[^\s)]+:\d+:\d+/)?.[0];

// report: {kind: "error" | "api" | "upload", message, source, method, path, status, code}. error is what was thrown
export async function reportError(report, error) {
  if (!getToken || (error && typeof error === "object" && seen.has(error))) return;
  if (error && typeof error === "object") seen.add(error);
  const path = text(report.path)?.split("?")[0];
  const body = JSON.stringify({ ...report, path, message: text(report.message), source: text(report.source) });
  if (sent.size >= MAX_REPORTS || sent.has(body)) return;
  sent.add(body);
  try {
    const token = await getToken(); // fails when nobody is logged in: the API would refuse the report
    await fetch(`${API_BASE}/client-errors`, {
      method: "POST", body, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    });
  } catch {
    // nothing to be done
  }
}

// A call to the API that failed. status is null when there was no answer. An answer with a code of the API's own, such
// as "no_name", is the API working as it should
export function reportApiFailure(error, { method = "GET", path, status = null, code }) {
  if (error?.name === "AbortError" || (status !== null && status < 500 && code)) return;
  reportError({ kind: "api", method, path, status: status ?? 0, code, ...(status === null && { message: error?.message }) }, error);
}

function onError(event) {
  const { error, message, filename, lineno, colno } = event;
  // browser extensions' errors land here too. Those from other sites say only "Script error."
  if (!filename?.startsWith(window.location.origin)) return;
  reportError({ kind: "error", message, source: `${filename}:${lineno}:${colno}` }, error);
}

function onRejection({ reason }) {
  const source = sourceOf(reason);
  if (source && !source.startsWith(window.location.origin)) return;
  reportError({ kind: "error", message: reason?.message ?? String(reason), source }, reason);
}

// Start reporting, with getToken for the login token; returns a function that stops
export function startErrorReports(tokenGetter) {
  getToken = tokenGetter;
  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onRejection);
  return () => {
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onRejection);
    getToken = null;
    sent = new Set();
  };
}
