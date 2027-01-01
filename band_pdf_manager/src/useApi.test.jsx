// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { BandContext } from "./band";
import { useApi } from "./useApi";

const auth = vi.hoisted(() => ({ getToken: async () => "token", refuse: () => {} }));
vi.mock("./useAuth", () => ({ useAuth: () => auth }));
afterEach(() => vi.unstubAllGlobals());

it("names the band in every request made under it, and in an upload's headers", async () => {
  const fetch = vi.fn(async () => new Response("{}"));
  vi.stubGlobal("fetch", fetch);
  const wrapper = ({ children }) => <BandContext.Provider value={{ id: "b1" }}>{children}</BandContext.Provider>;
  const inBand = renderHook(() => useApi(), { wrapper }).result.current;
  await inBand.json("/jobs", { method: "POST", body: { a: 1 } });
  expect(fetch.mock.calls[0][1].headers).toEqual(
    { "X-Band": "b1", Authorization: "Bearer token", "Content-Type": "application/json" });
  expect(await inBand.authHeader()).toEqual({ "X-Band": "b1", Authorization: "Bearer token" });
  await renderHook(() => useApi()).result.current.json("/me");
  expect(fetch.mock.calls[1][1].headers).toEqual({ Authorization: "Bearer token" });
});
