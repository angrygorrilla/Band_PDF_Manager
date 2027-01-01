// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { reportApiFailure } from "./errorReports";
import { useApi } from "./useApi";

const auth = vi.hoisted(() => ({ getToken: async () => "t", refuse: vi.fn() }));
vi.mock("./useAuth", () => ({ useAuth: () => auth }));
vi.mock("./errorReports", () => ({ reportApiFailure: vi.fn() }));

describe("useApi", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("reports a call with no answer, and still fails", async () => {
    const error = new TypeError("Failed to fetch");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(error));
    const { result } = renderHook(useApi);
    await expect(result.current.json("/jobs", { method: "POST", body: { a: 1 } })).rejects.toBe(error);
    expect(reportApiFailure).toHaveBeenCalledExactlyOnceWith(error, { method: "POST", path: "/jobs" });
  });

  it("reports an answer that says it failed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ code: "x" }) })));
    const { result } = renderHook(useApi);
    await expect(result.current.json("/jobs")).rejects.toThrow("Request failed (500)");
    expect(reportApiFailure).toHaveBeenCalledWith(expect.anything(), { method: undefined, path: "/jobs", status: 500, code: "x" });
  });
});
