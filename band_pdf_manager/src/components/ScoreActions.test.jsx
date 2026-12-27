// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ScoreActions from "./ScoreActions";

const api = { json: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const show = (props = {}) => {
  const handlers = { onReopened: vi.fn(), onRemoved: vi.fn() };
  render(<ScoreActions score={{ job_id: "j1", title: "Carol" }} concerts={[{ name: "Winter", score_ids: ["j1"] },
    { name: "Spring", score_ids: [] }]} busy={false} {...handlers} {...props} />);
  return handlers;
};
const press = (name) => fireEvent.click(screen.getByRole("button", { name }));

describe("ScoreActions", () => {
  it("opens a score again and hands over its job", async () => {
    const job = { id: "j2", status: "queued", replaces: "j1" };
    api.json.mockResolvedValue(job);
    const { onReopened } = show();
    press("Change the parts of Carol");
    await waitFor(() => expect(onReopened).toHaveBeenCalledWith(job));
    expect(api.json).toHaveBeenCalledWith("/jobs/j1/reopen", { method: "POST" });
  });

  it("waits while another job is being followed", () => {
    show({ busy: true });
    expect(screen.getByRole("button", { name: "Change the parts of Carol" }).disabled).toBe(true);
  });

  it("asks before removing, naming the concerts it is in", async () => {
    api.json.mockResolvedValue({ removed: true });
    const { onRemoved } = show();
    press("Remove Carol");
    expect(screen.getByText(/Parts already copied for Winter stay there/)).toBeTruthy();
    expect(api.json).not.toHaveBeenCalled();
    press("Move to trash");
    await waitFor(() => expect(onRemoved).toHaveBeenCalled());
    expect(api.json).toHaveBeenCalledWith("/scores/j1", { method: "DELETE" });
  });

  it("says why it could not", async () => {
    api.json.mockRejectedValue(new Error("Connect Google Drive first."));
    show();
    press("Change the parts of Carol");
    expect((await screen.findByRole("alert")).textContent).toBe("Connect Google Drive first.");
  });
});
