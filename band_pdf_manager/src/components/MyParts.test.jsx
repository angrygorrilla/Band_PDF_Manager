// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import MyParts from "./MyParts";

const api = vi.hoisted(() => ({ json: vi.fn(), blob: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));
const print = vi.hoisted(() => ({ joinPdfs: vi.fn(), saveAs: vi.fn() }));
vi.mock("../printSet", async (original) => ({ ...(await original()), ...print }));

const part = (title, name) => ({ id: `${title}-${name}`, job_id: title, title, part: name });
const OPTIONS = ["Tuba", "Trumpet 2", "Trumpet 1", "Euphonium", "Baritone"];
let found;
const ticks = () => screen.getAllByRole("checkbox").map((c) => [c.closest("label")?.textContent, c.checked]);

describe("MyParts", () => {
  beforeEach(() => {
    found = { mine: ["Trumpet 2"], options: OPTIONS, unclear: [], without: 1,
              parts: [part("Sleigh Ride", "Trumpet 2"), part("Carol", "Trumpet")] };
    api.json.mockReset().mockImplementation(async (path, { body } = {}) => (body ? { ...found, mine: body.parts } : found));
    api.blob.mockReset().mockImplementation(async (path) => `blob of ${path}`);
    print.joinPdfs.mockReset().mockResolvedValue({ blob: "joined", pages: 3 });
    print.saveAs.mockReset();
  });
  afterEach(cleanup);

  it("first asks what you play, from all the parts in score order", async () => {
    found = { ...found, mine: [], parts: [] };
    render(<MyParts />);
    await screen.findByText("Which parts do you play?");
    expect(ticks()).toEqual([["Trumpet 1", false], ["Trumpet 2", false], ["Baritone", false], ["Euphonium", false], ["Tuba", false]]);
    expect(screen.getByRole("button", { name: "Show my parts" }).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Baritone"));
    fireEvent.click(screen.getByLabelText("Euphonium"));
    found = { ...found, parts: [part("Carol", "Euphonium")] };
    fireEvent.click(screen.getByRole("button", { name: "Show my parts" }));
    expect(await screen.findByText("Baritone, Euphonium")).toBeTruthy();
    expect(api.json).toHaveBeenLastCalledWith("/my-parts", { method: "PUT", body: { parts: ["Baritone", "Euphonium"] } });
  });

  it("asks again when what you chose is now several parts", async () => {
    found = { ...found, mine: ["Trumpet", "Tuba"], unclear: ["Trumpet"] };
    render(<MyParts />);
    expect((await screen.findByRole("status")).textContent).toMatch(/more than one part for Trumpet/);
    expect(ticks().filter(([, on]) => on)).toEqual([["Tuba", true]]);
  });

  it("lists your parts by title, and downloads one", async () => {
    render(<MyParts />);
    const buttons = await screen.findAllByRole("button", { name: /^Download .*\(/ });
    expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual(["Download Carol (Trumpet)", "Download Sleigh Ride (Trumpet 2)"]);
    expect(screen.getByText("1 other score has no part for you.")).toBeTruthy();
    fireEvent.click(buttons[1]);
    await vi.waitFor(() => expect(print.saveAs).toHaveBeenCalledWith(
      "blob of /scores/Sleigh Ride/files/Sleigh Ride-Trumpet 2", "Sleigh Ride - Trumpet 2.pdf"));
  });

  it("downloads them all as one PDF, or only those ticked", async () => {
    render(<MyParts />);
    fireEvent.click(await screen.findByLabelText(/new sheet/));
    fireEvent.click(screen.getByRole("button", { name: "Download all 2 as one PDF" }));
    expect(await screen.findByText(/Downloaded 2 parts as one PDF of 3 pages/)).toBeTruthy();
    expect(print.joinPdfs).toHaveBeenCalledWith([
      { name: "Carol", blob: "blob of /scores/Carol/files/Carol-Trumpet" },
      { name: "Sleigh Ride", blob: "blob of /scores/Sleigh Ride/files/Sleigh Ride-Trumpet 2" }], { newSheet: true });
    expect(print.saveAs).toHaveBeenCalledWith("joined", "My band - Trumpet 2.pdf");

    fireEvent.click(screen.getByLabelText("Put Carol (Trumpet) in the one PDF"));
    fireEvent.click(screen.getByRole("button", { name: "Download 1 as one PDF" }));
    await vi.waitFor(() => expect(print.joinPdfs.mock.calls[1]?.[0].map((f) => f.name)).toEqual(["Sleigh Ride"]));
  });

  it("saves nothing if one can't be fetched, and says which", async () => {
    api.blob.mockImplementation(async (path) => {
      if (path.includes("Carol")) throw new Error("Could not read Google Drive.");
      return "blob";
    });
    render(<MyParts />);
    fireEvent.click(await screen.findByRole("button", { name: /as one PDF/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/“Carol” couldn't be downloaded: Could not read/);
    expect(print.saveAs).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /as one PDF/ }).disabled).toBe(false);
  });

  it("says so when the band has no scores yet", async () => {
    found = { mine: [], options: [], unclear: [], parts: [], without: 0 };
    render(<MyParts />);
    expect(await screen.findByText(/no parts yet/)).toBeTruthy();
  });
});
