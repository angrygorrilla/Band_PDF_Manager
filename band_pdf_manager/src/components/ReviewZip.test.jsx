// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ReviewZip from "./ReviewZip";

const api = { json: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));

const scan = {
  title: "Sleigh Ride", use: { names: false, folders: true }, empty_folders: [],
  files: [{ id: "3", name: "a.pdf", folder: "Tuba", folder_id: "x/Tuba", url: null, problem: null,
            suggestions: { names: "", folders: "Tuba", both: "Tuba" } }],
};
const props = { jobId: "j1", onClose: vi.fn(), onSaved: vi.fn(), onCancelled: vi.fn() };
beforeEach(() => api.json.mockReset().mockImplementation(async (path, o) =>
  (o ? { id: "j1", status: o.method === "PUT" ? "splitting" : "cancelled" } : { scan })));
afterEach(cleanup);

it("shows what each file is and saves it", async () => {
  render(<ReviewZip {...props} />);
  expect((await screen.findByLabelText("Part in a.pdf")).value).toBe("Tuba");
  expect(screen.queryByRole("link")).toBeNull(); // nowhere to link to yet
  expect(screen.queryByRole("button", { name: "Choose more files" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save to Google Drive" }));
  await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith({ id: "j1", status: "splitting" }));
  expect(api.json).toHaveBeenCalledWith("/jobs/j1/zip", { method: "PUT", body: {
    title: "Sleigh Ride", files: [{ id: "3", part: "Tuba", score: false }] } });
});

it("can be cancelled, and says what went wrong", async () => {
  render(<ReviewZip {...props} />);
  await screen.findByLabelText("Title");
  api.json.mockRejectedValueOnce(new Error("Try again"));
  fireEvent.click(screen.getByRole("button", { name: "Save to Google Drive" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Try again");
  fireEvent.click(screen.getByRole("button", { name: "Cancel upload" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(props.onCancelled).toHaveBeenCalled());
});
