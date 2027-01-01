// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { BandContext } from "../band";
import FileList from "./FileList";

const api = { json: vi.fn(), blob: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));
vi.mock("../useAuth", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const score = (id, title, ...parts) => ({
  job_id: id, title, folder_url: `https://drive/${id}`, created_at: "2026-12-01T00:00:00+00:00",
  score: { id: `${id}-full`, name: `${title}.pdf`, url: "https://drive/full" },
  // the oldest files have no instrument of their own, only a name
  parts: parts.map((p) => ({ id: `${id}-${p}`, name: `${title} - ${p}.pdf`, url: `https://drive/${id}/${p}`,
                             instrument: p === "Tuba" ? null : p })),
});
const links = (box) => within(box).getAllByRole("link").map((a) => a.textContent);

beforeEach(() => {
  api.json.mockImplementation(async (path) => (path === "/files"
    ? [score("j1", "Sleigh Ride", "Tuba", "Trumpet 2", "Flute", "Trumpet 1"), score("j2", "Carol", "Flute", "Trumpet")]
    : []));
});
afterEach(() => {
  cleanup();
  api.json.mockReset();
});

describe("FileList", () => {
  it("lists each score's parts in score order", async () => {
    render(<FileList refreshKey={0} onReview={() => {}} />);
    const [first] = await screen.findAllByRole("article");
    expect(links(first)).toEqual(["📁 Sleigh Ride", "Full score", "Flute", "Trumpet 1", "Trumpet 2", "Tuba"]);
  });

  it("says how many copies of a part the score has", async () => {
    const carol = score("j2", "Carol", "Flute", "Trumpet");
    carol.parts[0].copies = 4;
    carol.parts[1].copies = 1;
    api.json.mockImplementation(async (path) => (path === "/files" ? [carol] : []));
    render(<FileList refreshKey={0} onReview={() => {}} />);
    const items = within(await screen.findByRole("article")).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual(["Full score", "Flute ×4", "Trumpet"]);
  });

  it("shows one instrument's parts across every score", async () => {
    render(<FileList refreshKey={0} onReview={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "By instrument" }));
    const choice = screen.getByLabelText("Instrument");
    expect([...choice.options].map((o) => o.value)).toEqual(["Flute", "Trumpet", "Tuba"]);
    fireEvent.change(choice, { target: { value: "Trumpet" } });
    expect(screen.getAllByRole("article").map(links)).toEqual([["Trumpet"], ["Trumpet 1", "Trumpet 2"]]); // Carol first
    expect(screen.getByText(/3 parts in 2 of 2 scores/)).toBeTruthy();
    fireEvent.change(choice, { target: { value: "Tuba" } });
    expect(screen.getByText(/1 part in 1 of 2 scores/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "By score" }));
    expect(screen.getAllByRole("article")).toHaveLength(2);
    expect(screen.getByText("📁 Sleigh Ride")).toBeTruthy();
  });

  it("lists a score added from Drive by its parts, and only takes it off the list", async () => {
    const added = { ...score("j3", "Carol"), folder_url: null, score: null, imported: true, has_split: false,
                    parts: [{ id: "p", name: "2.pdf", url: "https://drive/p", instrument: "Trumpet 2" }] };
    api.json.mockImplementation(async (path) => (path === "/files" ? [added] : []));
    render(<FileList refreshKey={0} onReview={() => {}} />);
    expect(links(await screen.findByRole("article"))).toEqual(["Trumpet 2"]);
    expect(screen.queryByRole("button", { name: "Change the parts of Carol" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Remove Carol" }));
    expect(screen.getByText(/files stay in Drive/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Take off the list" }));
    expect(api.json).toHaveBeenCalledWith("/scores/j3", { method: "DELETE" });
  });

  describe("for the rest of the band", () => {
    const theirs = (permissions) => ({ id: "b", name: "Town band", permissions, drive: { yours: false, email: "ann@example.com" } });
    const show = (permissions) => render(
      <BandContext.Provider value={theirs(permissions)}><FileList refreshKey={0} onReview={() => {}} /></BandContext.Provider>);
    const shared = (...parts) => {
      const carol = score("j2", "Carol", ...parts);
      return { ...carol, folder_url: null, score: { ...carol.score, url: null }, parts_count: 12,
               parts: carol.parts.map((p) => ({ ...p, url: null })) };
    };

    it("gives a member the full score and nothing else", async () => {
      api.json.mockImplementation(async (path) => {
        if (path !== "/files") throw new Error("not allowed");
        return [shared()];
      });
      show(["view_scores"]);
      const article = await screen.findByRole("article");
      expect(article.textContent).toMatch(/Carol · 12 parts/);
      expect(within(article).getAllByRole("button").map((b) => b.textContent)).toEqual(["Full score"]);
      expect(screen.queryByRole("button", { name: "By instrument" })).toBeNull();
      expect(api.json).not.toHaveBeenCalledWith("/jobs");
      expect(api.json).not.toHaveBeenCalledWith("/concerts");
    });

    it("lets a librarian change scores and open parts, without concerts", async () => {
      api.json.mockImplementation(async (path) => (path === "/files" ? [shared("Flute")] : []));
      show(["view_scores", "view_parts", "manage_scores"]);
      const article = await screen.findByRole("article");
      expect(within(article).getAllByRole("button").map((b) => b.textContent))
        .toEqual(["Full score", "Flute", "Change parts", "Remove"]);
      fireEvent.click(screen.getByRole("button", { name: "Remove Carol" }));
      expect(screen.getByText(/trash in ann@example.com's Drive/)).toBeTruthy();
      expect(api.json).not.toHaveBeenCalledWith("/concerts");
    });

    it("opens a file the app fetched in a new tab, and says so if it can't", async () => {
      const tab = { location: null, close: vi.fn() };
      vi.spyOn(window, "open").mockReturnValue(tab);
      URL.createObjectURL = vi.fn(() => "blob:score");
      api.json.mockImplementation(async (path) => (path === "/files" ? [shared()] : []));
      api.blob.mockResolvedValueOnce(new Blob());
      show(["view_scores"]);
      fireEvent.click(await screen.findByRole("button", { name: "Full score" }));
      await vi.waitFor(() => expect(tab.location).toBe("blob:score"));
      expect(api.blob).toHaveBeenCalledWith("/scores/j2/files/j2-full");
      api.blob.mockRejectedValueOnce(new Error("Could not read Google Drive."));
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "Full score" }).disabled).toBe(false));
      fireEvent.click(screen.getByRole("button", { name: "Full score" }));
      expect((await screen.findByRole("alert")).textContent).toMatch(/Could not read/);
      expect(tab.close).toHaveBeenCalled();
    });
  });
});
