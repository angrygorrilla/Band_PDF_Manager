// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import FileList from "./FileList";

const api = { json: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));
vi.mock("@auth0/auth0-react", () => ({ useAuth0: () => ({ isAuthenticated: true }) }));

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
afterEach(cleanup);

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
    expect(screen.getByText(/files stay in your Drive/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Take off the list" }));
    expect(api.json).toHaveBeenCalledWith("/scores/j3", { method: "DELETE" });
  });
});
