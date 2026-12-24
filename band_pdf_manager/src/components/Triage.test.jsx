// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import Triage from "./Triage";

const api = vi.hoisted(() => ({ json: vi.fn(), blob: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));

const report = (id, about, status) => ({
  id, about, status, priority: null, notes: "", email: "a@example.com", screen: "Home", job_id: null,
  browser: "Browser/1", window_size: "390 × 844", has_screenshot: true, reported_at: "2026-12-24T06:23:00+00:00",
  actions: [{ at: "2026-12-24T06:22:00+00:00", label: "Refresh" }],
});
let reports;
const rowOf = (text) => screen.getByText(text).closest("tr");

describe("Triage", () => {
  beforeEach(() => {
    reports = [report("r1", "Save does nothing", "new"), report("r2", "Old problem", "fixed")];
    api.json.mockReset().mockImplementation(async (path, { method, body } = {}) => {
      if (!method) return structuredClone(reports);
      if (method === "PATCH") return { ...reports.find((r) => path === `/reports/${r.id}`), ...body };
      return { deleted: true };
    });
    api.blob.mockReset().mockResolvedValue(new Blob(["x"]));
    URL.createObjectURL = vi.fn(() => "blob:shot");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("lists open reports, and the rest when asked", async () => {
    render(<Triage onClose={vi.fn()} />);
    expect(await screen.findByText("Save does nothing")).toBeTruthy();
    expect(screen.queryByText("Old problem")).toBeNull();
    fireEvent.change(screen.getByLabelText(/^Show/), { target: { value: "all" } });
    expect(screen.getByText("Old problem")).toBeTruthy();
  });

  it("saves a priority and a status, and a finished report leaves the open ones", async () => {
    render(<Triage onClose={vi.fn()} />);
    await screen.findByText("Save does nothing");
    fireEvent.change(within(rowOf("Save does nothing")).getByLabelText("Priority"), { target: { value: "high" } });
    await waitFor(() => expect(within(rowOf("Save does nothing")).getByLabelText("Priority").value).toBe("high"));
    expect(api.json).toHaveBeenCalledWith("/reports/r1", { method: "PATCH", body: { priority: "high" } });
    fireEvent.change(within(rowOf("Save does nothing")).getByLabelText("Status"), { target: { value: "fixed" } });
    expect(await screen.findByText("No reports here.")).toBeTruthy();
  });

  it("shows everything sent with a report", async () => {
    render(<Triage onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Details" }));
    expect((await screen.findByAltText(/What the user saw/)).getAttribute("src")).toBe("blob:shot");
    expect(api.blob).toHaveBeenCalledWith("/reports/r1/screenshot");
    expect(screen.getByText("Refresh", { selector: "li" })).toBeTruthy();
    expect(screen.getByText("Browser: Browser/1")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Notes"), { target: { value: "Same as #12" } });
    fireEvent.click(screen.getByRole("button", { name: "Save notes" }));
    await waitFor(() => expect(api.json).toHaveBeenCalledWith("/reports/r1",
      { method: "PATCH", body: { notes: "Same as #12" } }));
  });

  it("deletes a report once confirmed, and says when a change fails", async () => {
    render(<Triage onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Details" }));
    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Delete report" }));
    expect(api.json).toHaveBeenCalledTimes(1);
    api.json.mockRejectedValueOnce(new Error("Request failed (500)"));
    fireEvent.click(screen.getByRole("button", { name: "Delete report" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/wasn't deleted/);
    fireEvent.click(screen.getByRole("button", { name: "Delete report" }));
    expect(await screen.findByText("No reports here.")).toBeTruthy();
  });
});
