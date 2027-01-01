// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import AddToConcert from "./AddToConcert";
import Concerts from "./Concerts";
import { BandContext } from "../band";
import { ApiError } from "../useApi";

const api = { json: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));

const SCORES = [
  { job_id: "j1", title: "Sleigh Ride", parts: [{ name: "Sleigh Ride - Trumpet 1.pdf", instrument: "Trumpet 1" }] },
  { job_id: "j2", title: "Carol", parts: [{ name: "Carol - Kazoo.pdf", instrument: "Kazoo" }] },
];
const concertOf = (extra = {}) => ({
  id: "c1", name: "Christmas 2026", status: "draft", busy: false, action: null, score_ids: ["j1"], skip_sections: [],
  problems: [], error: null, progress_done: null, progress_total: null, synced_at: null, dropped_count: 0,
  folder_url: null, in_drive: false, created_at: "2026-12-01T00:00:00+00:00", ...extra,
});
const planOf = (extra = {}, section = {}) => ({
  missing: [], unassigned: [], rename: false, remove_folders: [],
  scores: [{ job_id: "j1", title: "Sleigh Ride", in_drive: true }],
  sections: [{ id: "s1", name: "Trumpets", empty: false, folder_url: null, in_drive: false, copied: [], to_copy: ["Sleigh Ride - Trumpet 1.pdf"],
               to_remove: [], to_rename: [], people: [{ email: "ann@x.org", has_access: false }], to_unshare: [], no_part: [], ...section }],
  ...extra,
});
const SECTION = { id: "s1", name: "Trumpets", instruments: ["Trumpet"], emails: ["ann@x.org"], players: {}, chairs: [] };

let concert, plan, routes, section;
const sent = (method) => api.json.mock.calls.filter(([, o]) => o?.method === method).map(([path, o]) => [path, o.body]);
const button = (name) => screen.getByRole("button", { name });
const press = (name) => fireEvent.click(button(name));

beforeEach(() => {
  concert = concertOf();
  plan = planOf();
  section = SECTION;
  routes = {};
  api.json.mockImplementation(async (path, { method = "GET", body } = {}) => {
    const route = routes[`${method} ${path}`];
    if (route) return route(body);
    if (method === "GET") {
      if (path === "/concerts") return [concert];
      if (path === "/sections") return [section];
      if (path === "/files") return SCORES;
      if (path === "/concerts/c1") return { ...concert, plan: concert.busy ? null : plan };
      if (path === "/concert-folders") return [];
    }
    if (method === "PUT" && path === "/concerts/c1") return (concert = { ...concert, ...body });
    throw new Error(`unexpected call ${method} ${path}`);
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function openConcert() {
  render(<Concerts />);
  fireEvent.click(await screen.findByRole("button", { name: "Open Christmas 2026" }));
  await screen.findByRole("heading", { level: 1, name: /Christmas 2026/ });
}

describe("Concerts", () => {
  it("creates a concert from a typed name and opens it", async () => {
    routes["POST /concerts"] = (body) => (concert = concertOf({ name: body.name, score_ids: [] }));
    render(<Concerts />);
    fireEvent.change(await screen.findByLabelText("New concert name"), { target: { value: "Spring 2027" } });
    press("Create concert");
    expect(await screen.findByRole("heading", { level: 1, name: /Spring 2027/ })).toBeTruthy();
    expect(sent("POST")).toEqual([["/concerts", { name: "Spring 2027" }]]);
  });

  it("still shows concerts and sections when Drive is not connected", async () => {
    routes["GET /files"] = () => { throw new ApiError(409, { description: "Connect Google Drive to see your parts" }); };
    render(<Concerts />);
    expect(await screen.findByText(/Connect Google Drive/)).toBeTruthy();
    expect(button("Open Christmas 2026")).toBeTruthy();
    expect(screen.getByText("ann@x.org")).toBeTruthy();
  });

  it("says that concerts are a work in progress", async () => {
    render(<Concerts />);
    expect((await screen.findByRole("note")).textContent).toMatch(/^Work in progress/);
  });

  it("adds a section, its instruments filled in from the name", async () => {
    routes["POST /sections"] = (body) => ({ id: "s2", ...body });
    render(<Concerts />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a section" }));
    const form = screen.getByRole("form", { name: "New section" });
    fireEvent.change(within(form).getByLabelText("Section name"), { target: { value: "Horns" } });
    expect(within(form).getByLabelText("Horn").checked).toBe(true);
    fireEvent.click(within(form).getByLabelText("Kazoo")); // from the librarian's own scores
    fireEvent.change(within(form).getByLabelText(/Email addresses/), { target: { value: "h@x.org, i@x.org" } });
    fireEvent.change(within(form).getByLabelText("i@x.org"), { target: { value: "Horn 1, Horn 2" } });
    press("Save section");
    await waitFor(() => expect(sent("POST")).toEqual(
      [["/sections", { name: "Horns", instruments: ["Horn", "Kazoo"], emails: "h@x.org, i@x.org", players: { "i@x.org": ["Horn 1", " Horn 2"] } }]]));
    expect(await screen.findByRole("button", { name: "Add a section" })).toBeTruthy();
  });

  it("asks before deleting a section", async () => {
    routes["DELETE /sections/s1"] = () => ({ deleted: true });
    render(<Concerts />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete Trumpets" }));
    expect(sent("DELETE")).toEqual([]);
    press("Delete section");
    await waitFor(() => expect(sent("DELETE")).toHaveLength(1));
  });

  it("brings back a concert whose folder is still in Drive", async () => {
    let folders = [{ id: "c9", name: "Spring 2026", url: "https://drive/c9" }];
    routes["GET /concert-folders"] = () => folders;
    routes["POST /concert-folders/c9"] = () => { folders = []; return concertOf({ id: "c9" }); };
    render(<Concerts />);
    fireEvent.click(await screen.findByRole("button", { name: "Look for old folders" }));
    fireEvent.click(await screen.findByRole("button", { name: "Bring back Spring 2026" }));
    expect(await screen.findByText(/None found/)).toBeTruthy();
    expect(sent("POST")).toEqual([["/concert-folders/c9", { trash: false }]]);
  });
});

describe("filling a section from the band list", () => {
  const ADMIN = ["manage_concerts", "manage_members"];
  const open = async (permissions = ADMIN) => {
    render(
      <BandContext.Provider value={{ id: "b1", name: "Town band", role: "admin", permissions, drive: { yours: true, email: "" } }}>
        <Concerts />
      </BandContext.Provider>);
    fireEvent.click(await screen.findByRole("button", { name: "Change Trumpets" }));
  };
  const answer = (players, no_instrument = 0) => {
    routes["GET /bands/b1/players?instrument=Trumpet"] = () => ({ players, no_instrument });
  };
  const addresses = () => screen.getByLabelText(/Email addresses/).value;
  const saidToHave = (text) => screen.findByText((_, el) => el.getAttribute("role") === "status" && text.test(el.textContent));

  it("adds who is missing, leaves who is there alone, and saves only when told to", async () => {
    section = { ...SECTION, emails: ["ann@x.org", "typed@x.org"], players: { "ann@x.org": ["Trumpet 3"] } };
    answer([{ email: "ann@x.org", parts: ["Trumpet 1"] }, { email: "bea@x.org", parts: ["Trumpet 2"] }, { email: "cy@x.org", parts: [] }], 1);
    routes["PUT /sections/s1"] = (body) => ({ ...section, ...body });
    await open();
    fireEvent.change(screen.getByLabelText(/Email addresses/), { target: { value: "Ann@X.org, typed@x.org\n" } });
    press("Fill from the band list");
    await saidToHave(/^Added 2 people\. .* 1 already here, left as they were\. 1 member has no instrument yet/);
    expect(addresses()).toBe("Ann@X.org, typed@x.org\nbea@x.org\ncy@x.org");
    expect(screen.getByLabelText("ann@x.org").value).toBe("Trumpet 3");
    expect(screen.getByLabelText("bea@x.org").value).toBe("Trumpet 2");
    expect(screen.getByLabelText("cy@x.org").value).toBe("");
    expect(sent("PUT")).toEqual([]);
    press("Save section");
    await waitFor(() => expect(sent("PUT")).toEqual([["/sections/s1", {
      name: "Trumpets", instruments: ["Trumpet"], emails: "Ann@X.org, typed@x.org\nbea@x.org\ncy@x.org",
      players: { "ann@x.org": ["Trumpet 3"], "bea@x.org": ["Trumpet 2"] } }]]));
  });

  it("says when there is nobody to add", async () => {
    answer([]);
    await open();
    press("Fill from the band list");
    await saidToHave(/^Nobody in the band list plays these/);
    answer([{ email: "ann@x.org", parts: [] }]);
    press("Fill from the band list");
    await saidToHave(/is here already\.$/);
    expect(addresses()).toBe("ann@x.org");
  });

  it("keeps what was typed when the list can't be read", async () => {
    routes["GET /bands/b1/players?instrument=Trumpet"] = () => { throw new ApiError(500, { description: "Try again." }); };
    await open();
    press("Fill from the band list");
    expect((await screen.findByRole("alert")).textContent).toBe("Try again.");
    expect(addresses()).toBe("ann@x.org");
  });

  it("needs instruments, and a role that may see the band's addresses", async () => {
    await open();
    fireEvent.click(screen.getByLabelText("Trumpet"));
    expect(button("Fill from the band list").disabled).toBe(true);
    cleanup();
    await open(["manage_concerts"]);
    expect(screen.queryByRole("button", { name: "Fill from the band list" })).toBeNull();
  });
});

describe("ConcertDetail", () => {
  it("says what an update will do, and does it with the chosen email", async () => {
    routes["POST /concerts/c1/sync"] = () => (concert = concertOf({ busy: true, action: "sync", status: "queued" }));
    await openConcert();
    const update = screen.getByRole("region", { name: "Update Drive" });
    expect(await within(update).findByText("Copy 1 part")).toBeTruthy();
    expect(within(update).getByText("Give 1 person access")).toBeTruthy();
    fireEvent.change(within(update).getByLabelText(/Message to go with it/), { target: { value: "Hi all" } });
    press("Update Drive");
    expect((await screen.findByRole("status")).textContent).toMatch(/Updating Drive/);
    expect(sent("POST")).toEqual([["/concerts/c1/sync", { notify: true, message: "Hi all" }]]);
    expect(button("Update Drive").disabled).toBe(true);
    expect(screen.getByLabelText("Carol").disabled).toBe(true);
  });

  it("has nothing to do when Drive is up to date", async () => {
    concert = concertOf({ in_drive: true, folder_url: "https://drive/f", status: "done" });
    plan = planOf({}, { in_drive: true, folder_url: "https://drive/s", copied: ["Sleigh Ride - Trumpet 1.pdf"], to_copy: [],
                        people: [{ email: "ann@x.org", has_access: true }] });
    await openConcert();
    expect(await screen.findByText("✓ Drive is up to date.")).toBeTruthy();
    expect(button("Update Drive").disabled).toBe(true);
    expect(screen.queryByLabelText(/Email new people/)).toBeNull();
    expect(screen.getByRole("link", { name: "Write to the section" }).getAttribute("href"))
      .toMatch(/^mailto:\?bcc=ann%40x\.org&subject=Christmas/);
  });

  it("adds and removes scores and sections", async () => {
    await openConcert();
    fireEvent.click(screen.getByLabelText("Carol"));
    await waitFor(() => expect(screen.getByLabelText("Trumpets").disabled).toBe(false));
    fireEvent.click(screen.getByLabelText("Trumpets"));
    await waitFor(() => expect(sent("PUT")).toEqual([
      ["/concerts/c1", { score_ids: ["j1", "j2"] }], ["/concerts/c1", { skip_sections: ["s1"] }]]));
  });

  it("ticks a score at once, and takes it back if that is refused", async () => {
    routes["PUT /concerts/c1"] = () => { throw new ApiError(400, { description: "Not saved in your Drive." }); };
    await openConcert();
    fireEvent.click(screen.getByLabelText("Carol"));
    expect(screen.getByLabelText("Carol").checked).toBe(true);
    expect(await screen.findByText(/Not saved in your Drive/)).toBeTruthy();
    expect(screen.getByLabelText("Carol").checked).toBe(false);
  });

  it("asks whether to make again or drop what was deleted in Drive", async () => {
    plan = planOf({ missing: [{ key: "f1", kind: "section", name: "Trumpets Christmas 2026" },
      { key: "f2", kind: "file", name: "Carol - Tuba.pdf", section: "Low Brass" }] });
    routes["POST /concerts/c1/resolve"] = () => { plan = planOf(); return concert; };
    await openConcert();
    const box = await screen.findByRole("region", { name: "Missing from your Drive" });
    expect(button("Update Drive").disabled).toBe(true);
    expect(button("Continue").disabled).toBe(true);
    fireEvent.click(within(within(box).getByRole("group", { name: /^Trumpets/ })).getByLabelText(/Make it again/));
    fireEvent.click(within(within(box).getByRole("group", { name: /^Carol/ })).getByLabelText("Leave this part out"));
    press("Continue");
    await waitFor(() => expect(sent("POST")).toEqual(
      [["/concerts/c1/resolve", { choices: { f1: "recreate", f2: "drop" } }]]));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Missing from your Drive" })).toBeNull());
  });

  it("shows a player's own part under their section, and can leave it out", async () => {
    section = { ...SECTION, players: { "ann@x.org": ["Trumpet 4"] }, chairs: [{ id: "s1-a", name: "Trumpet 4", emails: ["ann@x.org"] }] };
    plan = planOf();
    plan.sections.push({ ...plan.sections[0], id: "s1-a", name: "Trumpet 4", empty: true, to_copy: [], no_part: ["Sleigh Ride"] });
    await openConcert();
    expect(await screen.findByText(/No Trumpet 4 part in Sleigh Ride/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/^Trumpet 4/));
    await waitFor(() => expect(sent("PUT")).toEqual([["/concerts/c1", { skip_sections: ["s1-a"] }]]));
  });

  it("lists what did not work", async () => {
    concert = concertOf({ problems: ["Could not share Trumpets with ann@x.org."] });
    await openConcert();
    expect(within(screen.getByRole("alert")).getByText(/Could not share Trumpets/)).toBeTruthy();
  });

  it("asks what to do with the folders before deleting, then goes back to the list", async () => {
    concert = concertOf({ in_drive: true, folder_url: "https://drive/f" });
    routes["DELETE /concerts/c1?drive=keep"] = () => ({ deleted: true });
    await openConcert();
    press("Delete concert");
    expect(button("Delete, and trash its folders")).toBeTruthy();
    press("Delete, but keep its folders shared");
    expect(await screen.findByRole("heading", { name: "Concerts" })).toBeTruthy();
  });
});

describe("AddToConcert", () => {
  const open = (concerts) => {
    const onChange = vi.fn();
    render(<AddToConcert score={SCORES[1]} concerts={concerts} onChange={onChange} />);
    press("Add to a concert");
    return onChange;
  };

  it("adds to the concert with the typed name, whatever its capitals", async () => {
    const onChange = open([concert]);
    fireEvent.change(screen.getByLabelText("Concert for Carol"), { target: { value: "christmas 2026" } });
    press("Add");
    await waitFor(() => expect(onChange).toHaveBeenCalledWith([expect.objectContaining({ score_ids: ["j1", "j2"] })]));
  });

  it("starts a new concert for any other name", async () => {
    routes["POST /concerts"] = (body) => concertOf({ id: "c2", ...body });
    const onChange = open([concert]);
    fireEvent.change(screen.getByLabelText("Concert for Carol"), { target: { value: "Spring" } });
    press("Create and add");
    await waitFor(() => expect(onChange.mock.calls[0][0].map((c) => c.id)).toEqual(["c2", "c1"]));
    expect(sent("POST")).toEqual([["/concerts", { name: "Spring", score_ids: ["j2"] }]]);
  });
});
