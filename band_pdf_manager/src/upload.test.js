// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { reportError } from "./errorReports";
import { putFile } from "./upload";

vi.mock("./errorReports", () => ({ reportError: vi.fn() }));

// a stand-in XMLHttpRequest that records the request and answers with `status`
function fakeXhr(status, { fail = false } = {}) {
  const sent = {};
  class FakeXhr {
    constructor() {
      this.headers = {};
      this.upload = {};
    }
    open(method, url) {
      Object.assign(sent, { method, url });
    }
    setRequestHeader(name, value) {
      this.headers[name] = value;
    }
    send(body) {
      Object.assign(sent, { body, headers: this.headers });
      this.upload.onprogress?.({ lengthComputable: true, loaded: 5, total: 10 });
      this.status = status;
      queueMicrotask(() => (fail ? this.onerror() : this.onload()));
    }
  }
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  return sent;
}

describe("putFile", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("PUTs the file with the headers and reports progress", async () => {
    const sent = fakeXhr(200);
    const progress = vi.fn();
    const file = new Blob(["%PDF"]);
    await putFile("https://storage.example/x", file, { "Content-Type": "application/pdf" }, progress);
    expect(sent).toEqual({ method: "PUT", url: "https://storage.example/x", body: file,
      headers: { "Content-Type": "application/pdf" } });
    expect(progress).toHaveBeenCalledWith(0.5);
  });

  it("fails when the server refuses the file", async () => {
    fakeXhr(403);
    await expect(putFile("https://storage.example/x?signature=abc", new Blob())).rejects.toThrow("HTTP 403");
    // reported, without the signed address
    expect(reportError).toHaveBeenCalledWith(
      { kind: "upload", message: "the file was not accepted (HTTP 403)", status: 403 }, expect.any(Error));
  });

  it("fails when the connection is lost", async () => {
    fakeXhr(0, { fail: true });
    await expect(putFile("https://storage.example/x", new Blob())).rejects.toThrow("connection was lost");
  });
});
