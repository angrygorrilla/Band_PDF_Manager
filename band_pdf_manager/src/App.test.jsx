// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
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

vi.mock("./components/Triage", () => ({ default: () => <p>triage table</p> }));
vi.mock("./components/Users", () => ({ default: ({ onClose }) => <button onClick={onClose}>close users</button> }));
const api = vi.hoisted(() => ({ json: vi.fn(async () => ({ role: "user", permissions: ["use_app"] })) }));
vi.mock("./useApi", () => ({ useApi: () => api }));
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

  it("shows the tools once logged in, with the help folded away", () => {
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian", picture: "https://x/p.png" } });
    render(<App />);
    expect(screen.getByText("A Librarian")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log out" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log in/ })).toBeNull();
    expect(screen.getByRole("region", { name: /^1 ?Google Drive$/ }).textContent).toMatch(/drive button/);
    expect(screen.getByRole("region", { name: /^2 ?Upload a score$/ }).textContent).toMatch(/uploader/);
    expect(screen.getByText("file list")).toBeTruthy();
    expect(screen.getByText(/How it works, and what it puts in your Drive/).closest("details").open).toBe(false);
  });

  it("switches between scores and concerts", () => {
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian" } });
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Concerts" }));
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

  it("starts afresh for the next person to log in", () => {
    Object.assign(auth, { isAuthenticated: true, user: { id: "1", name: "A Librarian" } });
    const { rerender } = render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "follow a score" }));
    expect(screen.getByText("following job-of-1")).toBeTruthy();
    Object.assign(auth, { isAuthenticated: false, user: null });
    rerender(<App />);
    Object.assign(auth, { isAuthenticated: true, user: { id: "2", name: "Someone Else" } });
    rerender(<App />);
    expect(screen.queryByText("following job-of-1")).toBeNull();
    expect(screen.getByText("following nothing")).toBeTruthy();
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

    api.json.mockResolvedValueOnce({ role: "helper", permissions: ["use_app", "triage_reports"] });
    render(<App />);
    expect(await screen.findByRole("button", { name: "Bug reports" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Users" })).toBeNull();
    cleanup();

    api.json.mockResolvedValueOnce({ role: "admin", permissions: ["use_app", "triage_reports", "manage_users"] });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Bug reports" }));
    expect(screen.getByText("triage table")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Users" }));
    expect(screen.queryByText("triage table")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "close users" }));
    expect(screen.getByText("uploader")).toBeTruthy();
  });
});
