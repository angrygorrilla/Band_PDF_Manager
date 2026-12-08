// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import App from "./App";

const auth = vi.hoisted(() => ({ isAuthenticated: false, isLoading: false, user: null }));
const loginWithRedirect = vi.fn();
vi.mock("@auth0/auth0-react", () => ({
  useAuth0: () => ({ ...auth, loginWithRedirect, logout: vi.fn(), getAccessTokenSilently: vi.fn() }),
}));
// the logged-in tools talk to the API; their own tests cover that
vi.mock("./components/ConnectDriveButton", () => ({ default: () => <p>drive button</p> }));
vi.mock("./components/SingleFileUploader", () => ({ default: () => <p>uploader</p> }));
vi.mock("./components/FileList", () => ({ default: () => <p>file list</p> }));

describe("App", () => {
  afterEach(() => {
    cleanup();
    Object.assign(auth, { isAuthenticated: false, isLoading: false, user: null });
  });

  it("explains the app before logging in", () => {
    render(<App />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/Split a band score into parts/);
    expect(screen.getByRole("button", { name: "Log in to get started" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log in" })).toBeTruthy();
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
    expect(screen.getByRole("region", { name: /^2 ?Upload a full score$/ }).textContent).toMatch(/uploader/);
    expect(screen.getByText("file list")).toBeTruthy();
    expect(screen.getByText(/How it works, and what it puts in your Drive/).closest("details").open).toBe(false);
  });

  it("shows nothing but a loading line while Auth0 starts", () => {
    auth.isLoading = true;
    render(<App />);
    expect(screen.getByText("Loading…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log/ })).toBeNull();
  });
});
