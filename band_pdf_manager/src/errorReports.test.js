// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reportApiFailure, reportError, startErrorReports } from "./errorReports";

const bodies = () => fetch.mock.calls.map(([, options]) => JSON.parse(options.body));
const settle = () => new Promise((resolve) => setTimeout(resolve));

describe("errorReports", () => {
  let stop;
  const getToken = vi.fn();
  beforeEach(() => {
    getToken.mockResolvedValue("token-1");
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true })));
    stop = startErrorReports(getToken);
  });
  afterEach(() => {
    stop();
    vi.unstubAllGlobals();
  });

  const uncaught = (message, filename = `${window.location.origin}/assets/index.js`, error = new Error(message)) =>
    window.dispatchEvent(new ErrorEvent("error", { message, filename, lineno: 1, colno: 20, error }));
  const rejected = (reason) =>
    window.dispatchEvent(Object.assign(new Event("unhandledrejection"), { reason }));

  it("sends an uncaught error, with the login token", async () => {
    uncaught("x is undefined");
    await settle();
    const [url, options] = fetch.mock.calls[0];
    expect(url).toMatch(/\/client-errors$/);
    expect(options.headers.Authorization).toBe("Bearer token-1");
    expect(bodies()).toEqual([
      { kind: "error", message: "x is undefined", source: `${window.location.origin}/assets/index.js:1:20` }]);
  });

  it("sends a promise nobody handled, whatever it failed with", async () => {
    const error = new Error("late");
    error.stack = `Error: late\n    at f (${window.location.origin}/assets/index.js:3:4)`;
    rejected(error);
    rejected("just text");
    rejected(undefined);
    await settle();
    expect(bodies().map((b) => b.message)).toEqual(["late", "just text", "undefined"]);
    expect(bodies()[0].source).toBe(`${window.location.origin}/assets/index.js:3:4`);
  });

  it("leaves out errors that aren't the site's", async () => {
    uncaught("extension", "chrome-extension://abc/x.js");
    uncaught("Script error.", "");
    await settle();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("sends the same error once, and only so many", async () => {
    for (let i = 0; i < 5; i++) uncaught("again");
    await settle();
    expect(fetch).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 50; i++) uncaught(`error ${i}`);
    await settle();
    expect(fetch).toHaveBeenCalledTimes(10);
  });

  it("sends a failed call once, without its query, even if nobody handles it", async () => {
    const error = new Error("Failed to fetch");
    reportApiFailure(error, { path: "/jobs/1?secret=2" });
    rejected(error);
    await settle();
    expect(bodies()).toEqual([{ kind: "api", method: "GET", path: "/jobs/1", status: 0, message: "Failed to fetch" }]);
  });

  it("leaves out answers the API meant to give", async () => {
    reportApiFailure(new Error(), { path: "/bands", status: 400, code: "no_name" });
    reportApiFailure(Object.assign(new Error(), { name: "AbortError" }), { path: "/bands" });
    await settle();
    expect(fetch).not.toHaveBeenCalled();
    reportApiFailure(new Error(), { path: "/bands", status: 404 }); // no code: not the API's own answer
    reportApiFailure(new Error(), { path: "/bands", status: 500, code: "broken" });
    await settle();
    expect(bodies().map((b) => b.status)).toEqual([404, 500]);
  });

  it("says nothing when a report fails, and sends none when logged out or stopped", async () => {
    const unhandled = vi.fn();
    window.addEventListener("unhandledrejection", unhandled);
    fetch.mockRejectedValue(new Error("offline"));
    await reportError({ kind: "error", message: "a" });
    expect(fetch).toHaveBeenCalledTimes(1);
    getToken.mockRejectedValue(new Error("logged out"));
    await reportError({ kind: "error", message: "b" });
    stop();
    await reportError({ kind: "error", message: "c" });
    const noop = () => {}; // with no listener at all, vitest takes the error for a real one
    window.addEventListener("error", noop);
    uncaught("d");
    window.removeEventListener("error", noop);
    await settle();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(unhandled).not.toHaveBeenCalled();
    window.removeEventListener("unhandledrejection", unhandled);
  });
});
