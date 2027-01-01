// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { BandContext } from "../band";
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
    found = { said: ["Trumpet"], mine: ["Trumpet 2"], options: ["Trumpet 2", "Trumpet 1"], ask: false, unclear: [], scores: 3, without: 1,
              parts: [part("Sleigh Ride", "Trumpet 2"), part("Carol", "Trumpet")] };
    api.json.mockReset().mockImplementation(async (path, { body } = {}) => (body ? { ...found, mine: body.parts, ask: false } : found));
    api.blob.mockReset().mockImplementation(async (path) => `blob of ${path}`);
    print.joinPdfs.mockReset().mockResolvedValue({ blob: "joined", pages: 3 });
    print.saveAs.mockReset();
  });
  afterEach(cleanup);

  const asMember = () => render(
    <BandContext.Provider value={{ id: "b", name: "Town band", permissions: ["view_own_parts"] }}><MyParts /></BandContext.Provider>);

  it("asks a member which are theirs, only from what an admin says they play", async () => {
    found = { ...found, said: ["Baritone", "Euphonium"], mine: ["Baritone", "Euphonium"], options: ["Euphonium", "Baritone"], ask: true, parts: [] };
    asMember();
    expect(await screen.findByText(/You play Baritone, Euphonium, and the band has more than one part/)).toBeTruthy();
    expect(ticks()).toEqual([["Baritone", false], ["Euphonium", false]]);
    expect(screen.getByRole("button", { name: "Show my parts" }).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Baritone"));
    fireEvent.click(screen.getByLabelText("Euphonium"));
    found = { ...found, parts: [part("Carol", "Euphonium")] };
    fireEvent.click(screen.getByRole("button", { name: "Show my parts" }));
    expect(await screen.findByRole("heading", { name: "My parts" })).toBeTruthy();
    expect(api.json).toHaveBeenLastCalledWith("/my-parts", { method: "PUT", body: { parts: ["Baritone", "Euphonium"] } });
  });

  it("doesn't ask when there is one part, and sends someone with none to an admin", async () => {
    found = { ...found, said: ["Tuba"], mine: ["Tuba"], options: [] };
    asMember();
    expect(await screen.findByText("Tuba")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    cleanup();
    found = { ...found, said: [], mine: [], parts: [] };
    asMember();
    expect(await screen.findByText(/Nobody has said what you play yet/)).toBeTruthy();
  });

  it("offers a librarian every part, in score order, and keeps what was ticked", async () => {
    found = { ...found, said: [], mine: ["Tuba"], options: OPTIONS };
    render(<MyParts />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    expect(ticks()).toEqual([["Trumpet 1", false], ["Trumpet 2", false], ["Baritone", false], ["Euphonium", false], ["Tuba", true]]);
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
  });

  it("asks again when what you chose is now several parts", async () => {
    found = { ...found, mine: ["Trumpet", "Tuba"], options: OPTIONS, ask: true, unclear: ["Trumpet"] };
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
    found = { ...found, mine: [], options: [], parts: [], scores: 0, without: 0 };
    render(<MyParts />);
    expect(await screen.findByText(/no scores yet/)).toBeTruthy();
  });
});
