// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import App from "./App";

const auth = vi.hoisted(() => ({ isAuthenticated: false, isLoading: false, user: null }));
const login = vi.fn();
vi.mock("./useAuth", () => ({ useAuth: () => ({ ...auth, login, logout: vi.fn() }) }));
// the logged-in tools talk to the API; their own tests cover that
vi.mock("./components/ConnectDriveButton", () => ({ default: () => <p>drive button</p> }));
vi.mock("./components/SingleFileUploader", () => ({ 
  default: ({ job, onJobChange }) => (
    <>
      <p>uploader</p>
      <p>following {job?.id ?? "nothing"}</p>
      <button onClick={() => onJobChange({ id: "job-of-1", status: "queued" })}>follow a score</button>
    </>
  ),
}));
vi.mock("./components/FileList", () => ({ default: () => <p>file list</p> }));
vi.mock("./components/Concerts", () => ({ default: () => <p>concerts</p> }));

vi.mock("./components/MyParts", () => ({ default: () => <p>my parts</p> }));
vi.mock("./components/Triage", () => ({ default: () => <p>triage table</p> }));
vi.mock("./components/Users", () => ({ default: ({ onClose }) => <button onClick={onClose}>close users</button> }));
vi.mock("./components/Band", () => ({ default: ({ onRenamed, onDeleted }) => (
  <>
    <button onClick={() => onRenamed({ ...server.bands[0], name: "Town band" })}>rename it</button>
    <button onClick={() => { server.deleted = [GONE]; onDeleted("b1"); }}>delete it</button>
  </>
) }));
const GONE = { id: "b1", name: "My band", removed_after: "2027-01-08T12:00:00+00:00", can_restore: true };
const ALL = ["view_own_parts", "view_parts", "manage_scores", "manage_concerts", "manage_members"];
const bandOf = (id, name, more) => ({ id, name, role: "admin", permissions: ALL, drive: { yours: true, email: "a@b.co" }, ...more });
const MEMBER = { role: "member", permissions: ["view_own_parts"], drive: { yours: false, email: "ann@example.com" } };
const server = vi.hoisted(() => ({ me: null, bands: [], deleted: [] }));
const api = vi.hoisted(() => ({ json: vi.fn() }));
vi.mock("./useApi", () => ({ useApi: () => api }));
beforeEach(() => {
  localStorage.clear();
  server.me = { role: "user", permissions: ["use_app"] };
  server.bands = [bandOf("b1", "My band")];
  server.deleted = [];
  api.json.mockReset().mockImplementation(async (path, { method, body } = {}) => {
    if (path === "/me") return server.me;
    if (path === "/bands/deleted") return server.deleted;
    if (path === "/bands/b1/restore") return bandOf("b1", "My band");
    if (method === "POST") return bandOf("new", body.name);
    return server.bands;
  });
});
const config = vi.hoisted(() => ({ ENVIRONMENT: "" }));
vi.mock("./config", () => config);

describe("App", () => {
  afterEach(() => {
    cleanup();
    Object.assign(auth, { isAuthenticated: false, isLoading: false, user: null, error: undefined });
  });

  it("says so on the dev and test sites, and only there", () => {
    render(<App />);
    expect(screen.queryByRole("note")).toBeNull();
    cleanup();
    config.ENVIRONMENT = "test";
    render(<App />);
    expect(screen.getByRole("note").textContent).toMatch(/^Test site\. .*separate from the live app/);
    cleanup();
    config.ENVIRONMENT = "dev";
    render(<App />);
    expect(screen.getByRole("note").textContent).toMatch(/^Development site\./);
    config.ENVIRONMENT = "";
  });

  it("explains the app before logging in", () => {
    render(<App />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/Split a band score into parts/);
    expect(screen.getByRole("button", { name: "Log in with Google to get started" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(login).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Log out" })).toBeNull();
    const steps = within(screen.getByRole("region", { name: "How it works" })).getAllByRole("listitem");
    expect(steps.map((li) => li.querySelector("strong").textContent)).toEqual([
      "Connect Google Drive", "Upload a full score", "Let it read the pages", "Check the parts", "Find them in Drive",
    ]);
    const tree = screen.getByRole("list", { name: /Folders and files the app creates/ });
    expect(tree.textContent).toMatch(/Band PDF Manager/);
    expect(tree.textContent).toMatch(/Humoreske - Clarinet\.pdf/);
    expect(screen.getByRole("link", { name: "Privacy policy" }).getAttribute("href")).toBe("/privacy.html");
    expect(screen.getByRole("link", { name: "What's next" }).getAttribute("href")).toBe("/roadmap.html");
    expect(screen.queryByText("uploader")).toBeNull();
  });

  it("shows the tools once logged in, with the help folded away", async () => {
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian", picture: "https://x/p.png" } });
    render(<App />);
    await screen.findByText("file list");
    expect(screen.getByText("A Librarian")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log out" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log in/ })).toBeNull();
    expect(screen.getByRole("region", { name: /^1 ?Google Drive$/ }).textContent).toMatch(/drive button/);
    expect(screen.getByRole("region", { name: /^2 ?Upload a score$/ }).textContent).toMatch(/uploader/);
    expect(screen.getByText("file list")).toBeTruthy();
    expect(screen.getByText(/How it works, and what it puts in your Drive/).closest("details").open).toBe(false);
  });

  it("switches between scores and concerts", async () => {
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian" } });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Concerts" }));
    expect(screen.getByText("concerts")).toBeTruthy();
    expect(screen.queryByText("file list")).toBeNull();
    expect(screen.getByRole("button", { name: "Concerts" }).getAttribute("aria-current")).toBe("page");
    fireEvent.click(screen.getByRole("button", { name: "Scores" }));
    expect(screen.getByText("file list")).toBeTruthy();
  });

  it("explains a login the allow list refused", () => {
    auth.error = { code: "not_invited", message: "a@b.c isn't on the list of people who can use Band PDF Manager." };
    render(<App />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getByRole("heading").textContent).toBe("Band PDF Manager is invite-only for now");
    expect(alert.textContent).toMatch(/isn't on the list/);
    expect(within(alert).getByRole("link", { name: "ask for access" })).toBeTruthy();
    // the welcome and its login button are still there, to try another account
    expect(screen.getByRole("button", { name: "Log in with Google to get started" })).toBeTruthy();
  });

  it("shows other login errors plainly", () => {
    auth.error = { code: "auth/internal-error", message: "Something went wrong" };
    render(<App />);
    expect(within(screen.getByRole("alert")).getByRole("heading").textContent).toBe("You couldn't be logged in");
    expect(screen.queryByRole("link", { name: "ask for access" })).toBeNull();
  });

  it("shows nothing but a loading line while the login is checked", () => {
    auth.isLoading = true;
    render(<App />);
    expect(screen.getByText("Loading…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log/ })).toBeNull();
  });

  it("starts afresh for the next person to log in", async () => {
    Object.assign(auth, { isAuthenticated: true, user: { id: "1", name: "A Librarian" } });
    const { rerender } = render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "follow a score" }));
    expect(screen.getByText("following job-of-1")).toBeTruthy();
    Object.assign(auth, { isAuthenticated: false, user: null });
    rerender(<App />);
    Object.assign(auth, { isAuthenticated: true, user: { id: "2", name: "Someone Else" } });
    rerender(<App />);
    expect(await screen.findByText("following nothing")).toBeTruthy();
    expect(screen.queryByText("following job-of-1")).toBeNull();
  });

  it("lets anyone logged in report a problem, and shows each admin page to those with its permission", async () => {
    render(<App />);
    expect(screen.queryByRole("button", { name: "Report a problem" })).toBeNull();
    expect(screen.getByRole("link", { name: "Report a problem" })).toBeTruthy(); // to GitHub
    cleanup();

    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian" } });
    render(<App />);
    expect(screen.getByRole("button", { name: "Report a problem" })).toBeTruthy();
    await vi.waitFor(() => expect(api.json).toHaveBeenCalledWith("/me"));
    expect(screen.queryByRole("button", { name: "Bug reports" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Users" })).toBeNull();
    cleanup();

    server.me = ({ role: "helper", permissions: ["use_app", "triage_reports"] });
    render(<App />);
    expect(await screen.findByRole("button", { name: "Bug reports" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Users" })).toBeNull();
    cleanup();

    server.me = ({ role: "admin", permissions: ["use_app", "triage_reports", "manage_users"] });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Bug reports" }));
    expect(screen.getByText("triage table")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Users" }));
    expect(screen.queryByText("triage table")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "close users" }));
    expect(screen.getByText("uploader")).toBeTruthy();
  });

  describe("bands", () => {
    const logIn = () => {
      Object.assign(auth, { isAuthenticated: true, user: { name: "Someone" } });
      return render(<App />);
    };
    const tabs = () => screen.queryAllByRole("button", { name: /^(Scores|My parts|Concerts|Band)$/ }).map((b) => b.textContent);

    it("shows each role only what it may use", async () => {
      logIn();
      await screen.findByText("file list");
      expect(tabs()).toEqual(["Scores", "My parts", "Concerts", "Band"]);
      cleanup();

      server.me = { role: "member", permissions: ["use_bands"] };
      server.bands = [bandOf("b1", "Town band", { ...MEMBER, role: "librarian", permissions: ALL.slice(0, 3) })];
      logIn();
      await screen.findByText("uploader");
      expect(tabs()).toEqual(["Scores", "My parts"]);
      expect(screen.queryByText("drive button")).toBeNull();
      expect(screen.getByText(/saved in ann@example.com's Drive/)).toBeTruthy();
      expect(screen.queryByRole("button", { name: "New band" })).toBeNull();
      cleanup();

      server.bands = [bandOf("b1", "Town band", MEMBER)];
      logIn();
      await screen.findByText("my parts");
      expect(tabs()).toEqual([]);
      expect(screen.queryByText("file list")).toBeNull();
      expect(screen.getByText("Town band")).toBeTruthy();
      expect(screen.getByText("You are a member")).toBeTruthy();
      expect(screen.queryByText("uploader")).toBeNull();
    });

    it("opens your own band first, then whichever you opened last, and doesn't carry a score over", async () => {
      server.bands = [bandOf("a", "A town", MEMBER), bandOf("b", "Mine")];
      logIn();
      expect((await screen.findByLabelText("Band")).value).toBe("b");
      fireEvent.click(screen.getByRole("button", { name: "follow a score" }));
      fireEvent.change(screen.getByLabelText("Band"), { target: { value: "a" } });
      expect(screen.queryByText("uploader")).toBeNull();
      fireEvent.change(screen.getByLabelText("Band"), { target: { value: "b" } });
      expect(screen.getByText("following nothing")).toBeTruthy();
      fireEvent.change(screen.getByLabelText("Band"), { target: { value: "a" } });
      cleanup();
      logIn();
      expect((await screen.findByLabelText("Band")).value).toBe("a");
    });

    it("starts a new band, and shows a changed name", async () => {
      logIn();
      fireEvent.click(await screen.findByRole("button", { name: "New band" }));
      fireEvent.change(screen.getByLabelText("New band's name"), { target: { value: "Jazz" } });
      fireEvent.click(screen.getByRole("button", { name: "Create band" }));
      expect((await screen.findByLabelText("Band")).selectedOptions[0].textContent).toBe("Jazz");
      fireEvent.change(screen.getByLabelText("Band"), { target: { value: "b1" } });
      fireEvent.click(screen.getByRole("button", { name: "Band" }));
      fireEvent.click(screen.getByRole("button", { name: "rename it" }));
      expect(screen.getByRole("option", { name: "Town band" })).toBeTruthy();
    });

    it("puts a deleted band away, and brings it back", async () => {
      logIn();
      fireEvent.click(await screen.findByRole("button", { name: "Band" }));
      fireEvent.click(screen.getByRole("button", { name: "delete it" }));
      expect(await screen.findByText(/You aren't in a band any more/)).toBeTruthy();
      expect(screen.getByRole("button", { name: "New band" })).toBeTruthy();
      expect((await screen.findByRole("region", { name: "Deleted bands" })).textContent).toMatch(/My band was deleted.*trash after .*8/);
      fireEvent.click(screen.getByRole("button", { name: "Bring My band back" }));
      expect(await screen.findByText("You are an admin")).toBeTruthy();
      expect(screen.queryByText(/You aren't in a band/)).toBeNull();
    });

    it("offers no way back once the scores are going", async () => {
      server.deleted = [{ ...GONE, id: "b2", name: "Old", can_restore: false }];
      logIn();
      expect((await screen.findByRole("region", { name: "Deleted bands" })).textContent).toMatch(/are being moved/);
      expect(screen.queryByRole("button", { name: /^Bring/ })).toBeNull();
    });

    it("says so to someone who is in no band, or when the bands can't be read", async () => {
      server.bands = [];
      logIn();
      expect(await screen.findByText(/You aren't in a band any more/)).toBeTruthy();
      cleanup();
      api.json.mockRejectedValue(new Error("No connection"));
      logIn();
      expect((await screen.findByRole("alert")).textContent).toBe("No connection");
    });
  });
});
