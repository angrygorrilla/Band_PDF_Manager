// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { BandContext } from "../band";
import MoveBand from "./MoveBand";

const api = vi.hoisted(() => ({ json: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));
vi.mock("./ConnectDriveButton", () => ({ default: () => <p>your drive button</p> }));

const ANNS = { id: "b1", name: "Town band", drive: { yours: false, email: "ann@example.com" } };
const MINE = { ...ANNS, drive: { yours: true, email: "me@example.com" } };
const WORKING = { status: "working", to: "me@example.com", yours: true, done: 3, total: 40, error: null, can_cancel: false };
const FAILED = { ...WORKING, status: "error", error: "Your Google Drive is full.", can_cancel: true };
let answer;
const onMoved = vi.fn();
const show = async (band = ANNS) => {
  render(<BandContext.Provider value={band}><MoveBand onMoved={onMoved} /></BandContext.Provider>);
  await act(async () => {});
};

describe("MoveBand", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    onMoved.mockReset();
    answer = { band: ANNS, move: null };
    api.json.mockReset().mockImplementation(async () => answer);
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("tells the person whose Drive it is what to do before leaving", async () => {
    answer = { band: MINE, move: null };
    await show(MINE);
    expect(screen.getByText(/another admin of the band can move it/)).toBeTruthy();
    expect(screen.queryByText("your drive button")).toBeNull();
    expect(onMoved).not.toHaveBeenCalled();
  });

  it("moves the band once you agree, and says when it is done", async () => {
    await show();
    fireEvent.click(screen.getByRole("button", { name: /Move this band/ }));
    expect(screen.getByText(/The files in ann@example.com's Drive stay there/)).toBeTruthy();
    expect(api.json).toHaveBeenCalledTimes(1);
    answer = { band: ANNS, move: WORKING };
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Move it" })));
    expect(api.json).toHaveBeenLastCalledWith("/bands/b1/move", { method: "POST" });
    expect(screen.getByRole("status").textContent).toMatch(/Copying to your Drive… 3 of 40 files/);
    expect(screen.queryByRole("button")).toBeNull();
    answer = { band: MINE, move: null };
    await act(async () => vi.advanceTimersByTime(3000));
    expect(onMoved).toHaveBeenCalledWith(MINE);
    const calls = api.json.mock.calls.length;
    await act(async () => vi.advanceTimersByTime(9000));
    expect(api.json).toHaveBeenCalledTimes(calls);
  });

  it("explains a move that failed, to try again or call it off", async () => {
    answer = { band: ANNS, move: FAILED };
    await show();
    expect(screen.getByRole("alert").textContent).toMatch(/wasn't moved to your Drive. Your Google Drive is full/);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    answer = { band: ANNS, move: null };
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Don't move it" })));
    expect(api.json).toHaveBeenLastCalledWith("/bands/b1/move", { method: "DELETE" });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows why it can't start", async () => {
    await show();
    api.json.mockRejectedValue(new Error("Connect your own Google Drive first."));
    fireEvent.click(screen.getByRole("button", { name: /Move this band/ }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Move it" })));
    expect(screen.getByRole("alert").textContent).toBe("Connect your own Google Drive first.");
  });
});
