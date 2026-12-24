// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { recordActions } from "../actionLog";
import ReportProblem from "./ReportProblem";

const api = vi.hoisted(() => ({ json: vi.fn(), blob: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));
const takeScreenshot = vi.hoisted(() => vi.fn());
vi.mock("../screenshot", () => ({ takeScreenshot }));

const shot = new Blob(["jpeg"], { type: "image/jpeg" });
const sendButton = () => screen.getByRole("button", { name: "Send report" });
const open = () => fireEvent.click(screen.getByRole("button", { name: "Report a problem" }));
const type = (text) => fireEvent.change(screen.getByLabelText("What went wrong?"), { target: { value: text } });

describe("ReportProblem", () => {
  let stopRecording;
  beforeEach(() => {
    stopRecording = recordActions();
    api.json.mockReset().mockResolvedValue({ id: "r1", has_screenshot: true });
    takeScreenshot.mockReset().mockResolvedValue(shot);
    URL.createObjectURL = vi.fn(() => "blob:shot");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(<><button>Refresh</button><ReportProblem screen="Check the parts" jobId="job1" /></>);
  });
  afterEach(() => {
    cleanup();
    stopRecording();
    vi.restoreAllMocks();
  });

  it("sends the text, the time, the buttons pressed and the screenshot", async () => {
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    open();
    expect(await screen.findByAltText("The picture that will be sent")).toBeTruthy();
    type("It broke");
    fireEvent.click(sendButton());
    expect(await screen.findByRole("heading", { name: "Thanks, your report was sent" })).toBeTruthy();
    const [path, { method, body }] = api.json.mock.calls[0];
    expect([path, method]).toEqual(["/reports", "POST"]);
    const report = JSON.parse(body.get("report"));
    expect(report).toMatchObject({ about: "It broke", screen: "Check the parts", job_id: "job1" });
    expect(report.actions.map((a) => a.label)).toEqual(["Refresh"]);
    expect(Math.abs(Date.now() - new Date(report.reported_at))).toBeLessThan(60000);
    expect(body.get("screenshot").type).toBe("image/jpeg");
  });

  it("sends no picture once it is removed", async () => {
    open();
    await screen.findByAltText("The picture that will be sent");
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    type("It broke");
    fireEvent.click(sendButton());
    await waitFor(() => expect(api.json).toHaveBeenCalled());
    expect(api.json.mock.calls[0][1].body.get("screenshot")).toBeNull();
  });

  it("can still be sent when the screenshot fails", async () => {
    takeScreenshot.mockRejectedValue(new Error("no canvas"));
    open();
    expect(await screen.findByText(/screenshot couldn’t be taken/)).toBeTruthy();
    type("It broke");
    fireEvent.click(sendButton());
    expect(await screen.findByRole("heading", { name: "Thanks, your report was sent" })).toBeTruthy();
  });

  it("needs some text", async () => {
    open();
    await screen.findByAltText("The picture that will be sent");
    fireEvent.click(sendButton());
    expect(screen.getByRole("alert").textContent).toBe("Say what went wrong.");
    expect(api.json).not.toHaveBeenCalled();
  });

  it("keeps the text when sending fails", async () => {
    api.json.mockRejectedValue(new Error("Request failed (500)"));
    open();
    await screen.findByAltText("The picture that will be sent");
    type("It broke");
    fireEvent.click(sendButton());
    expect((await screen.findByRole("alert")).textContent).toMatch(/wasn't sent: Request failed/);
    expect(screen.getByLabelText("What went wrong?").value).toBe("It broke");
  });

  it("asks before throwing away what was typed", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    open();
    type("It broke");
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeTruthy();
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
