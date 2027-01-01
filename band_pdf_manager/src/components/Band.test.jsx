// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { BandContext } from "../band";
import Band from "./Band";

const api = vi.hoisted(() => ({ json: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));
vi.mock("./MoveBand", () => ({ default: () => <p>whose drive</p> }));

const band = { id: "b1", name: "Town band", role: "admin", permissions: [], drive: { yours: true, email: "ann@example.com" } };
const member = (email, role, more) => ({ id: `id-${email}`, email, name: "", role, is_you: false, fixed: null, plays: [], ticked: [], ...more });
const roles = [{ name: "admin", description: "Everything" }, { name: "librarian", description: "Scores" },
  { name: "member", description: "Look" }];
const row = (line, action, email, more) => ({ line, action, email, name: "", role: "member", was: null, note: null, plays: [], changes: [], ...more });
let listed;
let answer;
const onRenamed = vi.fn();
const onDeleted = vi.fn();
const show = (shown = band) => render(
  <BandContext.Provider value={shown}><Band onRenamed={onRenamed} onDeleted={onDeleted} /></BandContext.Provider>);
const emails = () => screen.getAllByLabelText(/^Role of/).map((s) => s.getAttribute("aria-label").slice(8));
const upload = async () => {
  fireEvent.change(await screen.findByLabelText(/Choose a band list/), {
    target: { files: [new File(["Email\n"], "band.csv", { type: "text/csv" })] },
  });
};

describe("Band", () => {
  beforeEach(() => {
    listed = [member("ann@example.com", "admin", { name: "Ann Lee", is_you: true, fixed: "The scores are in Ann's Drive." }),
      member("bob@example.com", "member", { plays: ["Trumpet"], ticked: ["Trumpet 1"] })];
    answer = { rows: [], ignored: [], saved: false };
    api.json.mockReset().mockImplementation(async (path, { method, body } = {}) => {
      if (path.endsWith("/csv")) return { ...answer, saved: body.get("save") === "yes" };
      if (!method) return { members: listed, roles };
      if (method === "POST") return member(body.email, body.role, { name: body.name });
      if (method === "PATCH") return path === "/bands/b1" ? { ...band, name: body.name } : member("bob@example.com", body.role ?? "member", { plays: body.plays ? [body.plays] : [] });
      return { deleted: true };
    });
  });
  afterEach(cleanup);

  it("lists the band, and keeps the person whose Drive it uses as admin", async () => {
    show();
    expect(await screen.findByText(/Ann Lee \(you\)/)).toBeTruthy();
    expect(screen.getByLabelText("Role of ann@example.com").disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Remove ann@example.com" })).toBeNull();
    expect(screen.getByText("2 in the band")).toBeTruthy();
    expect(screen.getByText(/Plays Trumpet · ticked Trumpet 1/)).toBeTruthy();
  });

  it("adds, changes and removes people", async () => {
    show();
    fireEvent.change(await screen.findByLabelText("Google account email"), { target: { value: "al@example.com" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Al" } });
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "librarian" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/al@example.com is in the band/);
    expect(api.json).toHaveBeenCalledWith("/bands/b1/members",
      { method: "POST", body: { email: "al@example.com", name: "Al", role: "librarian", plays: "" } });
    expect(emails()).toEqual(["al@example.com", "ann@example.com", "bob@example.com"]);
    fireEvent.change(screen.getByLabelText("Role of bob@example.com"), { target: { value: "librarian" } });
    await vi.waitFor(() => expect(screen.getByLabelText("Role of bob@example.com").value).toBe("librarian"));
    fireEvent.click(screen.getByRole("button", { name: "Remove bob@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await vi.waitFor(() => expect(emails()).toEqual(["al@example.com", "ann@example.com"]));
  });

  it("deletes the band only once you agree to what happens, and only for the person whose Drive it is", async () => {
    show({ ...band, drive: { yours: false, email: "ann@example.com" } });
    await screen.findByText("2 in the band");
    expect(screen.queryByRole("button", { name: /Delete band/ })).toBeNull();
    cleanup();
    show();
    fireEvent.click(screen.getByRole("button", { name: "Delete band…" }));
    expect(screen.getByText(/In a week, the scores and concert folders/)).toBeTruthy();
    expect(api.json).not.toHaveBeenCalledWith("/bands/b1", { method: "DELETE" });
    fireEvent.click(screen.getByRole("button", { name: "Delete band" }));
    await vi.waitFor(() => expect(onDeleted).toHaveBeenCalledWith("b1"));
    expect(api.json).toHaveBeenCalledWith("/bands/b1", { method: "DELETE" });
  });

  it("says what someone plays, and warns about a member with nothing", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Change what bob@example.com plays" }));
    fireEvent.change(screen.getByLabelText("What bob@example.com plays"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/No instrument, so they see no parts/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change what bob@example.com plays" }));
    fireEvent.change(screen.getByLabelText("What bob@example.com plays"), { target: { value: "Tuba" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Plays Tuba/)).toBeTruthy();
    expect(api.json).toHaveBeenCalledWith("/bands/b1/members/id-bob@example.com", { method: "PATCH", body: { plays: "Tuba" } });
  });

  it("renames the band", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.change(screen.getByLabelText("Band name"), { target: { value: "City band" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(onRenamed).toHaveBeenCalledWith(expect.objectContaining({ name: "City band" })));
  });

  it("shows what a band list would do, and saves it only when told to", async () => {
    answer.ignored = ["Instrument"];
    answer.rows = [row(2, "add", "cy@example.com", { name: "Cy", plays: ["Tuba"] }), row(3, "same", "bob@example.com", { was: "member" }),
      row(4, "change", "di@example.com", { role: "admin", was: "librarian", plays: ["Flute"], changes: ["role", "plays"] }), row(5, "skip", "nope", { note: "Not an email address." })];
    show();
    await upload();
    const save = await screen.findByRole("button", { name: "Save 2 people" });
    expect(screen.getByText(/1 to add, 1 to change, 1 already up to date, 1 left out/).textContent).toMatch(/Columns not used: Instrument/);
    expect(screen.getByText(/1 person has no instrument, so that member will see no parts/)).toBeTruthy();
    expect(screen.getByText(/1 person will be able to change everything in the band: di@example.com/)).toBeTruthy();
    const rows = within(screen.getByRole("region", { name: "Upload a band list" })).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[2].textContent))
      .toEqual(["Left outNot an email address.", "Add as member, plays Tuba", "Change: from librarian to admin, now plays Flute", "No change"]);
    expect(api.json.mock.calls.filter(([, o]) => o?.body?.get?.("save"))).toHaveLength(0);

    listed = [...listed, member("cy@example.com", "member")];
    fireEvent.click(save);
    expect((await screen.findByText(/1 person added, 1 person changed/))).toBeTruthy();
    expect(emails()).toContain("cy@example.com");
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull();
  });

  it("says why a file can't be used, and has nothing to save for a list with no changes", async () => {
    show();
    await screen.findByLabelText(/Choose a band list/);
    api.json.mockRejectedValueOnce(new Error("The first row must name the columns."));
    await upload();
    expect((await screen.findByRole("alert")).textContent).toMatch(/must name the columns/);
    answer.rows = [row(2, "same", "bob@example.com", { was: "member" })];
    await upload();
    expect((await screen.findByRole("button", { name: "Nothing to save" })).disabled).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
