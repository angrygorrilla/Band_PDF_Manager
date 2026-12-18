// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import SingleFileUploader from "./SingleFileUploader";
import { API_BASE } from "../config";

const api = { json: vi.fn(), blob: vi.fn(), authHeader: vi.fn() };
vi.mock("../useApi", () => ({ useApi: () => api }));
const putFile = vi.fn();
vi.mock("../upload", () => ({ putFile: (...args) => putFile(...args) }));

const STARTED = { id: "job1", filename: "Score.pdf", status: "awaiting_file" };
const QUEUED = { ...STARTED, status: "queued" };

function routes(upload) {
  api.json.mockImplementation(async (path, options = {}) => {
    if (path === "/jobs" && options.method === "POST") return { job: STARTED, upload };
    if (path === "/jobs/job1/uploaded" && options.method === "POST") return QUEUED;
    if (path === "/jobs/job1") return QUEUED;
    throw new Error(`unexpected call ${options.method ?? "GET"} ${path}`);
  });
}

const choose = (file) => fireEvent.change(document.getElementById("file"), { target: { files: [file] } });

// choosing the file is all it takes: there is no separate upload button
function renderAndUpload() {
  const onJobChange = vi.fn();
  render(<SingleFileUploader job={null} onJobChange={onJobChange} />);
  const file = new File(["%PDF-1.7"], "Score.pdf", { type: "application/pdf" });
  choose(file);
  expect(screen.getByText(/Score\.pdf · 1 KB/)).toBeTruthy();
  expect(screen.queryByRole("button")).toBeNull();
  return { onJobChange, file };
}

describe("SingleFileUploader", () => {
  beforeEach(() => {
    api.authHeader.mockResolvedValue({ Authorization: "Bearer tok" });
    putFile.mockResolvedValue();
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("sends the PDF to the API when it says so, with the login token", async () => {
    routes({ url: "/jobs/job1/file", method: "PUT", api: true, headers: { "Content-Type": "application/pdf" } });
    const { onJobChange, file } = renderAndUpload();
    await waitFor(() => expect(onJobChange).toHaveBeenLastCalledWith(QUEUED));
    expect(api.json).toHaveBeenCalledWith("/jobs", { method: "POST", body: { filename: "Score.pdf", size: 8 } });
    expect(putFile).toHaveBeenCalledWith(`${API_BASE}/jobs/job1/file`, file,
      { "Content-Type": "application/pdf", Authorization: "Bearer tok" }, expect.any(Function));
    expect(onJobChange).toHaveBeenCalledWith(STARTED);
  });

  it("sends the PDF to a signed Cloud Storage URL without the login token", async () => {
    const url = "https://storage.googleapis.com/bucket/work/job1/score.pdf?X-Goog-Signature=abc";
    routes({ url, method: "PUT", api: false, headers: { "Content-Type": "application/pdf" } });
    const { onJobChange, file } = renderAndUpload();
    await waitFor(() => expect(onJobChange).toHaveBeenLastCalledWith(QUEUED));
    expect(putFile).toHaveBeenCalledWith(url, file, { "Content-Type": "application/pdf" }, expect.any(Function));
    expect(api.authHeader).not.toHaveBeenCalled();
  });

  it("shows how far the upload has got", async () => {
    routes({ url: "/jobs/job1/file", method: "PUT", api: true, headers: {} });
    let finish;
    putFile.mockImplementation((url, file, headers, onProgress) => new Promise((resolve) => {
      onProgress(0.42);
      finish = resolve;
    }));
    renderAndUpload();
    expect(await screen.findByText(/Uploading selected file\.\.\. 42%/)).toBeTruthy();
    finish();
  });

  it("waits for one upload to finish before another file can be chosen", async () => {
    routes({ url: "/jobs/job1/file", method: "PUT", api: true, headers: {} });
    let finish;
    putFile.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    renderAndUpload();
    const picker = document.getElementById("file");
    await waitFor(() => expect(putFile).toHaveBeenCalled());
    expect(picker.disabled).toBe(true);
    finish();
    await waitFor(() => expect(picker.disabled).toBe(false));
  });

  it("keeps the picker shut while the job is being read", () => {
    render(<SingleFileUploader job={QUEUED} onJobChange={vi.fn()} />);
    expect(document.getElementById("file").disabled).toBe(true);
  });

  it("uploads the same file again when it is chosen again after a failure", async () => {
    routes({ url: "/jobs/job1/file", method: "PUT", api: true, headers: {} });
    putFile.mockRejectedValueOnce(new Error("the connection was lost while sending the file"));
    const { onJobChange, file } = renderAndUpload();
    await screen.findByRole("alert");
    expect(document.getElementById("file").value).toBe("");
    choose(file);
    await waitFor(() => expect(onJobChange).toHaveBeenLastCalledWith(QUEUED));
    expect(putFile).toHaveBeenCalledTimes(2);
  });

  it("says when sending the file fails", async () => {
    routes({ url: "/jobs/job1/file", method: "PUT", api: true, headers: {} });
    putFile.mockRejectedValue(new Error("the connection was lost while sending the file"));
    const { onJobChange } = renderAndUpload();
    expect((await screen.findByRole("alert")).textContent).toMatch(/connection was lost/);
    expect(onJobChange).toHaveBeenLastCalledWith(null);
    expect(api.json).not.toHaveBeenCalledWith("/jobs/job1/uploaded", expect.anything());
  });
});
